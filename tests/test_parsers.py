import re
from pathlib import Path

import pytest

from claude_task_eta.parsers import Context, clean, parse_end, parse_progress

FIXTURES = Path(__file__).parent / "fixtures"


def replay(name):
    ctx = Context()
    text = (FIXTURES / f"{name}.log").read_text("utf-8")
    return [p for p in (parse_progress(clean(x), ctx) for x in re.split(r"[\r\n]+", text)) if p]


@pytest.mark.parametrize("name,tool,unit,total", [
    ("aria2", "aria2c", "B", 11 * 2**20), ("curl", "curl", "B", 11.4 * 2**20),
    ("curlbar", "curl", "%", 100), ("wget", "wget", "B", 12_000_000),
    ("ffmpeg", "ffmpeg", "x", 60), ("tqdm", "tqdm", "B", 3e9)])
def test_real_output(name, tool, unit, total):
    found = replay(name)
    assert len(found) >= 2
    last = found[-1]
    assert (last.tool, last.unit) == (tool, unit)
    assert last.total == pytest.approx(total)
    assert last.pct() >= 87
    assert all(0 <= p.pct() <= 100 for p in found if p.pct() is not None)


def one(line):
    return parse_progress(line, Context())


def test_line_from_the_original_report():
    p = one("[#c30b27 2.2GiB/2.8GiB(76%) CN:8 DL:1.4MiB ETA:7m39s]")
    assert (p.pct(), p.speed) == (76, 1.4 * 2**20)


def test_aria2_unknown_size_and_parallel():
    assert one("[#c30b27 16KiB/0B CN:1 DL:15KiB]").pct() is None
    p = one("[DL:3.0MiB][#aaaaaa 1.0MiB/4.0MiB(25%)][#bbbbbb 1.0MiB/4.0MiB(25%)]")
    assert (p.pct(), p.speed) == (25, 3 * 2**20)


def test_tqdm_variants():
    p = one(" 74%|███████▍ | 3000/4054 [00:05<00:02, 543.20frames/s]")
    assert (p.speed, p.unit) == (543.2, "it")
    assert one("x: 10%|█ | 1/10 [00:02<00:18, 2.00s/it, loss=0.1]").speed == 0.5
    assert one("m.bin: 50%|█ | 1.00G/2.00G [00:02<00:18, 1.40MB/s]").speed == 1.4e6


def test_ffmpeg_past_its_estimate_loses_percentage():
    ctx = Context(media_total=10)
    assert parse_progress("frame=1 time=00:00:20.00 bitrate=1 speed=2x", ctx).pct() is None


def test_ordinary_text_is_not_progress():
    for line in ("coverage: 87%", "100% tests passed", "time=5", "", "#" * 80, "1 2 3 4 5 6 7 8 9"):
        assert one(line) is None


def test_end_footer():
    assert parse_end("[exited with code 3]") == ("exited", 3)
    assert parse_end("[killed]") == ("killed", None)
    assert parse_end("echo [exited with code 3]") is None
    assert parse_end("worker [killed] by user") is None


def test_clean_removes_terminal_injection():
    assert clean("\x1b]0;pwned\x07a\x1b[31mb\x1b[2J\u202ec") == "abc"


SHA = "69f74147e3334731bc3a76048724833325d2ec74642fb52620eda87352e3d4f1"


@pytest.mark.parametrize("name,shown", [
    (SHA + ".part", "69f741…d4f1.part"), (SHA, "69f741…d4f1"), (SHA.upper() + ".tmp", "69F741…D4F1.tmp"),
    (SHA * 2 + ".incomplete", "69f741…d4f1.incomplete"), (SHA[:32], "69f741…8333"),
    ("model.bin", "model.bin"), ("deadbeef.part", "deadbeef.part"), (SHA + ".mp4", SHA + ".mp4"),
    ("reel-" + SHA[:40], "reel-" + SHA[:40]), ("e42e4ae7-406c-5efe-9f1e-eaef1a38c49f", "e42e4ae7-406c-5efe-9f1e-eaef1a38c49f"),
])
def test_long_hash_names_are_shortened(name, shown):
    ctx = Context()
    parse_progress(f"FILE: C:/tmp/{name}", ctx)
    assert parse_progress("[#c30b27 1.0GiB/2.0GiB(50%) CN:8 DL:1.4MiB]", ctx).label == shown
