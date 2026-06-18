"""Прямой e2e тест: orchestrator + ComfyUI (минуя Telegram).

Симулирует что прислал пользователь — без Telegram polling.
"""
import asyncio
import sys
from pathlib import Path

# Make imagen package importable
sys.path.insert(0, str(Path(__file__).parent))

from imagen.config import settings
from imagen.comfyui.client import ComfyUIClient
from imagen.comfyui.workflows.loader import WorkflowLoader
from imagen.services.ollama import OllamaClient
from imagen.services.orchestrator import GenerationOrchestrator, UserGenSettings
from imagen.services.polisher import PromptPolisher
from imagen.services.storage import ImageStorage


async def main() -> int:
    print("=== Direct E2E test ===")
    print(f"ComfyUI: {settings.comfyui_base_url}")
    print(f"Ollama: {settings.ollama_base_url}")
    print(f"Output: {settings.output_dir}")
    print(f"DB:     {settings.db_path}")
    print()

    comfyui = ComfyUIClient(
        base_url=settings.comfyui_base_url,
        timeout_sec=settings.comfyui_timeout_sec,
        poll_interval_sec=settings.comfyui_poll_interval_sec,
    )
    loader = WorkflowLoader(workflows_dir=Path(settings.workflows_dir))
    polisher = PromptPolisher(ollama_client_factory=OllamaClient)
    storage = ImageStorage(output_dir=Path(settings.output_dir))

    async with comfyui:
        orch = GenerationOrchestrator(
            comfyui_client=comfyui,
            workflow_loader=loader,
            polisher=polisher,
            storage=storage,
        )

        # Three test cases
        test_cases = [
            ("кот на крыше", "auto (heuristic)"),
            ("detailed prompt: a fluffy tabby cat sitting on a red tile roof at sunset, golden hour lighting, 35mm film, shallow depth of field", "auto (verbatim — detailed)"),
        ]

        for prompt, mode in test_cases:
            print(f"\n--- Test: {mode} ---")
            print(f"Prompt: {prompt[:80]}")

            settings_obj = UserGenSettings(
                user_id=999,
                model="flux1",
                aspect="1:1",
                steps=8,  # few steps for fast test
                seed=42,
                negative=None,
                force_mode=None,
            )

            last_stage = ["init"]
            async def on_progress(stage: str, info: dict) -> None:
                last_stage[0] = stage
                print(f"  [{stage}]")

            outcome = await orch.generate(
                user_id=999,
                raw_prompt=prompt,
                user_settings=settings_obj,
                progress_callback=on_progress,
            )

            if outcome.success:
                size_kb = (outcome.image_bytes or 0) / 1024
                print(f"✅ SUCCESS in {outcome.duration_sec:.1f}s")
                print(f"   File: {outcome.image_path}")
                print(f"   Size: {size_kb:.1f} KB")
                print(f"   Mode: {outcome.polished.mode} (was_polished={outcome.polished.was_polished})")
            else:
                print(f"❌ FAILED: {outcome.error}")

    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
