import json
import os
import subprocess
import sys

import pytest

from claude_task_eta import state


def event(path, tool="Bash", **extra):
    # Keys observed from Claude Code 2.1.358 for a background command.
    return {"session_id": "s1", "transcript_path": "t", "cwd": "/w", "prompt_id": "p", "permission_mode": "default",
            "hook_event_name": "PostToolUse", "tool_name": tool, "tool_use_id": "toolu_1", "duration_ms": 33,
            "tool_input": {"command": "x", "run_in_background": True},
            "tool_response": {"stdout": "", "stderr": "", "interrupted": False, "backgroundTaskId": "a",
                              "backgroundOutputPath": str(path)}, **extra}


def hook(payload):
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    r = subprocess.run([sys.executable, "-m", "claude_task_eta.hook"], input=data, capture_output=True,
                       env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}, timeout=20)
    assert (r.returncode, r.stdout, r.stderr) == (0, b"", b"")


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_attaches_to_the_running_step(make_log, tool):
    log = make_log()
    state.init("s1", "T", "A|B")
    state.start_step("s1", 2)
    hook(event(log, tool))
    assert [len(s["logs"]) for s in state.load("s1")["steps"]] == [0, 1]


def test_without_init_keeps_only_a_name(make_log):
    hook(event(make_log()))
    assert [p.name for p in state.state_dir().iterdir()] == ["names"]


def test_fails_open(tmp_path, make_log):
    log = make_log()
    state.init("s1", "T", "A")
    hook(event(log))  # no step is running
    state.start_step("s1", 1)
    before = state.load("s1")
    for bad in (b"", b"{", b'"backgroundOutputPath"', b"\xff\x00", {"tool_response": {"stdout": "hi"}},
                event(tmp_path / "secret"), event(log, session_id="../s1"), event(log, session_id=None),
                {**event(log), "tool_response": {"backgroundOutputPath": 5}}):
        hook(bad)
    assert state.load("s1") == before
    (state.state_dir() / "s1.json").write_text("broken")
    hook(event(log))


def test_common_case_imports_nothing_heavy():
    code = ("import sys, claude_task_eta.hook as h\nh.main()\n"
            "assert not {'json', 'rich', 'claude_task_eta.state', 'claude_task_eta.logs'} & set(sys.modules)")
    subprocess.run([sys.executable, "-S", "-c", code], input=b'{"tool_response":{"stdout":"hi"}}', check=True,
                   env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)})
