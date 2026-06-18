"""Tests for Ollama HTTP client."""

from __future__ import annotations

import httpx
import pytest
import respx

from imagen.services.ollama import (
    OllamaClient,
    OllamaConnectionError,
    OllamaHTTPError,
    OllamaResponseError,
)


@pytest.fixture
def base_url() -> str:
    return "http://ollama.test:11434"


@pytest.mark.asyncio
async def test_context_manager_lifecycle(base_url: str) -> None:
    async with OllamaClient(base_url=base_url) as client:
        assert client._client is not None
    # Client closed on exit
    assert client._client is None


@pytest.mark.asyncio
async def test_use_outside_context_manager_raises(base_url: str) -> None:
    client = OllamaClient(base_url=base_url)
    with pytest.raises(RuntimeError, match="outside.*async with"):
        await client.list_models()


@pytest.mark.asyncio
async def test_list_models_success(base_url: str) -> None:
    with respx.mock(base_url=base_url) as mock:
        mock.get("/api/tags").mock(
            return_value=httpx.Response(
                200,
                json={"models": [{"name": "qwen2.5:7b"}, {"name": "llava:7b"}]},
            )
        )
        async with OllamaClient(base_url=base_url) as client:
            models = await client.list_models()
    assert len(models) == 2
    assert models[0]["name"] == "qwen2.5:7b"


@pytest.mark.asyncio
async def test_list_models_empty(base_url: str) -> None:
    with respx.mock(base_url=base_url) as mock:
        mock.get("/api/tags").mock(
            return_value=httpx.Response(200, json={"models": []})
        )
        async with OllamaClient(base_url=base_url) as client:
            models = await client.list_models()
    assert models == []


@pytest.mark.asyncio
async def test_list_models_connection_error(base_url: str) -> None:
    with respx.mock(base_url=base_url) as mock:
        mock.get("/api/tags").mock(side_effect=httpx.ConnectError("refused"))
        async with OllamaClient(base_url=base_url) as client:
            with pytest.raises(OllamaConnectionError, match="Cannot reach Ollama"):
                await client.list_models()


@pytest.mark.asyncio
async def test_list_models_timeout(base_url: str) -> None:
    with respx.mock(base_url=base_url) as mock:
        mock.get("/api/tags").mock(side_effect=httpx.TimeoutException("slow"))
        async with OllamaClient(base_url=base_url) as client:
            with pytest.raises(OllamaConnectionError, match="timed out"):
                await client.list_models()


@pytest.mark.asyncio
async def test_list_models_http_error(base_url: str) -> None:
    with respx.mock(base_url=base_url) as mock:
        mock.get("/api/tags").mock(
            return_value=httpx.Response(500, text="internal error")
        )
        async with OllamaClient(base_url=base_url) as client:
            with pytest.raises(OllamaHTTPError) as exc:
                await client.list_models()
    assert exc.value.status == 500


@pytest.mark.asyncio
async def test_list_models_malformed_json(base_url: str) -> None:
    with respx.mock(base_url=base_url) as mock:
        mock.get("/api/tags").mock(
            return_value=httpx.Response(
                200,
                content=b"not json",
                headers={"content-type": "application/json"},
            )
        )
        async with OllamaClient(base_url=base_url) as client:
            with pytest.raises(OllamaResponseError, match="non-JSON"):
                await client.list_models()


@pytest.mark.asyncio
async def test_list_models_missing_models_field(base_url: str) -> None:
    with respx.mock(base_url=base_url) as mock:
        mock.get("/api/tags").mock(
            return_value=httpx.Response(200, json={"other": "field"})
        )
        async with OllamaClient(base_url=base_url) as client:
            with pytest.raises(OllamaResponseError, match="missing.*models"):
                await client.list_models()


@pytest.mark.asyncio
async def test_generate_success(base_url: str) -> None:
    with respx.mock(base_url=base_url) as mock:
        route = mock.post("/api/generate").mock(
            return_value=httpx.Response(
                200,
                json={
                    "model": "qwen2.5:7b",
                    "response": "a fluffy cat sitting on a red tile roof",
                    "done": True,
                },
            )
        )
        async with OllamaClient(base_url=base_url) as client:
            text = await client.generate(
                model="qwen2.5:7b",
                prompt="cat on roof",
                system="You are helpful.",
                max_tokens=100,
                temperature=0.5,
            )
    assert text == "a fluffy cat sitting on a red tile roof"

    # Verify the request body
    request = route.calls.last.request
    body = request.read().decode()
    assert '"model"' in body
    assert '"qwen2.5:7b"' in body
    assert '"prompt"' in body
    assert '"stream":false' in body
    assert '"num_predict"' in body
    assert '"system"' in body


@pytest.mark.asyncio
async def test_generate_strips_response(base_url: str) -> None:
    with respx.mock(base_url=base_url) as mock:
        mock.post("/api/generate").mock(
            return_value=httpx.Response(
                200,
                json={"response": "  hello world  \n", "done": True},
            )
        )
        async with OllamaClient(base_url=base_url) as client:
            text = await client.generate(model="m", prompt="p")
    assert text == "hello world"


@pytest.mark.asyncio
async def test_generate_omits_system_when_none(base_url: str) -> None:
    with respx.mock(base_url=base_url) as mock:
        route = mock.post("/api/generate").mock(
            return_value=httpx.Response(200, json={"response": "ok", "done": True})
        )
        async with OllamaClient(base_url=base_url) as client:
            await client.generate(model="m", prompt="p", system=None)
    request = route.calls.last.request
    body = request.read().decode()
    assert "system" not in body


@pytest.mark.asyncio
async def test_generate_http_error(base_url: str) -> None:
    with respx.mock(base_url=base_url) as mock:
        mock.post("/api/generate").mock(
            return_value=httpx.Response(404, text="model not found")
        )
        async with OllamaClient(base_url=base_url) as client:
            with pytest.raises(OllamaHTTPError) as exc:
                await client.generate(model="missing", prompt="p")
    assert exc.value.status == 404


@pytest.mark.asyncio
async def test_generate_missing_response_field(base_url: str) -> None:
    with respx.mock(base_url=base_url) as mock:
        mock.post("/api/generate").mock(
            return_value=httpx.Response(200, json={"done": True, "model": "x"})
        )
        async with OllamaClient(base_url=base_url) as client:
            with pytest.raises(OllamaResponseError, match="missing 'response'"):
                await client.generate(model="x", prompt="p")


@pytest.mark.asyncio
async def test_generate_connection_error(base_url: str) -> None:
    with respx.mock(base_url=base_url) as mock:
        mock.post("/api/generate").mock(side_effect=httpx.ConnectError("refused"))
        async with OllamaClient(base_url=base_url) as client:
            with pytest.raises(OllamaConnectionError):
                await client.generate(model="m", prompt="p")


@pytest.mark.asyncio
async def test_base_url_trailing_slash_stripped() -> None:
    client1 = OllamaClient(base_url="http://x:11434/")
    client2 = OllamaClient(base_url="http://x:11434")
    assert client1._base_url == client2._base_url == "http://x:11434"
