"""Sandbox entrypoint for predicted-perps-week-01: copies PREDICTED.json to /output."""
import os
import shutil
from pathlib import Path


def main() -> int:
    here = Path(__file__).resolve().parent
    src = here / "PREDICTED.json"
    if not src.exists():
        src = Path("/bot/PREDICTED.json")
    out_dir = Path(os.environ.get("OUTPUT_DIR", "/output"))
    out_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, out_dir / "PREDICTED.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
