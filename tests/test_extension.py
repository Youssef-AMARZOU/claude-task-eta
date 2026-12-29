import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from claude_task_eta.parsers import Context, parse_progress
from claude_task_eta.runtime import DEFAULT_PORT

ROOT = Path(__file__).parent.parent
EXTENSION = ROOT / "extension"
if not EXTENSION.is_dir():
    pytest.skip("no extension in this copy", allow_module_level=True)


def test_manifest_asks_for_no_more_than_needed():
    manifest = json.loads((EXTENSION / "manifest.json").read_text("utf-8"))
    assert manifest["manifest_version"] == 3
    assert manifest["host_permissions"] == [f"http://127.0.0.1:{DEFAULT_PORT}/*"]
    assert [c["matches"] for c in manifest["content_scripts"]] == [["https://claude.ai/*"]]
    assert not {"permissions", "optional_permissions", "web_accessible_resources", "externally_connectable"} & set(manifest)
    assert f'version = "{manifest["version"]}"' in (ROOT / "pyproject.toml").read_text("utf-8")
    for name in [manifest["background"]["service_worker"], *manifest["content_scripts"][0]["js"]]:
        assert (EXTENSION / name).is_file()
        assert name in (ROOT / "scripts" / "install-extension.ps1").read_text("utf-8")


def test_no_token_is_shipped():
    assert "token.json" in (ROOT / ".gitignore").read_text("utf-8").split()
    example = json.loads((EXTENSION / "token.example.json").read_text("utf-8"))
    assert set(example) == {"port", "token"} and not re.fullmatch(r"[\w-]{43}", example["token"])


@pytest.mark.parametrize("name", ["install-tool.ps1", "install-extension.ps1", "demo-live.ps1"])
def test_scripts_are_ascii(name):
    # Windows PowerShell 5.1 misreads anything else in a file without a BOM.
    (ROOT / "scripts" / name).read_bytes().decode("ascii")


def test_demo_lines_are_understood():
    text = (ROOT / "scripts" / "demo-live.ps1").read_text("ascii")
    line = re.search(r"'(\[#.*?s\])'", text)[1].format(480, 960, 50, 20)
    p = parse_progress(line, Context())
    assert (p.tool, p.pct(), p.speed) == ("aria2c", 50, 24 * 2**20)


def test_node_suite():
    node = shutil.which("node")
    if not node:
        pytest.skip("needs Node.js")
    r = subprocess.run([node, "--test", str(ROOT / "tests" / "extension" / "extension.test.mjs")],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
    assert r.returncode == 0, r.stdout.decode("utf-8", "replace")
