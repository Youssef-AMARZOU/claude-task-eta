"""Copies the plugin without its tests, and zips it, to save it to a claude.ai account.

    python scripts/package-plugin.py OUTPUT_FOLDER
"""
import shutil
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
out = Path(sys.argv[1]).resolve() / "task-eta-strip"
if out.exists():
    sys.exit(f"{out} already exists")
shutil.copytree(root / "plugin", out,
                ignore=shutil.ignore_patterns("*.test.tsx", "claude-code*", "tsconfig.json", "__pycache__"))
archive = shutil.make_archive(str(out), "zip", out)
print(shutil.move(archive, out.with_suffix(".plugin")))
