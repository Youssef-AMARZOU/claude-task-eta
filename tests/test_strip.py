"""What the Claude Code mod reads: --json --watch, and --json --history."""
import io
import json
import os
import subprocess
import sys
import time

import pytest

from claude_task_eta import state
from claude_task_eta.cli import MAX_HISTORY, main
from claude_task_eta.i18n import strip
from claude_task_eta.monitor import Monitor


def aria(gib, speed):
    return f"[#c30b27 {gib}GiB/2.8GiB(76%) CN:8 DL:{speed} ETA:30h56m24s]\n"


def one_shots(log, add, seconds, start, line, saved, every=2):
    """Poll with a new Monitor each time, as separate processes would."""
    for i in range(start, start + seconds, every):
        if line:
            add(log, line)
            os.utime(log, (i, i))
        m = Monitor(session="s1")
        m.recall(json.loads(json.dumps(saved)))
        snap = m.poll(float(i))
        saved = m.history(float(i))
    return snap, saved


def test_history_gives_one_shots_the_same_average_as_a_running_viewer(make_log, add):
    log, t = make_log(), int(time.time())
    snap, saved = one_shots(log, add, 40, t, aria(2.2, "1.0MiB"), {})
    snap, saved = one_shots(log, add, 16, t + 40, aria(2.2, "3.0MiB"), saved)
    # The last 30 seconds: 8 samples at 3 MiB/s and 8 at 1 MiB/s.
    assert snap["task"]["speed"] / 2**20 == pytest.approx(2.0, rel=0.05)
    assert snap["task"]["state"] == "running"
    assert len(json.dumps(saved)) < MAX_HISTORY


def test_history_keeps_dips_and_stalls(make_log, add):
    log, t = make_log(), int(time.time())
    _, saved = one_shots(log, add, 60, t, aria(2.2, "1.4MiB"), {})
    dip, _ = one_shots(log, add, 10, t + 60, aria(2.2, "11KiB"), saved)
    assert dip["task"]["state"] == "dip" and dip["task"]["eta"] is None
    quiet, _ = one_shots(log, add, 40, t + 60, None, saved)
    assert quiet["task"]["state"] == "stalled"


def test_history_is_bounded_and_checked(make_log, monkeypatch, capsys):
    make_log(text=aria(2.2, "1.0MiB"))

    def run(data):
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data)))
        code = main(["--json", "--history", "--session", "s1"])
        return code, capsys.readouterr()

    code, out = run(b"")
    first = json.loads(out.out)
    assert code == 0 and first["busy"] and first["pct"] == 76 and first["history"]["a"]["samples"]
    assert run(json.dumps(first["history"]).encode())[0] == 0
    good = first["history"]["a"]
    for bad in (b"{", b"[]", b"[" * 60000, b'{"a": 1}', b" " * (MAX_HISTORY + 1), b"\xff",
                json.dumps({str(i): good for i in range(5)}).encode(),
                json.dumps({"a": {**good, "samples": [[1, "x"]]}}).encode(),
                json.dumps({"a": {**good, "output": float("nan")}}).encode(),
                json.dumps({"a": {**good, "progress": [1, 2, 3, 4, 5]}}).encode()):
        code, out = run(bad)
        assert (code, out.out) == (2, ""), bad[:60]
        assert "history" in out.err


def test_flags_need_json():
    assert main(["--watch"]) == main(["--history"]) == main(["--json", "--watch", "--history"]) == 2


def test_strip_view(make_log):
    m = Monitor(session="s1")
    assert not strip(m.poll(), "en")["visible"]
    log = make_log(text="no progress here\n")
    s = strip(m.poll(), "en")
    assert not s["visible"] and m.busy(time.time())
    state.init("s1", "Reel", "Get|Render")
    state.start_step("s1", 1)
    state.attach("s1", log)
    s = strip(m.poll(), "fr")
    assert s["visible"] and s["pct"] is None and s["step"] == "Étape 1 sur 2: Get"
    assert s["rows"][-1][0] == "Temps écoulé"
    state.finish("s1", "done", "ok")
    s = strip(m.poll(), "en")
    assert (s["pct"], s["tone"], s["note"]) == (100, "done", "ok")


def start(*extra):
    return subprocess.Popen([sys.executable, "-m", "claude_task_eta", "--json", "--watch", "--session", "s1", *extra],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)})


def test_watch_ends_by_itself(make_log, add):
    log = make_log(text=aria(2.2, "1.0MiB"))
    p = start()
    first = json.loads(p.stdout.readline())
    assert first["busy"] and first["pct"] == 76
    add(log, "[killed]\n")
    out, err = p.communicate(timeout=20)
    last = json.loads(out.splitlines()[-1])
    assert (p.returncode, err, last["busy"], last["tone"]) == (0, b"", False, "stopped")


def test_watch_ends_when_its_reader_goes_away(make_log):
    make_log(text=aria(2.2, "1.0MiB"))
    p = start()
    p.stdout.readline()
    p.stdout.close()
    assert p.wait(timeout=20) == 0
    assert p.stderr.read() == b""


def test_live_names_what_still_runs(make_log, add):
    m, log = Monitor(session="s1"), make_log("quiet", text="")
    make_log("other", session="s2")
    m.poll()
    assert m.live(time.time()) == ["quiet"]
    add(log, "[exited with code 0]\n")
    m.poll()
    assert m.live(time.time()) == []


def test_english_unless_asked(monkeypatch):
    from claude_task_eta.i18n import detect
    monkeypatch.delenv("CLAUDE_TASK_ETA_LANG", raising=False)
    for var in ("LANG", "LC_ALL"):
        monkeypatch.setenv(var, "fr_FR.UTF-8")
    assert detect() == "en"
    monkeypatch.setenv("CLAUDE_TASK_ETA_LANG", "fr")
    assert detect() == "fr"
