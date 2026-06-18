"""Тесты для workflows/loader.py."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from imagen.comfyui.exceptions import ComfyUIError
from imagen.comfyui.prompts import Resolution
from imagen.comfyui.workflows.loader import (
    DEFAULT_PARAMS,
    GenerationParams,
    WorkflowLoader,
    generate_client_id,
    generate_seed,
)


@pytest.fixture
def loader() -> WorkflowLoader:
    # Внутрипакетный путь к workflow-шаблонам
    workflows_dir = Path(__file__).resolve().parents[2] / "imagen" / "comfyui" / "workflows"
    return WorkflowLoader(workflows_dir=workflows_dir)


class TestGenerateSeed:
    def test_returns_int(self) -> None:
        seed = generate_seed()
        assert isinstance(seed, int)

    def test_in_range(self) -> None:
        for _ in range(100):
            assert 0 <= generate_seed() <= 2**31 - 1

    def test_different_values(self) -> None:
        seeds = {generate_seed() for _ in range(50)}
        assert len(seeds) > 40  # очень маловероятно столько коллизий


class TestGenerateClientId:
    def test_length(self) -> None:
        cid = generate_client_id(16)
        assert len(cid) == 16

    def test_alphanumeric(self) -> None:
        cid = generate_client_id(32)
        assert cid.isalnum()


class TestWorkflowLoader:
    def test_load_flux1(self, loader: WorkflowLoader) -> None:
        template = loader.load_template("flux1")
        assert "1" in template
        assert "7" in template
        # CheckpointLoaderSimple
        assert template["1"]["class_type"] == "CheckpointLoaderSimple"
        # SaveImage — последний узел
        assert template["7"]["class_type"] == "SaveImage"
        # KSampler для sampler
        assert template["5"]["class_type"] == "KSampler"

    def test_load_flux2(self, loader: WorkflowLoader) -> None:
        template = loader.load_template("flux2")
        # UNETLoader + DualCLIPLoader + VAELoader
        assert template["1"]["class_type"] == "UNETLoader"
        assert template["2"]["class_type"] == "DualCLIPLoader"
        assert template["2"]["inputs"]["type"] == "flux"
        assert template["3"]["class_type"] == "VAELoader"

    def test_caching(self, loader: WorkflowLoader) -> None:
        t1 = loader.load_template("flux1")
        t2 = loader.load_template("flux1")
        # Кеш — возвращаем тот же объект
        assert t1 is t2

    def test_missing_template(self, tmp_path: Path) -> None:
        bad_loader = WorkflowLoader(workflows_dir=tmp_path)
        with pytest.raises(ComfyUIError, match="Workflow template not found"):
            bad_loader.load_template("flux1")


class TestRenderFlux1:
    def test_basic_render(self, loader: WorkflowLoader) -> None:
        params = GenerationParams(
            prompt="a beautiful sunset",
            model="flux1",
            width=1024,
            height=1024,
            steps=20,
            cfg=1.0,
            sampler="euler",
            scheduler="simple",
            seed=12345,
            filename_prefix="imagen/test/001",
            checkpoint_name="flux1-dev-fp8.safetensors",
        )
        workflow = loader.render(params)

        # Промпт в правильном узле
        assert workflow["2"]["inputs"]["text"] == "a beautiful sunset"
        # Чекпойнт подставлен
        assert workflow["1"]["inputs"]["ckpt_name"] == "flux1-dev-fp8.safetensors"
        # KSampler параметры
        ks = workflow["5"]["inputs"]
        assert ks["seed"] == 12345
        assert ks["steps"] == 20
        assert ks["cfg"] == 1.0
        assert ks["sampler_name"] == "euler"
        assert ks["scheduler"] == "simple"
        # EmptyLatentImage размеры
        latent = workflow["4"]["inputs"]
        assert latent["width"] == 1024
        assert latent["height"] == 1024
        # Filename prefix
        assert workflow["7"]["inputs"]["filename_prefix"] == "imagen/test/001"

    def test_no_placeholders_left(self, loader: WorkflowLoader) -> None:
        """После подстановки в JSON не должно остаться <<...>>."""
        params = GenerationParams(
            prompt="test",
            model="flux1",
            width=1024,
            height=1024,
            steps=20,
            cfg=1.0,
            sampler="euler",
            scheduler="simple",
            seed=42,
            filename_prefix="test",
            checkpoint_name="ckpt.safetensors",
        )
        workflow = loader.render(params)
        # Сериализуем обратно и ищем placeholder
        rendered = json.dumps(workflow)
        assert "<<" not in rendered
        assert ">>" not in rendered


class TestRenderFlux2:
    def test_basic_render(self, loader: WorkflowLoader) -> None:
        params = GenerationParams(
            prompt="cinematic portrait",
            model="flux2",
            width=1024,
            height=1024,
            steps=28,
            cfg=1.0,
            sampler="dpmpp_2m",
            scheduler="karras",
            seed=99999,
            filename_prefix="imagen/test/002",
            unet_name="flux1-dev.safetensors",
            clip_t5_name="t5xxl_fp8_e4m3fn.safetensors",
            clip_l_name="clip_l.safetensors",
            vae_name="flux-vae-bf16.safetensors",
        )
        workflow = loader.render(params)

        # UNET + DualCLIP + VAE
        assert workflow["1"]["inputs"]["unet_name"] == "flux1-dev.safetensors"
        assert workflow["2"]["inputs"]["clip_name1"] == "t5xxl_fp8_e4m3fn.safetensors"
        assert workflow["2"]["inputs"]["clip_name2"] == "clip_l.safetensors"
        assert workflow["2"]["inputs"]["type"] == "flux"
        assert workflow["3"]["inputs"]["vae_name"] == "flux-vae-bf16.safetensors"

        # Промпт
        assert workflow["4"]["inputs"]["text"] == "cinematic portrait"
        # KSampler
        ks = workflow["7"]["inputs"]
        assert ks["seed"] == 99999
        assert ks["steps"] == 28
        assert ks["sampler_name"] == "dpmpp_2m"
        assert ks["scheduler"] == "karras"


class TestPromptInjection:
    """Проверка защиты от prompt-injection (XSS, JSON-брейк)."""

    def test_quotes_in_prompt(self, loader: WorkflowLoader) -> None:
        """Промпт с кавычками не ломает JSON."""
        params = GenerationParams(
            prompt='She said "hello" and he said "hi"',
            model="flux1",
            width=1024,
            height=1024,
            steps=20,
            cfg=1.0,
            sampler="euler",
            scheduler="simple",
            seed=1,
            filename_prefix="x",
            checkpoint_name="c.safetensors",
        )
        workflow = loader.render(params)
        # Текст сохранён как строка (с экранированными кавычками)
        text = workflow["2"]["inputs"]["text"]
        assert text == 'She said "hello" and he said "hi"'
        # Workflow всё ещё валидный JSON (можно сериализовать)
        json.dumps(workflow)

    def test_newlines_in_prompt(self, loader: WorkflowLoader) -> None:
        params = GenerationParams(
            prompt="line1\nline2\nline3",
            model="flux1",
            width=1024,
            height=1024,
            steps=20,
            cfg=1.0,
            sampler="euler",
            scheduler="simple",
            seed=1,
            filename_prefix="x",
            checkpoint_name="c.safetensors",
        )
        workflow = loader.render(params)
        text = workflow["2"]["inputs"]["text"]
        assert "line1" in text
        assert "line2" in text
        assert "line3" in text

    def test_backslashes_in_prompt(self, loader: WorkflowLoader) -> None:
        params = GenerationParams(
            prompt="C:\\path\\to\\file",
            model="flux1",
            width=1024,
            height=1024,
            steps=20,
            cfg=1.0,
            sampler="euler",
            scheduler="simple",
            seed=1,
            filename_prefix="x",
            checkpoint_name="c.safetensors",
        )
        workflow = loader.render(params)
        text = workflow["2"]["inputs"]["text"]
        assert text == "C:\\path\\to\\file"
        # И весь workflow — валидный JSON
        json.dumps(workflow)

    def test_control_chars_stripped(self, loader: WorkflowLoader) -> None:
        """Управляющие символы удаляются санитайзером ДО подстановки.

        Используем build_params (он вызывает sanitize_prompt).
        """
        built = loader.build_params(
            prompt="hello\x00\x07\x1bworld",
            model="flux1",
            resolution=Resolution(1024, 1024),
            filename_prefix="x",
            checkpoint_name="c.safetensors",
        )
        assert "\x00" not in built.prompt
        assert "\x07" not in built.prompt
        assert "\x1b" not in built.prompt
        assert built.prompt == "helloworld"


class TestBuildParams:
    def test_defaults_flux1(self, loader: WorkflowLoader) -> None:
        params = loader.build_params(
            prompt="test",
            model="flux1",
            resolution=Resolution(1024, 1024),
            filename_prefix="x",
            checkpoint_name="c.safetensors",
        )
        assert params.steps == DEFAULT_PARAMS["flux1"]["steps"]
        assert params.cfg == DEFAULT_PARAMS["flux1"]["cfg"]
        assert params.sampler == DEFAULT_PARAMS["flux1"]["sampler"]
        assert params.scheduler == DEFAULT_PARAMS["flux1"]["scheduler"]
        assert params.width == 1024
        assert params.height == 1024
        assert isinstance(params.seed, int)

    def test_defaults_flux2(self, loader: WorkflowLoader) -> None:
        params = loader.build_params(
            prompt="test",
            model="flux2",
            resolution=Resolution(1024, 1024),
            filename_prefix="x",
            unet_name="u.safetensors",
            clip_t5_name="t5.safetensors",
            clip_l_name="clip_l.safetensors",
            vae_name="v.safetensors",
        )
        assert params.steps == DEFAULT_PARAMS["flux2"]["steps"]
        assert params.sampler == "dpmpp_2m"
        assert params.scheduler == "karras"

    def test_explicit_seed_kept(self, loader: WorkflowLoader) -> None:
        params = loader.build_params(
            prompt="test",
            model="flux1",
            resolution=Resolution(1024, 1024),
            filename_prefix="x",
            checkpoint_name="c.safetensors",
            seed=42,
        )
        assert params.seed == 42

    def test_prompt_is_sanitized(self, loader: WorkflowLoader) -> None:
        params = loader.build_params(
            prompt="hello\x00world",
            model="flux1",
            resolution=Resolution(1024, 1024),
            filename_prefix="x",
            checkpoint_name="c.safetensors",
        )
        assert "\x00" not in params.prompt


class TestNegativePrompt:
    """Regression for Question #1 from audit: negative_prompt was stored in DB
    but never injected into the workflow JSON, so Flux (and any future model
    that supports negative prompts) had no way to use it."""

    def test_generation_params_has_negative_field(self) -> None:
        """GenerationParams must carry a negative string (empty by default)."""
        params = GenerationParams(
            prompt="x",
            model="flux1",
            width=1024,
            height=1024,
            steps=20,
            cfg=1.0,
            sampler="euler",
            scheduler="simple",
            seed=1,
            filename_prefix="x",
            checkpoint_name="c.safetensors",
        )
        assert params.negative == ""

    def test_flux1_workflow_includes_negative(self, loader: WorkflowLoader) -> None:
        """flux1 workflow node 3 (CLIPTextEncode negative) must receive the
        negative prompt value (or empty string when not provided)."""
        params = loader.build_params(
            prompt="a beautiful sunset",
            model="flux1",
            resolution=Resolution(1024, 1024),
            filename_prefix="x",
            checkpoint_name="c.safetensors",
            negative="ugly, blurry, lowres",
        )
        assert params.negative == "ugly, blurry, lowres"
        workflow = loader.render(params)
        # node 3 = negative CLIPTextEncode in flux1_fp8_t2i.json
        assert workflow["3"]["class_type"] == "CLIPTextEncode"
        assert workflow["3"]["inputs"]["text"] == "ugly, blurry, lowres"
        # Positive prompt (node 2) is unaffected
        assert workflow["2"]["inputs"]["text"] == "a beautiful sunset"

    def test_flux2_workflow_includes_negative(self, loader: WorkflowLoader) -> None:
        """flux2 workflow node 5 (CLIPTextEncode negative) must receive the
        negative prompt value."""
        params = loader.build_params(
            prompt="cinematic portrait",
            model="flux2",
            resolution=Resolution(1024, 1024),
            filename_prefix="x",
            unet_name="u.safetensors",
            clip_t5_name="t5.safetensors",
            clip_l_name="clip_l.safetensors",
            vae_name="v.safetensors",
            negative="deformed, bad anatomy",
        )
        assert params.negative == "deformed, bad anatomy"
        workflow = loader.render(params)
        # node 5 = negative CLIPTextEncode in flux2_full_t2i.json
        assert workflow["5"]["class_type"] == "CLIPTextEncode"
        assert workflow["5"]["inputs"]["text"] == "deformed, bad anatomy"
        # Positive prompt (node 4) is unaffected
        assert workflow["4"]["inputs"]["text"] == "cinematic portrait"

    def test_negative_empty_by_default(self, loader: WorkflowLoader) -> None:
        """When user provides no negative, the workflow must still be valid
        (negative node text is empty string, not None or placeholder)."""
        params = loader.build_params(
            prompt="a cat",
            model="flux1",
            resolution=Resolution(1024, 1024),
            filename_prefix="x",
            checkpoint_name="c.safetensors",
        )
        assert params.negative == ""
        workflow = loader.render(params)
        assert workflow["3"]["inputs"]["text"] == ""

    def test_negative_with_special_chars_is_safe(self, loader: WorkflowLoader) -> None:
        """Negative prompt with JSON-significant chars must not break the
        workflow JSON (sanitize + json.dumps)."""
        params = loader.build_params(
            prompt="test",
            model="flux1",
            resolution=Resolution(1024, 1024),
            filename_prefix="x",
            checkpoint_name="c.safetensors",
            negative='quotes "inside" and \\backslashes\\ and \nnewlines',
        )
        workflow = loader.render(params)
        # Workflow must still be valid JSON
        json.dumps(workflow)
        # And roundtrip the negative exactly
        assert (
            workflow["3"]["inputs"]["text"]
            == 'quotes "inside" and \\backslashes\\ and \nnewlines'
        )
