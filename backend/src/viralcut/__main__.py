"""Enable ``python -m viralcut``."""

from __future__ import annotations

import sys

from viralcut.cli import main

if __name__ == "__main__":
    sys.exit(main())
