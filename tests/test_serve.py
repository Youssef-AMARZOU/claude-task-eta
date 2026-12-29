import http.client
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time

import pytest

from claude_task_eta import runtime, serve, state
from claude_task_eta.cli import main
from claude_task_eta.monitor import Monitor

TOKEN = "t" * 43
KEYS = {"session_id", "title", "status", "steps", "current_step_index", "percent", "eta_seconds", "speed_bps",
        "elapsed_seconds", "detail_text", "updated_at"}


def aria(gib, speed):
    return f"[#c30b27 {gib}GiB/2.8GiB(76%) CN:8 DL:{speed} ETA:30h56m24s]\n"


def begin(session, log=None, title="Reel", steps="Download|Render"):
    state.init(session, title, steps)
    state.start_step(session, 1)
    if log:
        state.attach(session, log)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# --- what the API says ---------------------------------------------------


class Clock:
    """Polls as the feed does, once per simulated second."""

    def __init__(self, add):
        self.monitor, self.add, self.now = Monitor(), add, time.time()

    def run(self, seconds, *writes):
        for _ in range(seconds):
            self.now += 1
            for log, line in writes:
                self.add(log, line)
            view = serve.state_view(self.monitor, self.now, "en")
        return {s["session_id"]: s for s in view["sessions"]}


@pytest.fixture
def clock(add):
    return Clock(add)


def test_schema(make_log, clock):
    log = make_log()
    begin("s1", log)
    s = clock.run(3, (log, aria(2.2, "2.0MiB")))["s1"]
    assert set(s) == KEYS
    assert (s["title"], s["status"], s["percent"], s["current_step_index"]) == ("Reel", "running", 76.0, 0)
    assert s["steps"] == [{"label": "Download", "state": "running"}, {"label": "Render", "state": "pending"}]
    assert s["speed_bps"] == 2 * 2**20 and s["eta_seconds"] == pytest.approx(0.6 * 1024 / 2, abs=2)
    assert "left" in s["detail_text"] and s["elapsed_seconds"] in (3, 4)
    view = serve.state_view(clock.monitor, clock.now, "en")
    assert view["schema_version"] == 1 and view["generated_at"] == round(clock.now, 3)


def test_unknown_values_are_null(clock):
    begin("s1")
    s = clock.run(1)["s1"]
    assert s["status"] == "running" and s["percent"] is s["eta_seconds"] is s["speed_bps"] is None
    state.init("s2", "T", "A")
    assert clock.run(1)["s2"]["current_step_index"] is None


def test_each_session_keeps_its_own_history(make_log, clock):
    a, b = make_log("a", "s1"), make_log("b", "s2")
    begin("s1", a, "One")
    begin("s2", b, "Two")
    clock.run(40, (a, aria(2.2, "1.0MiB")), (b, aria(1.4, "8.0MiB")))
    s = clock.run(15, (a, aria(2.2, "3.0MiB")), (b, aria(1.4, "8.0MiB")))
    # s1, last 30 seconds: 16 samples at 1 MiB/s and 15 at 3 MiB/s.
    assert s["s1"]["speed_bps"] / 2**20 == pytest.approx((16 + 45) / 31, rel=0.01)
    assert s["s2"]["speed_bps"] / 2**20 == pytest.approx(8)
    assert (s["s1"]["title"], s["s2"]["title"]) == ("One", "Two")


def test_slow_then_stalled(make_log, clock):
    log = make_log()
    begin("s1", log)
    clock.run(60, (log, aria(2.2, "1.4MiB")))
    s = clock.run(10, (log, aria(2.2, "11KiB")))["s1"]
    assert (s["status"], s["eta_seconds"]) == ("slow", None) and s["detail_text"].startswith("Slower than usual")
    s = clock.run(25, (log, aria(2.2, "0B")))["s1"]
    assert (s["status"], s["eta_seconds"], s["speed_bps"]) == ("stalled", None, None)


def test_stopped_failed_and_done(make_log, clock):
    logs = {s: make_log("a", s, aria(2.2, "1MiB") + end) for s, end in
            (("killed", "[killed]\n"), ("exit", "[exited with code 3]\n"), ("done", "[exited with code 0]\n"))}
    for session, log in logs.items():
        begin(session, log)
    begin("failed")
    state.finish("failed", "failed", "no input")
    s = clock.run(1)
    assert s["done"]["status"] == "running"  # the command ended, the pipeline did not
    assert s["killed"]["status"] == s["exit"]["status"] == s["failed"]["status"] == "stopped"
    assert "code 3" in s["exit"]["detail_text"] and "no input" in s["failed"]["detail_text"]
    assert not any("sessions" in x["detail_text"] for x in s.values())
    assert s["failed"]["steps"][0]["state"] == "failed" and s["killed"]["percent"] == 76.0
    state.finish("done", "done", "ready")
    s = clock.run(1)["done"]
    assert (s["status"], s["percent"], s["eta_seconds"], s["current_step_index"]) == ("done", 100.0, None, None)


def test_old_sessions_leave_the_list(clock):
    begin("s1")
    begin("s2")
    state.finish("s2", "done")
    assert set(clock.run(1)) == {"s1", "s2"}
    clock.now += serve.RECENT
    assert set(clock.run(1)) == {"s1"}
    clock.now += serve.ABANDONED
    assert not clock.run(1)


def test_broken_state_does_not_hide_the_others(clock):
    begin("s1")
    (state.state_dir() / "s2.json").write_text("broken")
    assert set(clock.run(1)) == {"s1"}


def test_no_paths_commands_or_log_lines(make_log, clock, tmp_path):
    log = make_log(text="SECRET-LINE aria2c --header=KEY https://x/y\nFILE: /home/me/private/big.zip\n" + aria(1, "1MiB"))
    begin("s1", log, r"Save C:\Users\me\film.mp4", "Get /home/me/a.mkv|Write out/b.mp4")
    before = json.dumps(clock.run(1))
    state.finish("s1", "failed", r"cannot open \\nas\share\x or ~/y or https://h/z?key=1")
    text = before + json.dumps(clock.run(1))
    for leak in ("SECRET", "KEY", "aria2c", "private", "Users", "film", "/home", "a.mkv", "b.mp4", "nas", "~/", "key=1",
                 str(tmp_path), ".output", "logs"):
        assert leak not in text, leak
    assert "Save" in text and "Failed" in text


def test_ordinary_text_is_kept():
    for text in ("Render 1/2, 24 MiB/s and/or done", "50 % effectués. Fin vers 18:30", "v1.2: audio/video"):
        assert serve.hide_paths(text) == text


# --- who may read it -----------------------------------------------------


@pytest.fixture
def api():
    begin("s1")
    server = serve.make_server(0, TOKEN)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    assert server.server_address[0] == "127.0.0.1"

    def request(method="GET", path="/v1/state", host="127.0.0.1:{port}", auth="Bearer " + TOKEN, extra=()):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        for name, value in [("Host", host), ("Authorization", auth), *extra]:
            if value is not None:
                c.putheader(name, value.format(port=port))
        c.endheaders()
        r = c.getresponse()
        r.body = r.read()
        assert not [h for h, _ in r.getheaders() if h.lower().startswith("access-control-")]
        if r.status != 200:
            assert b"s1" not in r.body and b"Reel" not in r.body
        return r

    yield request
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("host", ["127.0.0.1:{port}", "localhost:{port}"])
def test_authorized_read(api, host):
    r = api(host=host)
    assert r.status == 200 and json.loads(r.body)["sessions"][0]["session_id"] == "s1"
    assert r.getheader("Cache-Control") == "no-store" and r.getheader("Content-Type") == "application/json"


@pytest.mark.parametrize("host", [None, "", "evil.example", "evil.example:{port}", "127.0.0.1", "127.0.0.1:1",
                                  "localhost", "[::1]:{port}", "127.0.0.1:{port}.evil.example"])
def test_forged_host(api, host):
    assert api(host=host).status == 403


def test_two_hosts(api):
    assert api(extra=[("Host", "evil.example")]).status == 403


@pytest.mark.parametrize("origin", ["https://claude.ai", "null", "", "http://127.0.0.1:{port}", "chrome-extension://abc"])
@pytest.mark.parametrize("method", ["GET", "OPTIONS", "POST"])
def test_any_origin(api, origin, method):
    assert api(method, extra=[("Origin", origin)]).status == 403


@pytest.mark.parametrize("auth", [None, "", "Bearer", "Bearer ", "Bearer wrong", "Bearer " + TOKEN[:-1], TOKEN,
                                  "Basic " + TOKEN, "Bearer " + TOKEN + "x", "Bearer \xe9"])
def test_bad_token(api, auth):
    r = api(auth=auth)
    assert (r.status, r.getheader("WWW-Authenticate")) == (401, "Bearer")


def test_two_tokens_or_one_in_the_url(api):
    assert api(extra=[("Authorization", "Bearer x")]).status == 401
    assert api(path="/v1/state?token=" + TOKEN, auth=None).status == 401


def test_only_one_read_only_route(api):
    assert [api(path=p).status for p in ("/", "/v1", "/v1/state/", "/v1/../v1/state", "/events")] == [404] * 5
    assert [api(m).status for m in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD")] == [405] * 6


@pytest.mark.parametrize("host", ["0.0.0.0", "", "::", "::1", "192.168.1.2", "127.0.0.2", "example.com"])
def test_other_addresses_are_refused(host, capsys):
    assert main(["serve", "--host", host]) == 2
    assert "127.0.0.1" in capsys.readouterr().err
    assert not runtime.token_path().exists()


# --- token ---------------------------------------------------------------


def test_token_is_private_and_stable(capsys):
    assert main(["token", "--show"]) == 0
    shown = capsys.readouterr().out.strip()
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", shown) and runtime.get_token() == shown
    path = runtime.token_path()
    assert path == state.state_dir() / "serve-token" and path.read_text() == shown
    assert not list(path.parent.glob(".tmp-*"))
    if os.name != "nt":
        assert path.stat().st_mode & 0o777 == 0o600
        path.chmod(0o644)
        runtime.get_token()
        assert path.stat().st_mode & 0o777 == 0o600


def test_default_token_place(monkeypatch, tmp_path):
    monkeypatch.delenv("CLAUDE_TASK_ETA_DIR")
    monkeypatch.setenv("LOCALAPPDATA" if os.name == "nt" else "XDG_STATE_HOME", str(tmp_path / "local"))
    assert runtime.token_path() == tmp_path / "local" / "claude-task-eta" / "serve-token"


def test_first_runs_agree_on_one_token():
    found = []
    threads = [threading.Thread(target=lambda: found.append(runtime.get_token())) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(found) == 8 and len(set(found)) == 1


def test_damaged_token(capsys):
    runtime.get_token()
    runtime.token_path().write_text("short")
    assert main(["token", "--show"]) == 1
    assert "short" not in capsys.readouterr().err


def test_extension_file(tmp_path, capsys):
    folder = tmp_path / "extension"
    folder.mkdir()
    write = ["token", "--write-extension-file", "--dest"]
    assert main(write + [str(folder)]) == 0
    token = runtime.get_token()
    assert json.loads((folder / "token.json").read_text()) == {"port": 8766, "token": token}
    assert main(write + [str(folder / "token.json"), "--port", "9000"]) == 0
    assert json.loads((folder / "token.json").read_text())["port"] == 9000
    assert token not in capsys.readouterr().out
    if os.name != "nt":
        assert (folder / "token.json").stat().st_mode & 0o777 == 0o600


def test_extension_file_never_replaces_something_else(tmp_path, capsys):
    other = tmp_path / "manifest.json"
    for content in ('{"name": "x"}', "not json", "[1]", "3"):
        other.write_text(content)
        assert main(["token", "--write-extension-file", "--dest", str(other)]) == 2
        assert other.read_text() == content
    for dest in (tmp_path / "missing" / "token.json", tmp_path / "token.txt"):
        assert main(["token", "--write-extension-file", "--dest", str(dest)]) == 2
        assert not dest.exists()
    for args in (["token"], ["token", "--write-extension-file"], ["token", "--show", "--dest", "x"],
                 ["token", "--show", "--write-extension-file"]):
        assert main(args) == 2


def test_extension_file_refuses_a_link(tmp_path):
    target, link = tmp_path / "t.json", tmp_path / "token.json"
    target.write_text('{"port": 1, "token": "x"}')
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("needs symlinks")
    assert main(["token", "--write-extension-file", "--dest", str(link)]) == 2
    assert "x" in target.read_text()


# --- life of the process -------------------------------------------------


def spawn(*args):
    return subprocess.Popen([sys.executable, "-m", "claude_task_eta", *args], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True,
                            env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)})


def ask(port):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.request("GET", "/v1/state", headers={"Authorization": "Bearer " + runtime.get_token()})
    r = c.getresponse()
    return r.status, json.loads(r.read())


def wait_until(check, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.1)
    return False


def test_single_instance_then_idle_exit():
    port = free_port()
    first = spawn("serve", "--port", str(port), "--idle-exit", "4")
    try:
        assert f"127.0.0.1:{port}/v1/state" in first.stdout.readline()
        info = runtime.running()
        assert info["port"] == port
        assert ask(port)[0] == 200
        second = spawn("serve", "--port", str(free_port()))
        _, err = second.communicate(timeout=20)
        assert second.returncode == 1 and "already running" in err and str(port) in err
        while first.poll() is None:  # requests alone do not keep it alive
            try:
                ask(port)
            except OSError:
                break
            time.sleep(0.2)
        assert first.wait(timeout=20) == 0
    finally:
        first.kill()
        first.communicate()
    assert runtime.running() is None and not (runtime.data_dir() / "serve.pid").exists()


def test_an_active_task_prevents_idle_exit():
    begin("s1")
    p = spawn("serve", "--port", str(free_port()), "--idle-exit", "1")
    try:
        p.stdout.readline()
        time.sleep(3.5)
        assert p.poll() is None
        state.finish("s1", "done")
        assert p.wait(timeout=20) == 0
    finally:
        p.kill()
        p.communicate()


def test_a_crash_leaves_no_stale_lock():
    p = spawn("serve", "--port", str(free_port()))
    p.stdout.readline()
    assert runtime.running()
    p.kill()
    p.communicate()
    assert wait_until(lambda: runtime.running() is None)
    port = free_port()
    p = spawn("serve", "--port", str(port), "--idle-exit", "1")
    try:
        assert str(port) in p.stdout.readline()
    finally:
        p.kill()
        p.communicate()


def test_ensure_starts_one_detached_server(monkeypatch):
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(sys.path))
    port = free_port()
    first = runtime.ensure_serve(port, idle_exit=3)
    assert first["port"] == port and first["pid"] != os.getpid()
    assert ask(port)[0] == 200
    assert runtime.ensure_serve(port) == first
    assert wait_until(lambda: runtime.running() is None)


def test_ensure_reports_a_busy_port(monkeypatch):
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(sys.path))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        with pytest.raises(state.TaskEtaError, match="did not start"):
            runtime.ensure_serve(s.getsockname()[1])


def test_ensure_flag(monkeypatch, capsys):
    calls = []

    def fake(lang=None):
        calls.append(1)
        if len(calls) > 2:
            raise state.TaskEtaError("no")
        return {"pid": 7, "port": 8766}

    monkeypatch.setattr(runtime, "ensure_serve", fake)
    assert main(["init", "--session", "s1", "--title", "T", "--steps", "A"]) == 0 and not calls
    assert main(["--ensure-serve"]) == 0 and "8766" in capsys.readouterr().out
    assert main(["init", "--session", "s1", "--title", "T", "--steps", "A", "--ensure-serve"]) == 0
    # The task comes first: a server that cannot start is only a warning.
    assert main(["step", "1", "--session", "s1", "--ensure-serve"]) == 0
    assert "no" in capsys.readouterr().err and state.load("s1")["steps"][0]["status"] == "running"
    assert main(["--ensure-serve"]) == 1


def test_windows_launch_has_no_console(monkeypatch):
    seen = []
    for name, value in (("CREATE_NO_WINDOW", 0x08000000), ("CREATE_NEW_PROCESS_GROUP", 0x200),
                        ("CREATE_BREAKAWAY_FROM_JOB", 0x01000000)):
        monkeypatch.setattr(subprocess, name, value, raising=False)

    def fake(argv, **options):
        seen.append(options)
        if options["creationflags"] & 0x01000000:
            raise PermissionError  # the shell's job forbids it
        return "child"

    monkeypatch.setattr(runtime, "_ensure_dir", lambda: "folder")
    monkeypatch.setattr(subprocess, "Popen", fake)
    monkeypatch.setattr(runtime, "os", type("os", (), {"name": "nt", "environ": os.environ, "path": os.path}))
    assert runtime._launch(8766, 600) == "child"
    assert len(seen) == 2 and all(o["creationflags"] & 0x08000000 for o in seen)
    assert all(o[k] == subprocess.DEVNULL for o in seen for k in ("stdin", "stdout", "stderr"))


def test_bad_numbers():
    assert main(["serve", "--port", "0"]) == main(["serve", "--idle-exit", "-1"]) == 2
    assert main(["token", "--show", "--port", "70000"]) == 2
