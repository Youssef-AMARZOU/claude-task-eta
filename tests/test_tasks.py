import json
import os
import subprocess
import sys
import threading
import time

import pytest

from claude_task_eta import autobar, bar, hook, state, tasks
from claude_task_eta.cli import main

ARIA = "[#c30b27 40MiB/100MiB(40%) CN:8 DL:2.0MiB ETA:30s]\n"


def items(now=None):
    return {s["session_id"]: s for s in tasks.Everything("en")(now or time.time())}


def fire(monkeypatch, log, session="s1", args=(), when="PostToolUse", **tool_input):
    event = {"hook_event_name": when, "session_id": session, "cwd": os.path.join(os.sep, "work", "site-web"),
             "tool_input": tool_input, "tool_response": {"backgroundOutputPath": str(log)}}
    data = json.dumps(event).encode()
    monkeypatch.setattr(sys, "stdin", type("In", (), {"buffer": type("B", (), {"read": staticmethod(lambda: data)})}))
    monkeypatch.setattr(sys, "argv", ["hook", *args])
    assert hook.main() == 0


def test_unannounced_tasks_of_several_projects(make_log):
    a, b = make_log("aaa", "s1", ARIA), make_log("bbb", "s2", "compiling\n")
    make_log("ccc", "s3", ARIA + "[exited with code 2]\n")
    make_log("ddd", "s4", "[exited with code 0]\n")
    found = items()
    assert set(found) == {"task:aaa", "task:bbb", "task:ccc", "task:ddd"}
    s = found["task:aaa"]
    assert (s["status"], s["percent"], s["title"], s["speed_bps"]) == ("running", 40.0, "aria2c", 2 * 2**20)
    assert found["task:bbb"]["percent"] is None and found["task:bbb"]["title"] == "Command"
    assert found["task:ccc"]["status"] == "stopped" and "2" in found["task:ccc"]["detail_text"]
    assert found["task:ddd"]["status"] == "done"
    assert not items(time.time() + 3 * 3600)


def test_announced_tasks_are_not_listed_twice(make_log):
    log, other = make_log("aaa", "s1", ARIA), make_log("bbb", "s1", "x\n")
    state.init("s1", "Film", "Get|Check")
    state.start_step("s1", 1)
    state.attach("s1", log)
    found = items()
    assert set(found) == {"s1", "task:bbb"} and found["s1"]["title"] == "Film"


def test_a_run_started_by_claude_is_listed_once(make_log):
    make_log("aaa", "s1", ARIA)
    code = f"import time; print({ARIA!r}, flush=True); time.sleep(1.2)"
    child = subprocess.Popen([sys.executable, "-m", "claude_task_eta", "run", "--title", "T", "--session", "r1",
                              "--no-serve", "--", sys.executable, "-c", code],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    source, seen = tasks.Everything("en"), []
    while child.poll() is None:
        found = {s["session_id"]: s for s in source(time.time())}
        if "r1" in found and found["r1"]["percent"]:
            seen.append(set(found))
        time.sleep(0.1)
    assert seen and all(s == {"r1"} for s in seen)


def test_hook_names_the_task(make_log, monkeypatch):
    log = make_log("aaa", "s1", ARIA)
    fire(monkeypatch, log, description="Install /home/me/x deps", command="npm install --token=SECRET")
    s = items()["task:aaa"]
    assert (s["project"], s["title"]) == ("site-web", "Install … deps")
    fire(monkeypatch, log, command="npm install --token=SECRET")
    assert items()["task:aaa"]["title"] == "npm"
    assert not [p for p in state.state_dir().rglob("*") if p.is_file() and b"SECRET" in p.read_bytes()]


def test_hook_opens_the_bar_only_when_asked(make_log, monkeypatch, tmp_path):
    log, calls = make_log("aaa", "s1", ARIA), []
    monkeypatch.setattr(bar, "start", lambda lang=None, wait=True: calls.append(wait))
    fire(monkeypatch, log)
    assert not calls
    fire(monkeypatch, log, args=["--bar"])
    assert calls == [False]
    fire(monkeypatch, tmp_path / "elsewhere.output", args=["--bar"])  # not a task log
    assert calls == [False]


@pytest.fixture
def opened(monkeypatch):
    calls = []
    monkeypatch.setattr(bar, "start", lambda lang=None, wait=True: calls.append(wait))
    monkeypatch.setattr(hook, "LASTS", 0.6)
    monkeypatch.setattr(hook, "PATIENCE", 2.0)
    return calls


def test_a_lasting_command_in_the_foreground_opens_the_bar(make_log, monkeypatch, opened):
    make_log("fff", "s1", "")  # npm says nothing
    make_log("zzz", "s2", "x\n")
    fire(monkeypatch, "", when="PreToolUse", args=["--bar"], description="Install", command="npm ci")
    s = items()["task:fff"]
    assert opened == [False] and (s["title"], s["project"], s["percent"]) == ("Install", "site-web", None)


def test_a_short_command_does_not(make_log, monkeypatch, opened):
    log = make_log("fff", "s1", "x\n")
    threading.Timer(0.3, log.unlink).start()
    fire(monkeypatch, "", when="PreToolUse", args=["--bar"], description="Short")
    make_log("old", "s1", "x\n", age=60)
    fire(monkeypatch, "", when="PreToolUse", args=["--bar"], description="Other")
    make_log("bg", "s1", "x\n")
    fire(monkeypatch, "", when="PreToolUse", args=["--bar"], run_in_background=True)
    assert not opened


def test_two_at_once_are_not_named(make_log, monkeypatch, opened):
    make_log("f1", "s1", "x\n"), make_log("f2", "s1", "x\n")
    fire(monkeypatch, "", when="PreToolUse", args=["--bar"], description="Install")
    assert opened and {s["title"] for s in items().values()} == {"Command"}


def test_project_names(monkeypatch, tmp_path):
    monkeypatch.setattr(os.path, "expanduser", lambda p: "/home/me")
    assert [tasks.project_name(p) for p in ("/home/me/dev/site-web/", "/home/me", "/home/me/Desktop")] == ["site-web", "", ""]
    log = lambda slug: tmp_path / slug / "s" / "tasks" / "x.output"
    assert tasks.project_from_log(log("-home-me-dev-site-web")) == "site-web"
    assert tasks.project_from_log(log("-home-me")) == ""


def test_run_knows_its_project(monkeypatch, tmp_path):
    folder = tmp_path / "film"
    folder.mkdir()
    monkeypatch.chdir(folder)
    assert main(["run", "--title", "T", "--session", "r1", "--no-serve", "--", sys.executable, "-c", "raise SystemExit(3)"]) == 3
    s = items()["r1"]
    assert (s["project"], s["status"]) == ("film", "stopped")


@pytest.fixture
def settings(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "config"))
    return tmp_path / "config" / "settings.json"


def test_autobar_round_trip(settings, capsys):
    assert main(["autobar", "status"]) == 0 and "off" in capsys.readouterr().out
    assert main(["autobar", "on"]) == 0 and autobar.is_on()
    assert main(["autobar", "on"]) == 0 and "already on" in capsys.readouterr().out
    assert main(["autobar", "off"]) == 0 and json.loads(settings.read_text("utf-8")) == {}


def test_autobar_keeps_everything_else(settings):
    settings.parent.mkdir()
    mine = {"model": "x", "note": "é", "hooks": {"Stop": [1], "PostToolUse": [
        {"matcher": "Bash", "hooks": [{"type": "command", "command": "mine"}]}]}}
    settings.write_text(json.dumps(mine), "utf-8")
    autobar.turn(True)
    now = json.loads(settings.read_text("utf-8"))
    assert now["hooks"]["PostToolUse"][0] == mine["hooks"]["PostToolUse"][0] and len(now["hooks"]["PostToolUse"]) == 2
    assert now["hooks"]["PreToolUse"][0]["hooks"][0]["async"] is True
    assert "é" in settings.read_text("utf-8")
    autobar.turn(False)
    assert json.loads(settings.read_text("utf-8")) == mine


@pytest.mark.parametrize("text", ["{broken", "[]", '{"hooks": 3}', '{"hooks": {"PostToolUse": {}}}'])
def test_autobar_leaves_odd_files_alone(settings, text, capsys):
    settings.parent.mkdir()
    settings.write_text(text)
    assert main(["autobar", "on"]) == 1 and settings.read_text() == text
