import os

import pytest

from claude_task_eta.cli import main
from claude_task_eta.logs import TAIL, Tail, check_log, find_logs
from claude_task_eta.progress import Task
from claude_task_eta.state import UsageError, init, load, start_step


@pytest.mark.parametrize("line,sep,pct", [
    ("[#c30b27 2.2GiB/2.8GiB(76%) CN:8 DL:1.4MiB ETA:7m39s]", "\n", 76),
    (" 42 11.4M   42 4955k    0     0  3081k      0  0:00:03  0:00:01  0:00:02 3080k", "\r", 42),
    ("Transcribe:  74%|███████▍ | 74/100 [00:07<00:02, 9.95it/s]", "\r", 74),
    ("frame=   78 fps= 77 q=28.0 size=0kB time=00:00:30.00 bitrate=0.1kbits/s speed=3.01x", "\r", 50),
    ("  1350K .......... .......... .......... .......... .......... 46%  866M 0s", "\n", 46),
])
def test_any_chunk_boundary(make_log, add, line, sep, pct):
    """Carriage returns must not block, and a cut line must not be misread."""
    data = (sep + line + sep).encode()
    for cut in range(1, len(data), 7):
        log = make_log(text="  Duration: 00:01:00.00, start\n")
        task = Task(log)
        task.poll(1e10)
        for piece in (data[:cut], data[cut:]):
            with open(log, "ab") as f:
                f.write(piece)
            task.poll(1e10 + cut)
            assert task.progress is None or task.progress.pct() == pct
        assert task.progress.pct() == pct


def test_redraw_without_line_end_is_read_once_settled(make_log, add):
    log = make_log()
    task = Task(log)
    task.poll(1e10)
    add(log, "\rw:  50%|█████     | 5/10 [00:05<00:05, 1.00it/s]")
    task.poll(1e10 + 1)
    assert task.progress is None
    task.poll(1e10 + 2)
    assert task.progress.pct() == 50


def test_large_log_keeps_header_and_tail(make_log, add):
    log = make_log(text="  Duration: 00:01:40.00, start\n" + ("y" * 99 + "\n") * 9000)
    add(log, "frame=1 time=00:00:50.00 bitrate=1 speed=2x\r")
    tail = Tail(log)
    lines, _, _ = tail.poll()
    assert sum(map(len, lines)) < 2 * TAIL and tail.offset == log.stat().st_size
    task = Task(log)
    task.poll(1e10)
    assert task.progress.pct() == 50


def test_truncated_log_restarts(make_log):
    log = make_log(text="aaaa\nbbbb\n")
    tail = Tail(log)
    tail.poll()
    log.write_text("c\n")
    assert tail.poll()[0] == ["c"]


def test_attach_accepts_a_task_log(make_log):
    log = make_log()
    assert os.path.samefile(check_log(str(log)), log)


def test_attach_rejects_paths_outside(tmp_path, make_log, capsys):
    log = make_log()
    outside = tmp_path / "secret.output"
    outside.write_text("x")
    init("s1", "T", "A")
    start_step("s1", 1)
    root = log.parents[3]
    bad = [outside, log.parent / ".." / ".." / ".." / ".." / "secret.output", log.parent,
           log.parent / "missing.output", root / "proj" / "x.output", str(root) + "-evil/p/s/tasks/a.output"]
    for path in bad:
        assert main(["attach", "--session", "s1", "--file", str(path)]) == 2, path
    assert load("s1")["steps"][0]["logs"] == []


@pytest.mark.skipif(os.name == "nt", reason="needs symlinks")
def test_links_are_rejected_and_not_scanned(tmp_path, make_log):
    log = make_log()
    secret = tmp_path / "secret"
    secret.write_text("x")
    link = log.parent / "agent.output"
    link.symlink_to(secret)
    (log.parents[2] / "s2").symlink_to(log.parents[1])
    for path in (link, log.parents[2] / "s2" / "tasks" / "a.output"):
        with pytest.raises(UsageError, match="link"):
            check_log(str(path))
    assert link not in find_logs()
    with pytest.raises(OSError):  # swapped for a link after the check
        Tail(link).poll()


@pytest.mark.skipif(os.name == "nt", reason="needs symlinks")
def test_attach_accepts_another_spelling_of_the_temp_folder(tmp_path, make_log):
    """As with /tmp and /private/tmp on macOS, or short names on Windows."""
    log = make_log()
    alias = tmp_path.parent / (tmp_path.name + "-alias")
    alias.symlink_to(tmp_path)
    assert check_log(str(alias / log.relative_to(tmp_path))) == find_logs()[0]


@pytest.mark.skipif(os.name != "nt", reason="8.3 names exist on Windows only")
def test_attach_expands_windows_short_names(make_log):
    import ctypes

    log = make_log("a-long-task-name")
    buffer = ctypes.create_unicode_buffer(1024)
    ctypes.windll.kernel32.GetShortPathNameW(str(log), buffer, len(buffer))
    if "~" not in buffer.value:
        pytest.skip("short names are disabled on this drive")
    assert str(check_log(buffer.value)) == str(find_logs()[0])


@pytest.fixture
def opened(monkeypatch):
    """Paths opened by the tailer, in order."""
    real, calls = os.open, []

    def spy(path, *args, **kwargs):
        calls.append(str(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "open", spy)
    return calls


def test_unchanged_log_is_not_reopened(make_log, add, opened):
    log = make_log(text="one\n[exited with code 0]\n")
    tail = Tail(log)
    assert tail.poll()[0] == ["one", "[exited with code 0]"]
    for _ in range(5):
        assert tail.poll()[0] == []
    assert opened == [str(log)]
    add(log, "two\n")
    assert tail.poll()[0] == ["two"] and len(opened) == 2


def test_settled_redraw_needs_no_reopening(make_log, opened):
    tail = Tail(make_log(text="a\n50%"))
    assert [tail.poll()[0] for _ in range(3)] == [["a"], ["50%"], []]
    assert len(opened) == 1


def test_same_size_rewrite_is_detected(make_log):
    log = make_log(text="aaaa\nbbbb\n")
    tail = Tail(log)
    tail.poll()
    log.write_bytes(b"cccc\ndddd\n")
    os.utime(log, ns=(1, 1))
    lines, _, grew = tail.poll()
    assert (lines, grew) == (["cccc", "dddd"], True)


def test_new_timestamp_alone_does_not_replay_the_log(make_log, opened):
    """Windows may update the write time after the size, with nothing new to read."""
    log = make_log(text="aaaa\n")
    tail = Tail(log)
    tail.poll()
    os.utime(log, ns=(1, 1))
    assert (tail.poll()[0], tail.poll()[0], len(opened)) == ([], [], 2)
