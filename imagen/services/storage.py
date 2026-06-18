"""Image storage: save generated images from ComfyUI to local filesystem.

Layout: {output_dir}/{YYYY}/{MM}/{DD}/{filename}.png
Filename: deterministic sha256 of (timestamp, user_id, prompt) truncated to 12 hex chars.
"""

from __future__ import annotations

import hashlib
import time
from datetime import timezone, datetime
from pathlib import Path

from imagen.logging import get_logger

logger = get_logger(__name__)


class ImageStorage:
    """Saves and manages generated images on local disk.

    Layout: {output_dir}/{YYYY}/{MM}/{DD}/{hash}.png
    """

    def __init__(self, output_dir: Path) -> None:
        self._output_dir = output_dir
        self._output_dir.mkdir(parents=True, exist_ok=True)
        logger.info("image_storage_initialized", output_dir=str(output_dir))

    @staticmethod
    def make_relative_path(
        user_id: int,
        prompt: str,
        *,
        suffix: str = ".png",
    ) -> str:
        """Generate a deterministic relative path for a generated image.

        Path format: {YYYY}/{MM}/{DD}/{hash12}{suffix}
        Hash: sha256(user_id || timestamp_us || prompt)[:12]

        Args:
            user_id: Telegram user ID (for uniqueness across users).
            prompt: Final prompt sent to ComfyUI.
            suffix: File extension (default ".png").

        Returns:
            Relative path string like "2026/06/14/a3f7d2e1b8c4.png".
        """
        # Microsecond timestamp for uniqueness even at high QPS
        ts = time.time_ns()
        # Deterministic but unique per (user, time, prompt)
        h = hashlib.sha256(f"{user_id}|{ts}|{prompt}".encode()).hexdigest()[:12]

        now = datetime.now(timezone.utc)
        return f"{now.year:04d}/{now.month:02d}/{now.day:02d}/{h}{suffix}"

    def get_absolute_path(self, relative_path: str) -> Path:
        """Convert a relative path to absolute (must be inside output_dir)."""
        abs_path = (self._output_dir / relative_path).resolve()
        # Defense-in-depth: ensure the resolved path is inside output_dir
        try:
            abs_path.relative_to(self._output_dir.resolve())
        except ValueError as e:
            raise ValueError(
                f"Path traversal detected: {relative_path!r} resolves outside {self._output_dir}"
            ) from e
        return abs_path

    def save_bytes(
        self,
        content: bytes,
        relative_path: str,
    ) -> tuple[Path, int]:
        """Save raw bytes to disk at the given relative path.

        Returns:
            (absolute_path, size_in_bytes).
        """
        abs_path = self.get_absolute_path(relative_path)
        abs_path.parent.mkdir(parents=True, exist_ok=True)
        abs_path.write_bytes(content)
        size = len(content)
        logger.info(
            "image_saved",
            path=str(abs_path),
            bytes=size,
            rel=relative_path,
        )
        return abs_path, size

    def delete(self, relative_path: str) -> bool:
        """Delete image at relative path. Returns True if existed and was deleted."""
        abs_path = self.get_absolute_path(relative_path)
        if abs_path.exists():
            abs_path.unlink()
            logger.info("image_deleted", rel=relative_path)
            return True
        return False

    def exists(self, relative_path: str) -> bool:
        """Check if image exists at relative path."""
        return self.get_absolute_path(relative_path).exists()

    def file_size(self, relative_path: str) -> int:
        """Return size in bytes (0 if not exists)."""
        abs_path = self.get_absolute_path(relative_path)
        if not abs_path.exists():
            return 0
        return abs_path.stat().st_size

    def total_size(self) -> int:
        """Total bytes used by all images in output_dir (recursive)."""
        total = 0
        for f in self._output_dir.rglob("*"):
            if f.is_file():
                total += f.stat().st_size
        return total

    def count_files(self) -> int:
        """Total number of image files in output_dir (recursive)."""
        return sum(1 for f in self._output_dir.rglob("*") if f.is_file())
