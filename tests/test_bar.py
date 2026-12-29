import json
import os
import subprocess
import sys
import time

import pytest

from claude_task_eta import bar, runtime, state
from claude_task_eta.cli import main


def session(name="a", **extra):
    return {"session_id": name, "title": "Film", "status": "running", "current_step_index": 0, "percent": 47.9,
            "steps": [{"label": "Get", "state": "running"}, {"label": "Check", "state": "pending"}],
            "eta_seconds": 110, "speed_bps": 24 * 2**20, "elapsed_seconds": 65, "detail_text": "", "updated_at": 1000,
            **extra}


def test_words_and_figures():
    assert [bar.eta(s) for s in (0, 12, 57, 58, 110, 3590, 3900)] == [
        "5 s", "15 s", "60 s", "1 min", "2 min", "1 h 00", "1 h 05"]
    assert [bar.clock(s) for s in (5, 65, 3725)] == ["0:05", "1:05", "1:02:05"]
    assert bar.figures(session(), "en") == ["47%", "2 min left"]
    assert bar.figures(session(status="stalled", eta_seconds=None), "fr") == ["Bloquée", "47\u00a0%"]
    assert bar.figures(session(percent=None, eta_seconds=None), "en") == ["1:05"]
    assert bar.step_text(session()) == "Get (1/2)"
    assert dict(bar.facts(session(), "en"))["Speed"] == "24.0 MiB/s"
    assert bar.WORDS["en"].keys() == bar.WORDS["fr"].keys()


def test_a_failure_shows_while_another_task_runs():
    a, b, c = session("a"), session("b", status="stopped"), session("c", status="done")
    assert bar.pick([b, a, c], None) is a
    assert bar.badge([b, a, c], a, "en") == ("1 stopped", bar.TONE["stopped"])
    assert [bar.badge([a] + [b] * n, a, "fr")[0] for n in (1, 2)] == ["1 arrêtée", "2 arrêtées"]
    assert bar.badge([a, c], a, "en")[0] == "+1" and bar.badge([a], a, "en")[0] == ""


def test_what_stays():
    done, stopped, active = session("d", status="done"), session("s", status="stopped"), session("r")
    names = lambda now: [s["session_id"] for s in bar.visible([done, stopped, active], now)]
    assert names(1010) == ["d", "s", "r"] and names(1061) == ["s", "r"]


def test_pill_words():
    a, b = session("a"), session("b", status="stopped")
    assert bar.pill([a], a, "en") == ("47%", bar.TONE["running"])
    assert bar.pill([a, b], a, "en") == ("47%", bar.TONE["stopped"])
    assert bar.pill([a, b, session("c")], a, "en") == ("2 tasks", bar.TONE["stopped"])
    assert bar.pill([b], b, "fr") == ("Arrêtée", bar.TONE["stopped"])
    assert bar.pill([], None, "fr") == ("Tâches", bar.SOFT)


@pytest.fixture
def window():
    try:
        root = bar.make_root()
    except (ImportError, state.TaskEtaError):
        pytest.skip("needs tkinter and a screen")
    runtime._ensure_dir()
    yield root
    root.destroy()


def click(b, action):
    x0, y0, x1, y1, _ = next(h for h in b.hits if h[-1] == action)
    at = dict(x=int(x0 + x1) // 2, y=int(y0 + y1) // 2)
    event = type("Event", (), {**at, "x_root": b.x + at["x"], "y_root": b.y + at["y"]})
    b.press(event)
    b.release(event)
    b.root.update()


def test_window(window):
    items = [session("a", updated_at=time.time()), session("b", title="Render", status="stopped",
                                                           detail_text="Failed. Code 3", updated_at=time.time())]
    b = bar.Bar(window, "en", source=lambda now: list(items))
    b.refresh()
    window.update()
    assert window.state() == "normal" and window.winfo_height() == b.px(bar.HEIGHT)
    assert window.attributes("-topmost")
    place = b.x, b.y
    click(b, ("toggle",))
    assert b.open and window.winfo_height() > b.px(150)
    assert window.winfo_rooty() + b.offset == b.y  # the bar itself did not move
    assert len([h for h in b.hits if h[-1][0] == "pick"]) == 2
    click(b, ("pick", "b"))
    texts = [b.canvas.itemcget(i, "text") for i in b.canvas.find_all() if b.canvas.type(i) == "text"]
    assert "Failed. Code 3" in texts and (b.x, b.y) == place
    click(b, ("shrink",))
    assert window.state() == "normal" and window.winfo_width() < b.px(140) and (b.x, b.y) == place
    items.append(session("c", title="New"))
    b.refresh()
    window.update()
    assert b.small  # a new task does not undo the choice
    click(b, ("grow",))
    assert window.winfo_width() == b.px(bar.WIDTH) and not b.open and (b.x, b.y) == place


def test_many_projects():
    items = [session("a", project="api", eta_seconds=700), session("b", project="site", percent=None, eta_seconds=None),
             session("c", project="film", status="stopped"), session("d", project="old", status="done"),
             session("e", project="jeu", status="stalled", eta_seconds=None)]
    assert [s["project"] for s in bar.ordered(items)] == ["film", "jeu", "api", "site", "old"]
    found = bar.summary(items, "fr")
    assert (found["count"], found["left"], found["failed"]) == ("3 tâches", "au moins 12 min", "1 arrêtée")
    assert found["names"] == "jeu, api, site"
    assert bar.summary([items[0], session("x", eta_seconds=60)], "fr")["left"] == "jusqu’à 12 min"
    assert not bar.is_many([items[0], items[3]])


def test_more_projects_than_rows(window):
    items = [session(str(i), project=f"p{i:02}", title="Install") for i in range(bar.ROWS + 3)]
    b = bar.Bar(window, "en", source=lambda now: items)
    b.refresh()
    click(b, ("toggle",))
    listed = lambda: [h[-1][1] for h in b.hits if h[-1][0] == "pick"]
    first = listed()
    assert len(first) == bar.ROWS
    click(b, ("more",))
    assert sorted(first + listed()) == sorted(s["session_id"] for s in items)  # nobody is left out
    click(b, ("pick", listed()[0]))
    assert ("back",) in [h[-1] for h in b.hits]
    click(b, ("back",))
    assert len(listed()) == 3


def test_a_pill_at_the_edge_opens_on_the_screen(window):
    b = bar.Bar(window, "en", source=lambda now: [session()])
    b.refresh()
    b.act("shrink")
    edge = b.screen()[2]
    b.x = edge - b.width
    b.draw()
    click(b, ("grow",))
    assert window.winfo_rootx() + window.winfo_width() <= edge
    click(b, ("toggle",))
    click(b, ("shrink",))
    assert window.winfo_rootx() == edge - b.width  # the pill is back where it was


def test_drag_is_not_a_click_and_is_remembered(window):
    b = bar.Bar(window, "en", source=lambda now: [session()])
    b.refresh()
    event = lambda x, y: type("Event", (), {"x": 50, "y": 10, "x_root": x, "y_root": y})
    b.x, b.y = 100, 200
    b.press(event(150, 210))
    b.drag(event(190, 180))
    b.release(event(190, 180))
    assert (b.x, b.y, b.open) == (140, 170, False)
    assert bar.Bar(window, "en").load_place() == (140, 170)
    (runtime.data_dir() / "bar.json").write_text('{"x": 99999, "y": 5}')  # a monitor that is gone
    assert b.load_place()[0] < 99999


def test_near_the_top_the_details_open_downwards(window):
    b = bar.Bar(window, "fr", source=lambda now: [session()])
    b.x, b.y = 50, 10
    b.refresh()
    b.act("toggle")
    window.update()
    assert b.offset == 0 and window.winfo_height() > b.px(150)
    click(b, ("toggle",))  # the bar is still where it was
    assert not b.open


def test_idle(window):
    b = bar.Bar(window, "en", idle_exit=0.01, source=lambda now: [])
    quits = []
    window.quit = lambda: quits.append(1)
    b.draw()
    assert window.state() == "normal"  # it says hello first
    b.greet_until = 0
    b.draw()
    window.update()
    assert window.state() == "normal" and window.winfo_width() < b.px(140)  # a pill, never nothing
    click(b, ("grow",))
    assert window.winfo_width() == b.px(bar.WIDTH) and b.hits[-1][-1] == ("quit",)
    time.sleep(0.05)
    b.refresh()
    assert quits


def test_a_second_launch_brings_it_back(monkeypatch, capsys):
    monkeypatch.setattr(bar, "check_toolkit", lambda: None)
    monkeypatch.setattr(bar, "running", lambda: True)
    monkeypatch.setattr(runtime, "launch", lambda argv: pytest.fail("launched twice"))
    runtime._ensure_dir()
    assert main(["bar"]) == 0 and "already open" in capsys.readouterr().out
    assert bar.take_show_request() and not bar.take_show_request()
    bar.start(wait=False)
    assert not bar.take_show_request()  # `run --bar` does not reopen a pill


def test_run_with_bar(monkeypatch, capfd):
    calls = []

    def start(lang=None, wait=True):
        calls.append((lang, wait))
        raise state.TaskEtaError("no screen")

    monkeypatch.setattr(bar, "start", start)
    assert main(["run", "--title", "T", "--bar", "--no-serve", "--", sys.executable, "-c", "raise SystemExit(5)"]) == 5
    assert calls == [(None, False)] and "no screen" in capfd.readouterr().err


def test_real_process(window):
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    p = subprocess.Popen([sys.executable, "-m", "claude_task_eta", "bar", "--foreground", "--idle-exit", "2"], env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        end = time.monotonic() + 15
        while not bar.running() and time.monotonic() < end:
            time.sleep(0.05)
        assert bar.running()
        second = subprocess.run([sys.executable, "-m", "claude_task_eta", "bar", "--foreground"], env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=20)
        assert second.returncode == 1 and b"already open" in second.stdout
        out, _ = p.communicate(timeout=20)
        assert p.returncode == 0 and out == b""
    finally:
        p.kill()
        p.communicate()
    assert not bar.running()
