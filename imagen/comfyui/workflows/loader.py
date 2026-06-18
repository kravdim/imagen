"""Workflow JSON-шаблоны для разных моделей.

Содержит:
- WORKFLOW_FLUX1: CheckpointLoaderSimple workflow (для flux1-dev-fp8)
- WORKFLOW_FLUX2: UNETLoader + DualCLIPLoader + VAELoader workflow (для flux1-dev)

Каждый workflow — это dict с placeholders вида {{PROMPT}}, {{WIDTH}}, {{STEED}} и т.д.
Loader подставляет реальные значения при генерации.

См. SPEC.md п.8.2.
"""

from __future__ import annotations

import json
import random
import string
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import structlog

from imagen.comfyui.exceptions import ComfyUIError
from imagen.comfyui.prompts import (
    Resolution,
    sanitize_prompt,
)

log = structlog.get_logger(__name__)

Model = Literal["flux1", "flux2"]


# Параметры по умолчанию для каждой модели (из SPEC п.8.2)
DEFAULT_PARAMS: dict[str, dict[str, Any]] = {
    "flux1": {
        "steps": 20,
        "cfg": 1.0,
        "sampler": "euler",
        "scheduler": "simple",
    },
    "flux2": {
        "steps": 28,
        "cfg": 1.0,
        "sampler": "dpmpp_2m",
        "scheduler": "karras",
    },
}


@dataclass
class GenerationParams:
    """Параметры одной генерации."""

    prompt: str
    model: Model
    width: int
    height: int
    steps: int
    cfg: float
    sampler: str
    scheduler: str
    seed: int
    filename_prefix: str
    # Negative prompt (empty string = no negative). Flux ignores it but other
    # models (SDXL, SD3, etc.) will use it. Sanitized like `prompt`.
    negative: str = ""
    # Имена файлов моделей (для подстановки в workflow)
    checkpoint_name: str = ""
    unet_name: str = ""
    clip_t5_name: str = ""
    clip_l_name: str = ""
    vae_name: str = ""


def generate_seed() -> int:
    """Сгенерировать случайный seed."""
    return random.randint(0, 2**31 - 1)


def generate_client_id(length: int = 16) -> str:
    """Сгенерировать уникальный client_id для ComfyUI WebSocket.

    Если в v2 добавим WebSocket — пригодится. Сейчас используется только для совместимости.
    """
    return "".join(random.choices(string.ascii_letters + string.digits, k=length))


class WorkflowLoader:
    """Загрузчик и процессор workflow JSON.

    Подставляет параметры в шаблон, сериализует в JSON для отправки в ComfyUI.
    """

    def __init__(self, workflows_dir: Path) -> None:
        self._workflows_dir = workflows_dir
        self._cache: dict[str, dict] = {}
        log.info("workflow_loader_initialized", workflows_dir=str(workflows_dir))

    def load_template(self, model: Model) -> dict[str, Any]:
        """Загрузить и закешировать шаблон workflow."""
        if model in self._cache:
            return self._cache[model]

        filename = {
            "flux1": "flux1_fp8_t2i.json",
            "flux2": "flux2_full_t2i.json",
        }[model]

        path = self._workflows_dir / filename
        if not path.exists():
            raise ComfyUIError(
                f"Workflow template not found: {path}",
                details=f"model={model}, expected={filename}",
            )

        try:
            template_str = path.read_text(encoding="utf-8")
            template = json.loads(template_str)
        except json.JSONDecodeError as e:
            raise ComfyUIError(
                f"Invalid workflow JSON: {path}",
                details=f"line {e.lineno}, col {e.colno}: {e.msg}",
            ) from e

        self._cache[model] = template
        log.debug("workflow_template_loaded", model=model, nodes=len(template))
        return template

    def render(self, params: GenerationParams) -> dict[str, Any]:
        """Подставить параметры в шаблон и вернуть готовый workflow dict.

        Шаблон — валидный JSON, в котором placeholder'ы стоят как строки "<<KEY>>".
        Для каждого placeholder подставляем значение С ПРАВИЛЬНЫМ JSON-ТИПОМ:
        - числа (int/float) подставляются как голые числа
        - строки подставляются как JSON-строки
        - PROMPT проходит через json.dumps (экранирование)

        Безопасность:
        - Промпт экранируется через json.dumps (защита от JSON-injection)
        - Числовые параметры конвертируются в int/float (защита от подмены типов)
        """
        template = self.load_template(params.model)

        # Подготовка значений: для каждого placeholder — финальное JSON-представление
        safe_prompt = sanitize_prompt(params.prompt)
        # json.dumps возвращает строку в кавычках: "..."
        prompt_as_json = json.dumps(safe_prompt, ensure_ascii=False)
        # Negative prompt: same sanitization as the main prompt. Empty string
        # (default) is fine — ComfyUI/Flux treat it as "no negative".
        safe_negative = sanitize_prompt(params.negative or "")
        negative_as_json = json.dumps(safe_negative, ensure_ascii=False)

        # Значения которые подставляем в шаблон ВМЕСТО строки "<<KEY>>"
        # (включая кавычки вокруг placeholder, чтобы убрать JSON-строковое обрамление)
        # Числа — без кавычек (raw JSON number)
        # Строки — в кавычках (raw JSON string)
        replacements: dict[str, str] = {
            "PROMPT": prompt_as_json,  # уже JSON-строка с экранированием
            "NEGATIVE": negative_as_json,  # уже JSON-строка с экранированием
            "WIDTH": str(int(params.width)),
            "HEIGHT": str(int(params.height)),
            "SEED": str(int(params.seed)),
            "STEPS": str(int(params.steps)),
            "CFG": str(float(params.cfg)),
            "SAMPLER": json.dumps(str(params.sampler)),
            "SCHEDULER": json.dumps(str(params.scheduler)),
            "FILENAME_PREFIX": json.dumps(str(params.filename_prefix)),
            "CKPT_NAME": json.dumps(str(params.checkpoint_name)),
            "UNET_NAME": json.dumps(str(params.unet_name)),
            "CLIP_T5": json.dumps(str(params.clip_t5_name)),
            "CLIP_L": json.dumps(str(params.clip_l_name)),
            "VAE_NAME": json.dumps(str(params.vae_name)),
        }

        # Сериализуем шаблон обратно в JSON-строку и заменяем placeholder'ы
        # (включая обрамляющие кавычки, чтобы убрать string-обёртку)
        template_str = json.dumps(template, ensure_ascii=False)
        for key, value in replacements.items():
            placeholder = f'"<<{key}>>"'
            template_str = template_str.replace(placeholder, value)

        try:
            rendered = json.loads(template_str)
        except json.JSONDecodeError as e:
            raise ComfyUIError(
                "Failed to render workflow",
                details=f"line {e.lineno}, col {e.colno}: {e.msg}. "
                f"Substitution may have introduced invalid JSON.",
            ) from e

        # Проверка: не осталось ли placeholder'ов (защита от опечаток)
        if "<<" in template_str and ">>" in template_str:
            import re

            remaining = re.findall(r"<<[A-Z_]+>>", template_str)
            raise ComfyUIError(
                f"Unresolved placeholders: {remaining}",
                details="Возможно, в шаблоне есть placeholder, для которого нет замены",
            )

        log.debug(
            "workflow_rendered",
            model=params.model,
            nodes=len(rendered),
            width=params.width,
            height=params.height,
            steps=params.steps,
            seed=params.seed,
        )
        return rendered

    def build_params(
        self,
        *,
        prompt: str,
        model: Model,
        resolution: Resolution,
        filename_prefix: str,
        steps: int | None = None,
        cfg: float | None = None,
        sampler: str | None = None,
        scheduler: str | None = None,
        seed: int | None = None,
        negative: str | None = None,
        # Имена моделей (из settings, но можно переопределить)
        checkpoint_name: str = "",
        unet_name: str = "",
        clip_t5_name: str = "",
        clip_l_name: str = "",
        vae_name: str = "",
    ) -> GenerationParams:
        """Удобный конструктор GenerationParams с дефолтами из DEFAULT_PARAMS.

        Промпт санитизируется (удаляются управляющие символы, обрезается длина).
        Negative prompt (если задан) проходит ту же санитизацию.
        """
        defaults = DEFAULT_PARAMS[model]
        return GenerationParams(
            prompt=sanitize_prompt(prompt),
            negative=sanitize_prompt(negative or ""),
            model=model,
            width=resolution.width,
            height=resolution.height,
            steps=steps or defaults["steps"],
            cfg=cfg if cfg is not None else defaults["cfg"],
            sampler=sampler or defaults["sampler"],
            scheduler=scheduler or defaults["scheduler"],
            seed=seed if seed is not None else generate_seed(),
            filename_prefix=filename_prefix,
            checkpoint_name=checkpoint_name,
            unet_name=unet_name,
            clip_t5_name=clip_t5_name,
            clip_l_name=clip_l_name,
            vae_name=vae_name,
        )
