"""Submit an explicit browser observation manifest to the local app."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.cli.browser_import import main

if __name__ == "__main__":
    raise SystemExit(main())
