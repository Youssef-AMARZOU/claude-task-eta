import json
import os
import subprocess
import sys

import pytest

from claude_task_eta import state
from claude_task_eta.cli import main


def run(*args):
    return main([*args, "--session", "s1"])


def test_life_of_a_pipeline(capsys, make_log):
    assert run("init", "--title", "Reel", "--steps", "Get|Cut|Render") == 0
    assert run("step", "1") == 0
    assert run("attach", "--file", str(make_log())) == 0
    assert run("step", "2", "--label", "Trim") == 0
    assert capsys.readouterr().out.splitlines()[1:] == ["step 1/3: Get", "attached a.output to step 1", "step 2/3: Trim"]
    s = state.load("s1")
    assert [x["status"] for x in s["steps"]] == ["done", "running", "pending"]
    assert (s["schema_version"], s["revision"], len(s["steps"][0]["logs"])) == (1, 4, 1)
    assert run("fail", "--message", "bad\x1b[31m codec") == 0
    s = state.load("s1")
    assert (s["status"], s["steps"][1]["status"], s["message"]) == ("failed", "failed", "bad codec")
    assert run("step", "2") == 0 and run("done") == 0
    assert state.load("s1")["status"] == "done"


@pytest.mark.parametrize("number", ["0", "-1", "4", "x"])
def test_step_numbers_start_at_1(number, capsys):
    run("init", "--title", "T", "--steps", "A|B|C")
    assert run("step", number) == 2
    err = capsys.readouterr().err
    assert err.startswith("claude-task-eta: ") and err.count("\n") == 1
    if number in "04":
        assert "numbered from 1" in err and "has 3" in err
    assert run("step", "1") == 0
    assert state.load("s1")["steps"][0] == {"label": "A", "status": "running", "logs": []}


def test_exit_codes(capsys, monkeypatch, make_log):
    log = str(make_log())
    assert main(["done"]) == 3
    assert run("step", "1") == 4
    assert run("init", "--title", "T") == 2
    assert run("init", "--title", "T", "--steps", "A||B") == 2
    assert main(["init", "--title", "T", "--steps", "A", "--session", "../x"]) == 2
    run("init", "--title", "T", "--steps", "A")
    assert run("attach", "--file", log) == 2  # no step is running
    path = state.state_dir() / "s1.json"
    path.write_text("{oops")
    assert run("done") == 4
    path.write_text(json.dumps({"schema_version": 2}))
    assert run("done") == 4 and "upgrade" in capsys.readouterr().err
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s1")
    assert main(["init", "--title", "T", "--steps", "A"]) == 0


def test_concurrent_processes_lose_no_update(tmp_path):
    state.init("s1", "T", "A")
    state.start_step("s1", 1)
    code = ("import sys;from pathlib import Path;from claude_task_eta import state\n"
            "for i in range(5): state.attach('s1', Path(f'/x/{sys.argv[1]}-{i}.output'), timeout=30)")
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    workers = [subprocess.Popen([sys.executable, "-c", code, str(n)], env=env) for n in range(8)]
    while any(w.poll() is None for w in workers):
        assert state.load("s1")["schema_version"] == 1  # a reader never sees half a file
    assert [w.returncode for w in workers] == [0] * 8
    s = state.load("s1")
    assert len(set(s["steps"][0]["logs"])) == 40 and s["revision"] == 42
    assert sorted(p.name for p in state.state_dir().iterdir()) == ["s1.json", "s1.lock"]


def test_replace_retries_when_a_reader_blocks_it(monkeypatch):
    real, calls = os.replace, []

    def flaky(a, b):
        calls.append(1)
        if len(calls) < 4:
            raise PermissionError(13, "in use")
        real(a, b)

    monkeypatch.setattr(os, "replace", flaky)
    state.init("s1", "T", "A")
    assert len(calls) == 4 and state.load("s1")


def test_held_lock_times_out():
    state.init("s1", "T", "A")
    with state.locked("s1"):
        with pytest.raises(state.TaskEtaError, match="locked"):
            state._update("s1", lambda s: None, timeout=0.05)


@pytest.mark.skipif(os.name == "nt", reason="needs symlinks")
def test_planted_state_folder_is_refused(tmp_path, monkeypatch):
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    monkeypatch.setenv("CLAUDE_TASK_ETA_DIR", str(tmp_path / "link"))
    assert run("init", "--title", "T", "--steps", "A") == 1
    assert not list((tmp_path / "real").iterdir())


@pytest.mark.parametrize("encoding", ["cp1252", "ascii"])
def test_output_survives_a_legacy_code_page(encoding):
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path), "PYTHONIOENCODING": encoding, "PYTHONUTF8": "0"}

    def cli(*args):
        return subprocess.run([sys.executable, "-m", "claude_task_eta", *args, "--session", "s1"],
                              env=env, capture_output=True)

    assert cli("init", "--title", "Été 🎬", "--steps", "Télécharger|Rendu → mp4 🎬").returncode == 0
    r = cli("step", "2")
    assert (r.returncode, r.stderr) == (0, b"") and r.stdout.startswith(b"step 2/2: Rendu ")
    assert state.load("s1")["steps"][1]["label"] == "Rendu → mp4 🎬"


def blocked_reads(monkeypatch, failures):
    """Make reading the state fail as Windows does while it is being replaced."""
    real, calls = open, []

    def flaky(path, *args, **kwargs):
        if str(path).endswith("s1.json"):
            calls.append(1)
            if len(calls) <= failures:
                raise PermissionError(13, "in use")
        return real(path, *args, **kwargs)

    monkeypatch.setattr("builtins.open", flaky)
    return calls


def test_read_retries_while_the_state_is_replaced(monkeypatch):
    state.init("s1", "T", "A")
    calls = blocked_reads(monkeypatch, 3)
    assert state.load("s1")["title"] == "T" and len(calls) == 4


def test_viewer_keeps_its_last_state_when_reads_stay_blocked(monkeypatch):
    from claude_task_eta.monitor import Monitor

    state.init("s1", "T", "A")
    for session in ("s1", None):
        with monkeypatch.context() as patch:
            m = Monitor(session=session)
            assert m.poll()["pipeline"]["title"] == "T"
            blocked_reads(patch, 10**6)
            assert m.poll()["pipeline"]["title"] == "T"


def test_unreadable_state_is_reported_at_startup(monkeypatch, capsys):
    state.init("s1", "T", "A")
    blocked_reads(monkeypatch, 10**6)
    assert run("--json") == 1 and capsys.readouterr().err.startswith("claude-task-eta: ")
