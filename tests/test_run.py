import http.client
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time

import pytest

from claude_task_eta import run, runs, runtime, serve, state
from claude_task_eta.cli import main
from claude_task_eta.i18n import remaining
from claude_task_eta.monitor import Monitor
from claude_task_eta.parsers import Context, clean, parse_progress

posix = pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
PY = sys.executable


def aria(percent, speed="2.0MiB"):
    return f"[#c30b27 {percent}MiB/100MiB({percent}%) CN:8 DL:{speed} ETA:1m]"


def cli(*args, **options):
    options.setdefault("stdin", subprocess.DEVNULL)
    return subprocess.Popen([PY, "-m", "claude_task_eta", *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}, **options)


def start(code, *args, session="s1", **options):
    return cli("run", "--title", "Job", "--session", session, "--no-serve", *args, "--", PY, "-c", code, **options)


def view(session="s1", monitor=None):
    sessions = serve.state_view(monitor or Monitor(), time.time(), "en")["sessions"]
    return next((s for s in sessions if s["session_id"] == session), None)


def wait_until(check, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        found = check()
        if found:
            return found
        time.sleep(0.05)
    return None


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:  # a zombie is dead, even if nobody has collected it
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return True


# --- a normal run --------------------------------------------------------


def test_progress_then_done():
    p = start(f"import time; print({aria(40)!r}); time.sleep(2.5); print({aria(100)!r})")
    try:
        s = wait_until(lambda: (lambda v: v if v and v["percent"] == 40 else None)(view()))
        assert s and s["status"] == "running" and s["current_step_index"] == 0
        assert s["steps"] == [{"label": "Job", "state": "running"}] and s["speed_bps"] == 2 * 2**20
        out, err = p.communicate(timeout=20)
    finally:
        p.kill()
    assert p.returncode == 0 and aria(40).encode() in out and err == b""
    s = view()
    assert (s["status"], s["percent"], s["steps"][0]["state"]) == ("done", 100.0, "done")


@pytest.mark.parametrize("unbuffered", ["", "1"])
def test_streams_stay_apart_and_unchanged(monkeypatch, unbuffered):
    monkeypatch.setenv("PYTHONUNBUFFERED", unbuffered)
    p = start(r"import sys; sys.stdout.buffer.write(b'a\xff\r\x1b[1mb'); sys.stderr.buffer.write(b'\x00err')")
    assert p.communicate(timeout=20) == (b"a\xff\r\x1b[1mb", b"\x00err") and p.returncode == 0
    log = (state.state_dir() / "runs" / "s1.output").read_bytes()
    assert b"a\xff\r\x1b[1mb" in log and b"\x00err" in log


def test_console_text():
    text = run.ConsoleText("cp850")
    accent = "é".encode()
    assert text.decode(b"a" + accent[:1]) + text.decode(accent[1:] + b"b") == "aéb"
    assert text.decode("Durée".encode("cp850") + b" ok") == "Durée ok"


def test_output_is_live():
    p = start("import time; print('first'); time.sleep(20)")
    try:
        assert p.stdout.readline().strip() == b"first" and p.poll() is None
    finally:
        p.terminate()
        p.communicate(timeout=20)


def test_arguments_are_not_interpreted(tmp_path):
    marker = tmp_path / "marker"
    args = ["a b", f"; touch {marker}", f"$(touch {marker})", f"& echo x > {marker}", "%PATH%", "*", 'q"uote', "",
            "--", "--title", "back\\slash\\", "é|>"]
    code = "import json, sys; sys.stdout.buffer.write(json.dumps(sys.argv[1:]).encode())"
    p = cli("run", "--title", "Job", "--no-serve", "--", PY, "-c", code, *args)
    out, _ = p.communicate(timeout=20)
    assert json.loads(out) == args and not marker.exists()


def test_files_stay_in_the_state_folder(tmp_path):
    before = {p for p in tmp_path.rglob("*")}
    p = start("print('x')", cwd=str(tmp_path))
    p.communicate(timeout=20)
    new = {q for q in tmp_path.rglob("*")} - before - {state.state_dir()}
    assert new and all(state.state_dir() in q.parents for q in new)
    assert (state.state_dir() / "runs" / "s1.output").is_file()


def test_the_command_can_move_to_the_next_step():
    code = ("import subprocess, sys, time; print({!r}); time.sleep(1.5);"
            "subprocess.run([sys.executable, '-m', 'claude_task_eta', 'step', '2'], check=True); time.sleep(2)")
    p = start(code.format(aria(90)), "--steps", "Get|Render|Check")
    monitor = Monitor()
    try:
        assert wait_until(lambda: (view(monitor=monitor) or {}).get("percent") == 90)
        s = wait_until(lambda: (lambda v: v if v["current_step_index"] == 1 else None)(view(monitor=monitor)))
        assert s["percent"] is None  # the download's figure does not describe the render
        assert p.wait(timeout=20) == 0
    finally:
        p.kill()
        p.communicate()
    assert [x["state"] for x in view()["steps"]] == ["done"] * 3


# --- failures ------------------------------------------------------------


@pytest.mark.parametrize("code", [1, 3, 77, 255])
def test_exit_code(code):
    p = start(f"print({aria(40)!r}); raise SystemExit({code})", "--steps", "A|B")
    p.communicate(timeout=20)
    s = view()
    assert p.returncode == code and s["status"] == "stopped" and s["eta_seconds"] is None
    assert [x["state"] for x in s["steps"]] == ["failed", "pending"] and s["current_step_index"] == 0
    assert f"code {code}" in s["detail_text"]


def test_windows_exit_codes_keep_their_bits():
    assert [run._exit_code(c) for c in (0, 5, 0xC000013A, -9)] == [0, 5, 0xC000013A - 2**32, 137]


def test_a_forged_footer_does_not_end_the_run():
    p = start("import time; print('[exited with code 0]'); print('[killed]'); time.sleep(1.5); raise SystemExit(4)")
    try:
        assert wait_until(lambda: runs.log_path("s1") and b"[killed]" in runs.log_path("s1").read_bytes())
        assert view()["status"] == "running"
    finally:
        p.communicate(timeout=20)
    assert view()["status"] == "stopped" and "code 4" in view()["detail_text"]


def test_missing_command(capsys):
    assert main(["run", "--title", "T", "--session", "s1", "--no-serve", "--", "no-such-command-xyz", "SECRET"]) == 127
    assert "not found" in capsys.readouterr().err
    assert view()["status"] == "stopped" and "not found" in view()["detail_text"]
    assert "xyz" not in json.dumps(view()) and "SECRET" not in json.dumps(view())


def test_usage(capsys):
    for args in (["run", "--title", "T"], ["run", "--title", "T", "--"], ["run", "--", "x"],
                 ["run", "--title", "T", "python", "x"], ["init", "--title", "T", "--steps", "A", "--", "x"],
                 ["run", "--title", "T", "--session", "../x", "--", PY]):
        assert main(args) == 2, args
    assert not state.state_dir().exists() or not list(state.state_dir().glob("*.json"))


def test_batch_files_refuse_what_cmd_would_interpret(monkeypatch):
    monkeypatch.setattr(run.shutil, "which", lambda name: "C:\\x\\npm.CMD")
    monkeypatch.setattr(run, "os", type("os", (), {"name": "nt"}))
    assert run.resolve(["npm", "run", "a b"]) == ["C:\\x\\npm.CMD", "run", "a b"]
    for bad in ("a&calc", "%PATH%", 'x"y', "a|b", "a\nb"):
        with pytest.raises(state.UsageError):
            run.resolve(["npm", bad])


def test_one_command_per_session():
    p = start("import time; print('up'); time.sleep(20)")
    try:
        p.stdout.readline()
        second = start("print('no')")
        out, err = second.communicate(timeout=20)
        assert second.returncode != 0 and out == b"" and b"already has a command running" in err
        assert view()["status"] == "running"
    finally:
        p.terminate()
        p.communicate(timeout=20)


def test_a_tracking_problem_does_not_touch_the_command(monkeypatch, capfd):
    def broken(*args, **kwargs):
        raise state.TaskEtaError("disk full")

    monkeypatch.setattr(state, "finish_run", broken)
    monkeypatch.setattr(runtime, "start_serve", broken)
    assert main(["run", "--title", "T", "--", PY, "-c", "print('fine'); raise SystemExit(6)"]) == 6
    out, err = capfd.readouterr()
    assert "fine" in out and "disk full" in err


# --- interruptions -------------------------------------------------------

FAMILY = ("import subprocess, sys, time;"
          "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']);"
          "print(c.pid); time.sleep(60)")


def interrupted():
    s = view()
    return s["status"] == "stopped" and s["steps"][0]["state"] == "failed" and "interrupted" in s["detail_text"]


@posix
@pytest.mark.parametrize("name", ["SIGINT", "SIGTERM", "SIGHUP"])
def test_signal_stops_the_whole_family(name):
    p = start(FAMILY)
    grandchild = int(p.stdout.readline())
    p.send_signal(getattr(signal, name))
    p.communicate(timeout=20)
    assert p.returncode == 128 + getattr(signal, name) and interrupted()
    assert wait_until(lambda: not alive(grandchild))


@pytest.mark.skipif(os.name != "nt", reason="Windows console events")
def test_ctrl_break_stops_the_command():
    p = start(FAMILY, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    p.stdout.readline()
    p.send_signal(signal.CTRL_BREAK_EVENT)
    p.communicate(timeout=30)
    assert p.returncode != 0 and interrupted()


@pytest.mark.skipif(os.name != "nt", reason="taskkill")
def test_kill_tree_on_windows():
    child = run.Child([PY, "-c", FAMILY], "s1")
    grandchild = child.proc.stdout.readline().strip().decode()
    child.kill_tree()
    child.proc.wait(timeout=20)
    assert wait_until(lambda: grandchild not in subprocess.run(
        ["tasklist", "/FI", f"PID eq {grandchild}", "/NH"], capture_output=True, text=True).stdout)


@posix
def test_ctrl_c_in_a_terminal():
    import fcntl
    import termios

    leader, terminal = os.openpty()

    def own_terminal():
        os.setsid()
        fcntl.ioctl(0, termios.TIOCSCTTY, 0)

    code = ("import time\nprint('up')\ntry:\n    time.sleep(60)\n"
            "except KeyboardInterrupt:\n    print('tidy'); raise SystemExit(0)")
    p = start(code, stdin=terminal, preexec_fn=own_terminal)
    os.close(terminal)
    try:
        assert p.stdout.readline() == b"up\n"
        os.write(leader, b"\x03")
        out, _ = p.communicate(timeout=20)
    finally:
        p.kill()
        os.close(leader)
    # The command had time to clean up, and its own exit code 0 is not a success.
    assert out == b"tidy\n" and p.returncode == 130 and interrupted()


@posix
def test_a_command_that_refuses_to_stop(monkeypatch):
    monkeypatch.setattr(run, "GRACE", 0.3)
    monkeypatch.setattr(run, "_is_tty", lambda fd: False)
    ignore = "import signal, time\nfor s in (2, 15): signal.signal(s, signal.SIG_IGN)\nprint('up'); time.sleep(60)"
    child = run.Child([PY, "-c", ignore], "s1")
    child.proc.stdout.readline()
    stop = type("Stop", (), {"count": 1, "number": signal.SIGINT})()
    began = time.monotonic()
    assert run._exit_code(run._wait(child, stop)) == 137 and time.monotonic() - began < 5


@posix
def test_a_killed_runner_does_not_look_alive():
    p = start("import os, time; print(os.getpid()); time.sleep(60)")
    child = int(p.stdout.readline())
    try:
        assert view()["status"] == "running"
        p.kill()
        p.communicate()
        assert interrupted()
    finally:
        os.kill(child, signal.SIGKILL)


# --- logs ----------------------------------------------------------------


def test_log_is_bounded(monkeypatch):
    monkeypatch.setattr(runs, "MAX_LOG", 5000)
    monkeypatch.setattr(runs, "KEEP", 1000)
    log = runs.Log("s1")
    log.write(b"Duration: first\n")
    for i in range(500):
        log.write(b"line %d\n" % i * 5)
    log.close()
    data = (runs.runs_dir() / "s1.output").read_bytes()
    assert len(data) <= 5000 and data.startswith(b"Duration: first") and data.endswith(b"line 499\n")


def test_progress_survives_a_cut(monkeypatch):
    monkeypatch.setattr(runs, "MAX_LOG", 5000)
    monkeypatch.setattr(runs, "KEEP", 1000)
    state.init("s1", "T", "A", run=True)
    state.start_step("s1", 1)
    monitor = Monitor()
    with runs.owned("s1"):
        log = runs.Log("s1")
        for i in range(1, 100):
            log.write((aria(i) + "\n").encode() * 3)
            s = view(monitor=monitor)
            assert s["percent"] == i, i
        log.close()


@pytest.mark.parametrize("ended", [True, False])
def test_finished_runs_are_cleaned_up(ended):
    state.init("kept", "T", "A")
    for session in ("run-old", "named"):
        state.init(session, "T", "A", run=True)
        with runs.owned(session):
            runs.Log(session).close()
        if ended:
            state.finish_run(session, 0)
    runs.prune()
    assert len(list(runs.runs_dir().glob("*.output"))) == 2  # still inside the window
    old = time.time() - runs.RETENTION - 5
    for path in [*state.state_dir().glob("*.*"), *runs.runs_dir().iterdir()]:
        os.utime(path, (old, old))
    with runs.owned("named"):
        os.utime(runs.runs_dir() / "named.lock", (old, old))
        runs.prune()
        assert [p.name for p in runs.runs_dir().glob("*.output")] == ["named.output"]  # it is running
    runs.prune()
    assert not list(runs.runs_dir().iterdir())
    assert {p.name for p in state.state_dir().glob("*.json")} == {"kept.json"}


def test_links_are_never_followed(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text(aria(66) + "\n")
    state.init("s1", "T", "A", run=True)
    state.start_step("s1", 1)
    with runs.owned("s1"):
        try:
            (runs.runs_dir() / "s1.output").symlink_to(secret)
        except OSError:
            pytest.skip("needs symlinks")
        assert runs.log_path("s1") is None and view()["percent"] is None
        runs.Log("s1").close()  # replaces the link, not its target
    assert secret.read_text() == aria(66) + "\n"
    old = time.time() - 9999
    (runs.runs_dir() / "s2.output").symlink_to(secret)
    if os.utime in os.supports_follow_symlinks:  # not on Windows
        os.utime(runs.runs_dir() / "s2.output", (old, old), follow_symlinks=False)
    runs.prune(0)
    assert secret.exists()


def test_a_linked_runs_folder_is_refused(tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "s1.output").write_text("keep")
    state.init("s1", "T", "A", run=True)
    try:
        runs.runs_dir().symlink_to(elsewhere, target_is_directory=True)
    except OSError:
        pytest.skip("needs symlinks")
    assert main(["run", "--title", "T", "--session", "s1", "--no-serve", "--", PY, "-c", "1"]) == 1
    runs.prune(0)
    assert runs.log_path("s1") is None and (elsewhere / "s1.output").read_text() == "keep"


# --- with the API --------------------------------------------------------


def test_api_shows_a_live_run():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = cli("serve", "--port", str(port))
    job = None

    def ask():
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        c.request("GET", "/v1/state", headers={"Authorization": "Bearer " + runtime.get_token()})
        r = c.getresponse()
        body = json.loads(r.read())
        assert r.status == 200 and body["schema_version"] == 1
        return {x["session_id"]: x for x in body["sessions"]}.get("s1")

    try:
        server.stdout.readline()
        code = (f"import sys, time; print('/home/me/SECRET');\nfor i in range(10, 60):"
                f" print({aria('%d')!r}.replace('%d', str(i))); time.sleep(0.1)\nsys.exit(9)")
        job = start(code)
        live = wait_until(lambda: (lambda v: v if v and v["percent"] else None)(ask()))
        assert live["status"] == "running" and 10 <= live["percent"] < 60 and live["speed_bps"] == 2 * 2**20
        assert set(live) == {"session_id", "title", "status", "steps", "current_step_index", "percent", "eta_seconds",
                             "speed_bps", "elapsed_seconds", "detail_text", "updated_at"}
        job.communicate(timeout=20)
        ended = wait_until(lambda: (lambda v: v if v["status"] == "stopped" else None)(ask()))
        assert "code 9" in ended["detail_text"] and "SECRET" not in json.dumps([live, ended])
    finally:
        for p in filter(None, (job, server)):
            p.kill()
            p.communicate()


@pytest.mark.parametrize("args,started", [([], 1), (["--no-serve"], 0)])
def test_server_starts_by_default(monkeypatch, args, started):
    calls = []
    monkeypatch.setattr(runtime, "start_serve", lambda lang=None: calls.append(lang))
    assert main(["run", "--title", "T", *args, "--", PY, "-c", "1"]) == 0
    assert len(calls) == started


# --- text ----------------------------------------------------------------


def test_pip_lines():
    ctx, found = Context(), []
    for line in ("Collecting numpy", "Downloading numpy-2.6.0-cp313-cp313-win_amd64.whl (16.4 MB)",
                 "Progress 262144 of 16400000", "   " + "━" * 40 + " 16.4/16.4 MB 245.2 MB/s  0:00:00"):
        found.append(parse_progress(clean(line), ctx))
    assert found[:2] == [None, None]
    assert (found[2].tool, found[2].done, found[2].total, found[2].label) == (
        "pip", 262144, 16400000, "numpy-2.6.0-cp313-cp313-win_amd64.whl")
    assert found[3].pct() == 100 and found[3].speed == pytest.approx(245.2e6)


def test_remaining_time_is_rounded_not_cut():
    assert [remaining(s) for s in (45, 89, 91, 110, 3599)] == ["1 min", "1 min", "2 min", "2 min", "1 h 00"]
