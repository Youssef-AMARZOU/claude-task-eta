import os
import time

import pytest

from claude_task_eta import installs, tasks
from claude_task_eta.i18n import strip
from claude_task_eta.monitor import Monitor

TORCH = "torch-2.16.0-cp313-cp313-manylinux_2_28_x86_64.whl"


@pytest.fixture(autouse=True)
def places(monkeypatch, tmp_path):
    """No test may see the installs of the computer it runs on."""
    monkeypatch.setattr(installs, "temp_dirs", lambda: [tmp_path / "temp"])
    monkeypatch.setattr(installs, "npm_logs", lambda: list((tmp_path / "npm").glob("*.log")))
    monkeypatch.setattr(installs, "_claimed", {})
    monkeypatch.setattr(installs, "uv_caches", lambda: [tmp_path / "uv"])


def on_disk(tmp_path, mega, name=TORCH):
    folder = tmp_path / "temp" / "pip-unpack-abc"
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / name, "wb") as f:
        f.truncate(int(mega * 1e6))


def look(m, now, lang="en"):
    s = strip(m.poll(now), lang)
    return s["pct"], s["install"] and s["install"]["phase"], s["install"] and s["install"]["facts"]


def test_pip_from_start_to_end(make_log, add, tmp_path):
    log, now = make_log(text="Collecting torch\n  Downloading torch.whl.metadata (29 kB)\nCollecting numpy\n"), time.time()
    m = Monitor(session="s1")
    assert look(m, now) == (None, "Looking for packages", ["2 found"])
    add(log, "Downloading numpy-2.6.0-cp313-any.whl (16.4 MB)\n   ━━━━ 16.4/16.4 MB 92.2 MB/s  0:00:00\n"
             f"Downloading {TORCH} (500.0 MB)\n")
    on_disk(tmp_path, 100)
    look(m, now + 1)
    on_disk(tmp_path, 200)
    assert look(m, now + 2) == (40, "Downloading torch 2.16.0", [
        "200.0\u00a0MB / 500.0\u00a0MB", "100.0\u00a0MB/s", "3 s left", "1 downloaded"])
    s = strip(m.poll(now + 2), "fr")["install"]
    assert s["phase"] == "Téléchargement de torch 2.16.0" and s["facts"][0] == "200,0\u00a0Mo / 500,0\u00a0Mo"
    assert [(f["name"], f["over"]) for f in s["files"]] == [("numpy 2.6.0", True), ("torch 2.16.0", False)]
    on_disk(tmp_path, 500)
    assert look(m, now + 3)[0] == 100 and m.busy(now + 60)  # the file is over, not the install
    add(log, "   ━━━━ 500.0/500.0 MB 99 MB/s  0:00:05\nInstalling collected packages: numpy, torch\n")
    assert look(m, now + 4) == (None, "Installing 2 packages", ["2 downloaded (516.4\u00a0MB)"])
    add(log, "Successfully installed numpy torch\n[exited with code 0]\n")
    assert look(m, now + 5) == (None, None, None) and not m.busy(now + 5)


def test_pip_that_hides_its_output(make_log, tmp_path):
    make_log(text="")
    on_disk(tmp_path, 100)
    now = time.time()
    assert look(Monitor(session="s1"), now) == (None, None, None)  # it could be anyone's file
    m = Monitor(session="s1", expect="pip")
    m.poll(now)
    on_disk(tmp_path, 150)
    pct, phase, facts = look(m, now + 1)
    assert (pct, phase) == (None, "Downloading torch 2.16.0") and facts == ["150.0\u00a0MB", "50.0\u00a0MB/s"]


def npm_log(tmp_path, folder, at=None):
    name = time.strftime("%Y-%m-%dT%H_%M_%S_123Z-debug-0.log", time.gmtime(at or time.time()))
    path = tmp_path / "npm" / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(f"4 silly config load:file:{folder}/.npmrc\n7 verbose title npm install vite\n"
                    "187 silly placeDep ROOT vite@8.1.0 OK for:  want: *\n")
    return path


def test_npm(make_log, add, tmp_path):
    make_log(text="")
    log, m, now = npm_log(tmp_path, "/proj"[1:]), Monitor(session="s1"), time.time()
    assert look(m, now) == (None, "Looking for packages", ["1 found"])
    url = "https://registry.npmjs.org"
    add(log, "".join(f"9 silly tarball no local data for {n}@{url}/{n}/-/x-1.0.0.tgz. Extracting by manifest.\n"
                     for n in ("vite", "@oxc/types", "fdir", "next")))
    add(log, f"9 http cache fdir@{url}/fdir/-/fdir-6.5.0.tgz 0ms (cache hit)\n"
             f"9 http fetch GET 200 {url}/@oxc/types/-/types-1.0.0.tgz 12ms (cache miss)\n")
    assert look(m, now + 1) == (50, "Downloading 4 packages", ["2 downloaded"])


def test_npm_of_another_project_or_time(make_log, tmp_path):
    make_log(text="")
    npm_log(tmp_path, "/other")
    npm_log(tmp_path, "proj", time.time() - 900)
    assert look(Monitor(session="s1"), time.time()) == (None, None, None)


def test_uv(make_log, add):
    log = make_log(text="Resolved 3 packages in 1ms\nDownloading torch (300.0MiB)\nDownloading numpy (100.0MiB)\n")
    m = Monitor(session="s1")
    assert look(m, time.time())[:2] == (0, "Downloading 2 packages")
    add(log, " Downloaded numpy\n")
    assert look(m, time.time()) == (25, "Downloading 2 packages", ["1 downloaded"])
    add(log, " Downloaded torch\nPrepared 3 packages in 1s\n")
    assert look(m, time.time())[1] == "Installing 3 packages"


def test_the_bar_names_the_phase(make_log, tmp_path):
    make_log(text=f"Downloading {TORCH} (500.0 MB)\n")
    on_disk(tmp_path, 250)
    s = tasks.Everything("fr")(time.time())[0]
    assert (s["phase"], s["percent"]) == ("Téléchargement de torch 2.16.0", 50.0)


@pytest.mark.parametrize("command, tool", [
    ("pip install torch", "pip"), ("python -m pip3 install x | tail -3", "pip"), ("cd a && npm ci", "npm"),
    ("npm run build", ""), ("uv pip install x", "uv"), ("uv sync", "uv"), ("pipx list", ""), ("echo hi", "")])
def test_tool_of(command, tool):
    assert installs.tool_of(command) == tool


FORMS = {
    "uv pip install torch": "uv", "uv.exe pip install torch": "uv", "uv --no-cache pip install torch": "uv",
    '& "C:\\Users\\me\\.local\\bin\\uv.exe" pip install torch': "uv", "python -m uv pip install torch": "uv",
    "uv --directory web sync": "uv", "Set-Location x; uv add torch": "uv",
    "pip3.14 install x": "pip", "v\\Scripts\\pip.exe install x": "pip", "py -m pip --no-cache-dir install x": "pip",
    "npm.cmd ci": "npm", "npm --prefix web install": "npm", "npm create vite": "npm",
    "uv --version": "", "uv venv": "", "pip list": "", "npm run install-things": "", "npm test": "", "git add uv": "",
}


@pytest.mark.parametrize("command", FORMS)
def test_how_an_installer_is_called(command):
    assert installs.tool_of(command) == FORMS[command]


def test_a_long_command_is_read_at_once():
    began = time.perf_counter()
    assert installs.tool_of("uv " + "-a b " * 20000) == "" and time.perf_counter() - began < 1


def unpack(folder, mega, *names):
    for name in names:
        (folder / name).mkdir(parents=True, exist_ok=True)
    with open(folder / names[0] / "lib.bin", "wb") as f:
        f.truncate(int(mega * 1e6))


def test_uv_that_says_nothing(make_log, add, tmp_path):
    log, now, cache = make_log(text=""), time.time(), tmp_path / "uv"
    unpack(cache / ".tmpAAA", 200, "torch", "functorch")
    unpack(cache / ".tmpBBB", 10, "scipy")
    unpack(cache / ".tmpCCC", 1, "python")  # uv's own scripts
    assert look(Monitor(session="s1"), now) == (None, None, None)  # it could be anyone's
    m = Monitor(session="s1", expect="uv")
    assert look(m, now) == (None, "Downloading torch", ["210.0\u00a0MB unpacked"])
    (cache / "archive-v0").mkdir()
    (cache / ".tmpBBB" / "scipy-1.18.1.dist-info").mkdir()
    (cache / ".tmpBBB").rename(cache / "archive-v0" / "x1")
    unpack(cache / ".tmpAAA", 300, "torch")
    assert look(m, now + 2) == (None, "Downloading torch", ["310.0\u00a0MB unpacked", "1 downloaded"])
    assert m.busy(now + 2)
    (cache / ".tmpAAA" / "torch-2.16.0.dist-info").mkdir()
    (cache / ".tmpAAA").rename(cache / "archive-v0" / "x2")
    look(m, now + 4)
    s = strip(m.poll(now + 6), "en")["install"]
    assert s["phase"] == "Installing 2 packages"
    assert sorted(f["name"] for f in s["files"]) == ["scipy 1.18.1", "torch 2.16.0"]
    add(log, "Resolved 2 packages in 9ms\nDownloading torch (100.0MiB)\nDownloading scipy (100.0MiB)\n Downloaded scipy\n")
    assert look(m, now + 8)[0] == 50  # its messages take over when they come
    add(log, "[exited with code 0]\n")
    assert look(m, now + 9)[1] is None and not m.busy(now + 9)


def test_uv_leaves_older_packages_out(make_log, tmp_path):
    later = time.time() + 3600
    make_log(text="", age=-3600)
    unpack(tmp_path / "uv" / ".tmpOLD", 5, "numpy")
    assert look(Monitor(session="s1", expect="uv"), later) == (None, None, None)
