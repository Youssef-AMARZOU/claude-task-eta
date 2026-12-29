import os

import pytest


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Every test gets its own Claude temp folder and state folder."""
    monkeypatch.setenv("CLAUDE_CODE_TMPDIR", str(tmp_path))
    monkeypatch.setenv("CLAUDE_TASK_ETA_DIR", str(tmp_path / "state"))
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    monkeypatch.delenv("CLAUDE_TASK_ETA_SESSION", raising=False)


@pytest.fixture
def make_log(tmp_path):
    root = tmp_path / ("claude" if os.name == "nt" else f"claude-{os.getuid()}")

    def make(name="a", session="s1", text="start\n", age=0.0):
        folder = root / "proj" / session / "tasks"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{name}.output"
        path.write_bytes(text.encode())
        if age:
            at = path.stat().st_mtime - age
            os.utime(path, (at, at))
        return path

    return make


@pytest.fixture
def add():
    def append(path, text):
        with open(path, "ab") as f:
            f.write(text.encode())

    return append
