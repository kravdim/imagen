"""Тесты для comfyui/client.py с моками httpx (respx)."""

from __future__ import annotations

import httpx
import pytest
import respx

from imagen.comfyui.client import ComfyUIClient, GenerationResult, QueueStatus
from imagen.comfyui.exceptions import (
    ComfyUIBadRequest,
    ComfyUIError,
    ComfyUIHTTPError,
    ComfyUIServerError,
    ComfyUITimeoutError,
)

BASE = "http://test-comfyui:8188"


@pytest.fixture
async def client() -> ComfyUIClient:
    c = ComfyUIClient(
        base_url=BASE,
        timeout_sec=10.0,
        poll_interval_sec=0.05,  # быстрый поллинг для тестов
        retry_attempts=2,
        retry_backoff_sec=0.01,
    )
    await c.__aenter__()
    yield c
    await c.__aexit__(None, None, None)


class TestHealthCheck:
    @pytest.mark.asyncio
    async def test_health_ok(self, client: ComfyUIClient) -> None:
        with respx.mock(base_url=BASE) as mock:
            mock.get("/models/checkpoints").mock(
                return_value=httpx.Response(200, json=["a.safetensors", "b.safetensors"])
            )
            ok = await client.health_check()
            assert ok is True

    @pytest.mark.asyncio
    async def test_health_empty(self, client: ComfyUIClient) -> None:
        with respx.mock(base_url=BASE) as mock:
            mock.get("/models/checkpoints").mock(return_value=httpx.Response(200, json=[]))
            ok = await client.health_check()
            assert ok is False

    @pytest.mark.asyncio
    async def test_health_unreachable(self, client: ComfyUIClient) -> None:
        with respx.mock(base_url=BASE) as mock:
            mock.get("/models/checkpoints").mock(side_effect=httpx.ConnectError("refused"))
            ok = await client.health_check()
            assert ok is False


class TestListEndpoints:
    @pytest.mark.asyncio
    async def test_list_checkpoints(self, client: ComfyUIClient) -> None:
        with respx.mock(base_url=BASE) as mock:
            mock.get("/models/checkpoints").mock(
                return_value=httpx.Response(200, json=["flux1-dev-fp8.safetensors"])
            )
            result = await client.list_checkpoints()
            assert "flux1-dev-fp8.safetensors" in result

    @pytest.mark.asyncio
    async def test_list_loras(self, client: ComfyUIClient) -> None:
        with respx.mock(base_url=BASE) as mock:
            mock.get("/models/loras").mock(
                return_value=httpx.Response(200, json=["marina_flux_lora_v1.safetensors"])
            )
            result = await client.list_loras()
            assert len(result) == 1


class TestSubmit:
    @pytest.mark.asyncio
    async def test_submit_success(self, client: ComfyUIClient) -> None:
        workflow = {"1": {"class_type": "TestNode", "inputs": {}}}
        with respx.mock(base_url=BASE) as mock:
            mock.post("/prompt").mock(
                return_value=httpx.Response(200, json={"prompt_id": "abc-123"})
            )
            prompt_id = await client.submit(workflow)
            assert prompt_id == "abc-123"

    @pytest.mark.asyncio
    async def test_submit_no_prompt_id(self, client: ComfyUIClient) -> None:
        workflow = {"1": {}}
        with respx.mock(base_url=BASE) as mock:
            mock.post("/prompt").mock(return_value=httpx.Response(200, json={}))
            with pytest.raises(Exception, match="no prompt_id"):
                await client.submit(workflow)

    @pytest.mark.asyncio
    async def test_submit_400_bad_workflow(self, client: ComfyUIClient) -> None:
        workflow = {"1": {}}
        with respx.mock(base_url=BASE) as mock:
            mock.post("/prompt").mock(return_value=httpx.Response(400, text="Invalid node type"))
            with pytest.raises(ComfyUIBadRequest):
                await client.submit(workflow)

    @pytest.mark.asyncio
    async def test_submit_500_retries(self, client: ComfyUIClient) -> None:
        """500 не ретраится (только 502/503/504)."""
        workflow = {"1": {}}
        with respx.mock(base_url=BASE) as mock:
            route = mock.post("/prompt").mock(return_value=httpx.Response(500, text="OOM"))
            with pytest.raises(ComfyUIHTTPError):
                await client.submit(workflow)
            assert route.call_count == 1  # НЕ ретраили


class TestRetry:
    @pytest.mark.asyncio
    async def test_retry_on_503(self, client: ComfyUIClient) -> None:
        """503 ретраится до победного."""
        with respx.mock(base_url=BASE) as mock:
            route = mock.get("/models/checkpoints").mock(
                side_effect=[
                    httpx.Response(503, text="Service Unavailable"),
                    httpx.Response(200, json=["c1"]),
                ]
            )
            result = await client.list_checkpoints()
            assert result == ["c1"]
            assert route.call_count == 2

    @pytest.mark.asyncio
    async def test_retry_exhausted(self, client: ComfyUIClient) -> None:
        """Если все попытки вернули 503, будет ComfyUIServerError."""
        with respx.mock(base_url=BASE) as mock:
            mock.get("/models/checkpoints").mock(
                return_value=httpx.Response(503, text="Service Unavailable")
            )
            with pytest.raises(ComfyUIServerError):
                await client.list_checkpoints()

    @pytest.mark.asyncio
    async def test_retry_on_connection_error(self, client: ComfyUIClient) -> None:
        """Сетевые ошибки ретраятся."""
        with respx.mock(base_url=BASE) as mock:
            route = mock.get("/models/checkpoints").mock(
                side_effect=[
                    httpx.ConnectError("refused"),
                    httpx.Response(200, json=["c1"]),
                ]
            )
            result = await client.list_checkpoints()
            assert result == ["c1"]
            assert route.call_count == 2


class TestWaitForResult:
    @pytest.mark.asyncio
    async def test_immediate_completion(self, client: ComfyUIClient) -> None:
        # История сразу содержит готовый результат
        history = {
            "prompt-1": {
                "prompt": [
                    1,
                    "...",
                    {
                        "1": {
                            "class_type": "EmptyLatentImage",
                            "inputs": {"width": 1024, "height": 1024},
                        },
                        "2": {"class_type": "KSampler", "inputs": {"seed": 42}},
                    },
                ],
                "outputs": {
                    "9": {
                        "images": [
                            {"filename": "imagen_001_.png", "subfolder": "", "type": "output"}
                        ]
                    }
                },
                "status": {"completed": True, "messages": []},
            }
        }
        with respx.mock(base_url=BASE) as mock:
            mock.get("/history/prompt-1").mock(return_value=httpx.Response(200, json=history))
            result = await client.wait_for_result("prompt-1", timeout_sec=2.0)
            assert isinstance(result, GenerationResult)
            assert result.prompt_id == "prompt-1"
            assert result.filename == "imagen_001_.png"
            assert result.width == 1024
            assert result.height == 1024
            assert result.seed == 42
            assert result.duration_sec > 0

    @pytest.mark.asyncio
    async def test_polling_until_done(self, client: ComfyUIClient) -> None:
        """Сначала history не готова (None), потом готова."""
        done_history = {
            "p-2": {
                "prompt": [1, "...", {}],
                "outputs": {
                    "9": {"images": [{"filename": "out.png", "subfolder": "", "type": "output"}]}
                },
                "status": {"completed": True, "messages": []},
            }
        }
        call_count = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                # Первые два раза — пустая история (not ready)
                return httpx.Response(200, json={})
            return httpx.Response(200, json=done_history)

        with respx.mock(base_url=BASE) as mock:
            mock.get("/history/p-2").mock(side_effect=handler)
            result = await client.wait_for_result("p-2", timeout_sec=5.0)
            assert result.filename == "out.png"
            assert call_count >= 3  # хотя бы 3 полла

    @pytest.mark.asyncio
    async def test_timeout(self, client: ComfyUIClient) -> None:
        with respx.mock(base_url=BASE) as mock:
            mock.get("/history/p-timeout").mock(
                return_value=httpx.Response(200, json={})  # вечно пусто
            )
            with pytest.raises(ComfyUITimeoutError) as exc_info:
                await client.wait_for_result("p-timeout", timeout_sec=0.3, poll_interval_sec=0.1)
            assert exc_info.value.prompt_id == "p-timeout"
            assert exc_info.value.waited_sec >= 0.2

    @pytest.mark.asyncio
    async def test_execution_error(self, client: ComfyUIClient) -> None:
        """ComfyUI вернул execution_error в status.messages."""
        history = {
            "p-err": {
                "prompt": [1, "...", {}],
                "outputs": {},
                "status": {
                    "completed": True,
                    "messages": [{"type": "execution_error", "data": {"message": "Out of VRAM"}}],
                },
            }
        }
        with respx.mock(base_url=BASE) as mock:
            mock.get("/history/p-err").mock(return_value=httpx.Response(200, json=history))
            with pytest.raises(ComfyUIError, match="Out of VRAM"):
                await client.wait_for_result("p-err", timeout_sec=1.0)

    @pytest.mark.asyncio
    async def test_completed_but_no_images(self, client: ComfyUIClient) -> None:
        history = {
            "p-empty": {
                "prompt": [1, "...", {}],
                "outputs": {},
                "status": {"completed": True, "messages": []},
            }
        }
        with respx.mock(base_url=BASE) as mock:
            mock.get("/history/p-empty").mock(return_value=httpx.Response(200, json=history))
            with pytest.raises(Exception, match="no images"):
                await client.wait_for_result("p-empty", timeout_sec=1.0)


class TestDownload:
    @pytest.mark.asyncio
    async def test_download_output(self, client: ComfyUIClient, tmp_path) -> None:
        fake_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100
        with respx.mock(base_url=BASE) as mock:
            mock.get("/view").mock(return_value=httpx.Response(200, content=fake_png))
            content = await client.download_output("test.png")
            assert content == fake_png

    @pytest.mark.asyncio
    async def test_save_output(self, client: ComfyUIClient, tmp_path) -> None:
        fake_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 50
        dest = tmp_path / "subdir" / "test.png"
        with respx.mock(base_url=BASE) as mock:
            mock.get("/view").mock(return_value=httpx.Response(200, content=fake_png))
            result = await client.save_output("test.png", dest)
            assert result == dest
            assert dest.exists()
            assert dest.read_bytes() == fake_png


class TestQueue:
    @pytest.mark.asyncio
    async def test_get_queue(self, client: ComfyUIClient) -> None:
        with respx.mock(base_url=BASE) as mock:
            mock.get("/queue").mock(
                return_value=httpx.Response(
                    200, json={"queue_running": [{"prompt_id": "p1"}], "queue_pending": []}
                )
            )
            q = await client.get_queue()
            assert isinstance(q, QueueStatus)
            assert len(q.running) == 1
            assert q.running[0]["prompt_id"] == "p1"
            assert q.pending == []


class TestFullGenerationFlow:
    """E2E: submit → wait_for_result → download."""

    @pytest.mark.asyncio
    async def test_full_flow(self, client: ComfyUIClient, tmp_path) -> None:
        workflow = {
            "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "c.safetensors"}},
            "5": {"class_type": "KSampler", "inputs": {"seed": 123}},
            "7": {"class_type": "SaveImage", "inputs": {"filename_prefix": "x"}},
        }
        history_done = {
            "p-flow": {
                "prompt": [1, "...", workflow],
                "outputs": {
                    "7": {"images": [{"filename": "out.png", "subfolder": "", "type": "output"}]}
                },
                "status": {"completed": True, "messages": []},
            }
        }
        fake_image = b"FAKE_PNG_DATA"

        with respx.mock(base_url=BASE) as mock:
            mock.post("/prompt").mock(
                return_value=httpx.Response(200, json={"prompt_id": "p-flow"})
            )
            mock.get("/history/p-flow").mock(return_value=httpx.Response(200, json=history_done))
            mock.get("/view").mock(return_value=httpx.Response(200, content=fake_image))

            # Submit
            prompt_id = await client.submit(workflow)
            assert prompt_id == "p-flow"

            # Wait
            result = await client.wait_for_result(prompt_id, timeout_sec=2.0)
            assert result.seed == 123

            # Download
            content = await client.download_output(result.filename)
            assert content == fake_image
