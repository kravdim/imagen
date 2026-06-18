"""Entry point for `python -m imagen`.

Использование:
    uv run python -m imagen          # запуск бота
    uv run python -m imagen --help   # справка (планируется)
"""

from __future__ import annotations

import sys

from imagen.main import main

if __name__ == "__main__":
    sys.exit(main() or 0)
