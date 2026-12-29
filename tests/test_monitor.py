import io
import json

import pytest

from claude_task_eta import state
from claude_task_eta.cli import main
from claude_task_eta.i18n import STRINGS, view
from claude_task_eta.monitor import Monitor
from claude_task_eta.tui import render


def aria(gib, speed):
    return f"[#c30b27 {gib}GiB/2.8GiB(76%) CN:8 DL:{speed} ETA:30h56m24s]\n"


def feed(m, log, add, start, stop, line, t):
    for i in range(start, stop):
        add(log, line)
        snap = m.poll(t + i)
    return snap


def test_speed_is_a_30_second_average(make_log, add):
    log = make_log()
    m, t = Monitor(), log.stat().st_mtime
    feed(m, log, add, 1, 41, aria(2.2, "1.0MiB"), t)
    s = feed(m, log, add, 41, 56, aria(2.2, "2.0MiB"), t)["task"]
    # Seconds 25 to 55: 16 samples at 1 MiB/s and 15 at 2 MiB/s.
    assert s["speed"] / 2**20 == pytest.approx((16 + 30) / 31, rel=0.01)


def test_dip_shows_a_badge_and_hides_eta_until_speed_settles(make_log, add):
    log = make_log()
    m, t = Monitor(), log.stat().st_mtime
    s = feed(m, log, add, 1, 61, aria(2.2, "1.4MiB"), t)
    # Rounded sizes do not move for a minute: that is not a stall.
    assert s["task"]["state"] == "running" and s["task"]["eta"] == pytest.approx(0.6 * 1024 / 1.4, rel=0.01)
    v = view(feed(m, log, add, 61, 71, aria(2.2, "11KiB"), t), "en")
    assert v["task"]["eta"] is None
    assert (v["text"]["badge"], v["text"]["headline"]) == ("Slower than usual", "76% done")
    s = feed(m, log, add, 71, 200, aria(2.2, "11KiB"), t)
    assert s["task"]["state"] == "running" and s["task"]["eta"] > 36000


def test_stall_then_exit_footer(make_log, add):
    log = make_log()
    m, t = Monitor(), log.stat().st_mtime
    add(log, aria(2.2, "1.4MiB"))
    m.poll(t + 1)
    s = feed(m, log, add, 2, 40, aria(2.2, "0B"), t)
    assert s["task"]["state"] == "stalled" and s["task"]["eta"] is None
    assert not any("auto" in x.lower() for x in (STRINGS["en"]["dip_msg"], STRINGS["en"]["stalled_msg"]))
    add(log, "[exited with code 0]\n")
    assert m.poll(t + 41)["task"]["state"] == "done"
    add(log, "still talking\n")  # it was the command's own text, not the footer
    assert m.poll(t + 42)["task"]["state"] == "stalled"
    add(log, "[exited with code 7]\n")
    assert m.poll(t + 43)["task"]["exit_code"] == 7


def test_finish_without_footer(make_log, add):
    log = make_log(text="x: 100%|██| 10/10 [00:05<00:00, 2.00it/s]\n")
    m, t = Monitor(), log.stat().st_mtime
    assert m.poll(t + 1)["task"]["state"] == "finishing"
    v = view(m.poll(t + 60), "en")
    assert (v["task"]["state"], v["text"]["tone"]) == ("complete", "done")


def test_scan_prefers_live_progress_over_newer_logs(make_log):
    make_log("download", text=aria(1, "1MiB"), age=5)
    make_log("ls", text="files\n[exited with code 0]\n")
    make_log("agent", text='{"type":"user"}\n' + aria(1, "1MiB"))
    assert Monitor().poll()["task"]["id"] == "download"


def test_pipeline_uses_the_running_steps_log(make_log):
    a = make_log("a", text=aria(1, "1MiB") + "[exited with code 0]\n")
    b = make_log("b", text=aria(1, "1MiB"))
    state.init("s1", "Reel", "Get|Render")
    m = Monitor()
    state.start_step("s1", 1)
    state.attach("s1", a)
    v = view(m.poll(), "en")
    assert (v["task"]["id"], v["text"]["headline"], v["text"]["title"]) == ("a", "Step finished", "Reel")
    assert [o["id"] for o in v["others"]] == ["b"]
    state.start_step("s1", 2)
    state.attach("s1", b)
    assert m.poll()["task"]["id"] == "b"
    state.finish("s1", "done", "ready")
    assert view(m.poll(), "en")["text"]["note"] == "ready"
    make_log("later", text=aria(1, "1MiB"))
    s = m.poll()
    assert s["pipeline"] is None and s["task"]["id"] == "later"


def test_two_active_sessions_need_a_choice(make_log, capsys):
    make_log("a", "s1", aria(1, "1MiB"))
    make_log("b", "s2", aria(1, "1MiB"))
    state.init("s3", "Third job", "A")
    assert main(["--json"]) == 3
    err = capsys.readouterr().err
    assert "--session" in err and all(s in err for s in ("s1", "s2", "s3  Third job"))
    assert main(["--json", "--session", "s2"]) == 0
    assert json.loads(capsys.readouterr().out)["task"]["id"] == "b"
    assert main(["--json", "--file", str(make_log("a", "s1", aria(1, "1MiB")))]) == 0


def test_viewer_stays_on_its_session(make_log):
    make_log("a", "s1", aria(1, "1MiB"))
    m = Monitor()
    assert m.poll()["session"] == "s1"
    make_log("b", "s2", aria(1, "1MiB"))
    s = m.poll()
    assert s["session"] == "s1" and s["task"]["id"] == "a" and not s["others"]


def test_every_view_renders_in_both_languages(make_log):
    from rich.console import Console

    assert STRINGS["en"].keys() == STRINGS["fr"].keys()
    m = Monitor()
    snaps = [m.poll()]
    state.init("s1", "[bold]Reel[/bold]", "Get|Render")
    snaps.append(m.poll())
    state.start_step("s1", 1)
    state.attach("s1", make_log(text=aria(1, "1MiB")))
    snaps.append(m.poll())
    state.finish("s1", "failed", "no")
    snaps.append(m.poll())
    for lang in STRINGS:
        console = Console(width=80, record=True, file=io.StringIO())
        for snap in snaps:
            console.print(render(view(snap, lang), lang, 80))
        assert "[bold]Reel[/bold]" in console.export_text()  # log text is never markup


def test_killed_task_shows_as_stopped(make_log, add):
    log = make_log(text=aria(2.2, "1.4MiB"))
    m, t = Monitor(), log.stat().st_mtime
    m.poll(t + 1)
    add(log, "\n[killed]\n")
    v = view(m.poll(t + 2), "en")
    assert (v["task"]["state"], v["task"]["eta"], v["text"]["tone"]) == ("killed", None, "stopped")
    assert v["text"]["headline"] == "Stopped" and v["task"]["pct"] == 76
    assert not m._active(t + 2)  # no longer counts as an active session
    add(log, "more text\n")
    assert m.poll(t + 3)["task"]["state"] == "running"


def test_killed_step_shows_as_stopped_until_the_pipeline_moves(make_log):
    state.init("s1", "Reel", "Get|Render")
    state.start_step("s1", 1)
    state.attach("s1", make_log(text="x\n[killed]\n"))
    m = Monitor()
    assert view(m.poll(), "fr")["text"]["headline"] == "Arrêtée"
    state.finish("s1", "done")
    assert view(m.poll(), "fr")["text"]["tone"] == "done"


def test_explicit_title_is_never_shortened(make_log):
    sha = "69f74147e3334731bc3a76048724833325d2ec74642fb52620eda87352e3d4f1"
    log = make_log(text=f"FILE: C:/tmp/{sha}.part\n" + aria(1, "1MiB"))
    assert view(Monitor().poll(), "en")["text"]["title"] == "69f741…d4f1.part"
    state.init("s1", sha, "Get")
    state.start_step("s1", 1)
    state.attach("s1", log)
    assert view(Monitor().poll(), "en")["text"]["title"] == sha
