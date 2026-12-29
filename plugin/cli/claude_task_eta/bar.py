"""`claude-task-eta bar`: a small window that stays on top of other apps.

It reads the same files as the API server, directly: no server, no token, no
network. It shrinks to a pill when nothing runs, and ends by itself after a while.
"""
from __future__ import annotations

import contextlib
import json
import os
import signal
import time
from typing import List, Optional

from . import runs, runtime
from .i18n import amount, detect
from .serve import ACTIVE
from .state import TaskEtaError
from .tasks import Everything

DONE_SHOWN = 60  # seconds a finished task stays; a stopped one stays as long as it is listed
GREETING = 8

WORDS = {
    "en": {"running": "Running", "slow": "Slower than usual", "stalled": "Stalled", "stopped": "Stopped",
           "done": "Done", "pending": "to do", "step": "in progress", "ok": "done", "failed": "failed",
           "left": "{t} left", "n_stopped": "{n} stopped", "progress": "Progress", "remaining": "Time left",
           "speed": "Speed", "elapsed": "Elapsed", "unknown": "unknown", "tasks": "Tasks", "shrink": "Shrink", "back": "All tasks",
           "count": "{n} tasks", "until": "up to {t}", "atleast": "at least {t}", "more": "+ {n} more",
           "quit": "Quit", "idle": "No task running. Progress appears here when one starts."},
    "fr": {"running": "En cours", "slow": "Plus lent que d’habitude", "stalled": "Bloquée", "stopped": "Arrêtée",
           "done": "Terminée", "pending": "à faire", "step": "en cours", "ok": "terminée", "failed": "échouée",
           "left": "reste {t}", "n_stopped": "{n} arrêtée{s}", "progress": "Progression", "remaining": "Temps restant",
           "speed": "Vitesse", "elapsed": "Écoulé", "unknown": "inconnu", "tasks": "Tâches", "shrink": "Réduire", "back": "Toutes",
           "count": "{n} tâches", "until": "jusqu’à {t}", "atleast": "au moins {t}", "more": "+ {n} autres",
           "quit": "Quitter", "idle": "Aucune tâche. La progression s’affichera ici."},
}
TONE = {"running": "#7db4ff", "slow": "#f2be5c", "stalled": "#f59a62", "stopped": "#ff8a8a", "done": "#79d79b"}
BACK, RAISED, EDGE, TRACK = "#1d232d", "#272f3c", "#42506a", "#2c3543"
TEXT, SOFT = "#e9edf3", "#a9b5c5"


# --- words and choices, without any window -------------------------------

def eta(seconds: float) -> str:
    if seconds < 58:
        return f"{max(5, -(-int(seconds) // 5) * 5)} s"
    minutes = max(1, int(seconds / 60 + 0.5))
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60:02d}"


def clock(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def percent(value: float, lang: str) -> str:
    return f"{int(value)}\u00a0%" if lang == "fr" else f"{int(value)}%"


def visible(sessions: List[dict], now: float) -> List[dict]:
    return [s for s in sessions if s["status"] != "done" or now - s["updated_at"] < DONE_SHOWN]


def pick(sessions: List[dict], chosen: Optional[str]) -> Optional[dict]:
    for wanted in (lambda s: s["session_id"] == chosen, lambda s: s["status"] in ACTIVE, lambda s: True):
        found = next(filter(wanted, sessions), None)
        if found:
            return found
    return None


def step_text(s: dict) -> str:
    if s.get("phase"):
        return s["phase"]
    i, steps = s["current_step_index"], s["steps"]
    if i is None or len(steps) == 1 and steps[0]["label"] == s["title"]:
        return ""
    return f"{steps[i]['label']} ({i + 1}/{len(steps)})" if len(steps) > 1 else steps[i]["label"]


def figures(s: dict, lang: str) -> List[str]:
    w, out = WORDS[lang], []
    if s["status"] != "running":
        out.append(w[s["status"]])
    if s["percent"] is not None and s["status"] != "done":
        out.append(percent(s["percent"], lang))
    if s["status"] in ACTIVE:
        if s["eta_seconds"] is not None:
            out.append(w["left"].format(t=eta(s["eta_seconds"])))
        elif s["percent"] is None:
            out.append(clock(s["elapsed_seconds"]))
    return out


def badge(sessions: List[dict], current: dict, lang: str):
    """(text, color) about the other tasks: a failure must not hide behind a number."""
    others = [s for s in sessions if s is not current]
    failed = sum(s["status"] == "stopped" for s in others)
    if failed:
        return WORDS[lang]["n_stopped"].format(n=failed, s="s" if failed > 1 else ""), TONE["stopped"]
    return (f"+{len(others)}", SOFT) if others else ("", SOFT)


ORDER = ("stopped", "stalled", "slow", "running", "done")


def ordered(sessions: List[dict]) -> List[dict]:
    """Problems first, then what has figures. Stable, so rows do not dance."""
    return sorted(sessions, key=lambda s: (ORDER.index(s["status"]), s["percent"] is None,
                                           s.get("project", "").lower(), s["title"].lower(), s["session_id"]))


def name(s: dict) -> str:
    return s.get("project") or s["title"]


def summary(sessions: List[dict], lang: str) -> dict:
    """Several tasks at once: how many, how long in all, what went wrong."""
    w = WORDS[lang]
    active = [s for s in sessions if s["status"] in ACTIVE]
    known = [s["eta_seconds"] for s in active if s["eta_seconds"] is not None]
    failed = len([s for s in sessions if s["status"] == "stopped"])
    worst = ordered(active)[0]
    return {
        "count": w["count"].format(n=len(active)), "tone": TONE[worst["status"]],
        # The longest one tells when everything is over, unless some do not say.
        "left": w["until" if len(known) == len(active) else "atleast"].format(t=eta(max(known))) if known else "",
        "failed": w["n_stopped"].format(n=failed, s="s" if failed > 1 else "") if failed else "",
        "names": ", ".join(dict.fromkeys(name(s) for s in ordered(active))),
    }


def is_many(sessions: List[dict]) -> bool:
    return sum(s["status"] in ACTIVE for s in sessions) > 1


def pill(sessions: List[dict], current: Optional[dict], lang: str):
    """(text, color) of the small form. Any failure turns it red."""
    if not current:
        return WORDS[lang]["tasks"], SOFT
    failed = any(s["status"] == "stopped" for s in sessions)
    if is_many(sessions):
        found = summary(sessions, lang)
        return found["count"], TONE["stopped"] if failed else found["tone"]
    return figures(current, lang)[0], TONE["stopped" if failed else current["status"]]


def facts(s: dict, lang: str) -> List[tuple]:
    w, out = WORDS[lang], []
    if s["percent"] is not None:
        out.append((w["progress"], percent(s["percent"], lang)))
    if s["status"] in ACTIVE:
        out.append((w["remaining"], w["unknown"] if s["eta_seconds"] is None else eta(s["eta_seconds"])))
    if s["speed_bps"] is not None:
        out.append((w["speed"], amount(s["speed_bps"], "B") + "/s"))
    return out + [(w["elapsed"], clock(s["elapsed_seconds"]))]


# --- the window ----------------------------------------------------------

WIDTH, HEIGHT = 480, 40
ROWS = 8  # tasks listed at a time


class Bar:
    def __init__(self, root, lang: str, idle_exit: float = 600, source=None) -> None:
        import tkinter as tk
        from tkinter import font

        self.root, self.lang, self.idle_exit = root, lang, idle_exit
        self.source = source or Everything(lang)
        self.k = max(1.0, root.winfo_fpixels("1i") / 96)
        family = "Segoe UI" if os.name == "nt" else font.nametofont("TkDefaultFont").actual("family")
        self.fonts = {name: font.Font(root=root, family=family, size=-round(size * self.k), weight=weight)
                      for name, size, weight in (("text", 13, "normal"), ("bold", 13, "bold"), ("small", 12, "normal"))}
        self.canvas = tk.Canvas(root, highlightthickness=0, bd=0, bg=BACK, cursor="hand2")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<ButtonPress-1>", self.press)
        self.canvas.bind("<B1-Motion>", self.drag)
        self.canvas.bind("<ButtonRelease-1>", self.release)
        self.sessions: List[dict] = []
        self.chosen: Optional[str] = None  # the task whose details are open
        self.page = 0
        self.open = self.small = self.shown = False
        self.width, self.height, self.offset = self.px(WIDTH), self.px(HEIGHT), 0
        self.held = None
        self.hits: List[tuple] = []
        self.greet_until = time.monotonic() + GREETING
        self.active_at = time.monotonic()
        self.x, self.y = self.load_place()

    def px(self, value: float) -> int:
        return round(value * self.k)

    # Where it is.

    def screen(self):
        """Left, top, width and height of all monitors together."""
        if os.name == "nt":
            import ctypes

            return tuple(ctypes.windll.user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))
        return 0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight()

    def load_place(self):
        left, top, width, height = self.screen()
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
            raw = json.loads((runtime.data_dir() / "bar.json").read_text("ascii"))
            x, y = int(raw["x"]), int(raw["y"])
            # A monitor may have been unplugged since.
            if left <= x <= left + width - self.px(HEIGHT) and top <= y <= top + height - self.px(HEIGHT):
                return x, y
        # Bottom center of the main screen, above where a prompt usually is.
        return ((self.root.winfo_screenwidth() - self.px(WIDTH)) // 2, self.root.winfo_screenheight() - self.px(240))

    def left(self) -> int:
        """Where it is drawn: a pill at the right edge must not open off the screen."""
        left, _, width, _ = self.screen()
        return max(left, min(self.x, left + width - self.width))

    def save_place(self) -> None:
        with contextlib.suppress(OSError):
            path = runtime.data_dir() / "bar.json"
            os.replace(runtime._temp(path.parent, json.dumps({"x": self.x, "y": self.y})), path)

    # The mouse: a drag moves the bar, a click acts.

    def press(self, event) -> None:
        self.held = (event.x_root, event.y_root, self.left(), self.y, event.x, event.y, False)

    def drag(self, event) -> None:
        if not self.held:
            return
        x0, y0, x, y, cx, cy, moved = self.held
        dx, dy = event.x_root - x0, event.y_root - y0
        if moved or abs(dx) + abs(dy) > self.px(5):
            self.held = (x0, y0, x, y, cx, cy, True)
            self.x, self.y = x + dx, y + dy
            self.move()

    def release(self, event) -> None:
        held, self.held = self.held, None
        if not held:
            return
        if held[-1]:
            left, top, width, height = self.screen()
            self.x = min(max(self.x, left), left + width - self.width)
            self.y = min(max(self.y, top), top + height - self.px(HEIGHT))
            self.save_place()
            self.draw()
            return
        for x0, y0, x1, y1, action in reversed(self.hits):
            if x0 <= held[4] < x1 and y0 <= held[5] < y1:
                return self.act(*action)

    def act(self, what: str, value: Optional[str] = None) -> None:
        if what == "quit":
            return self.root.quit()
        if what == "toggle":
            self.open, self.chosen, self.page = not self.open and bool(self.sessions), None, 0
        elif what == "pick":
            self.chosen = value
        elif what == "back":
            self.chosen = None
        elif what == "more":
            self.page += 1
        elif what == "shrink":
            self.small, self.open, self.greet_until = True, False, 0
        elif what == "grow":
            self.small, self.greet_until = False, time.monotonic() + GREETING
        self.draw()

    # Once a second.

    def tick(self) -> None:
        try:
            self.refresh()
        except Exception as exc:  # the next look may succeed
            print(f"bar: {type(exc).__name__}: {exc}", flush=True)
        self.root.after(1000, self.tick)

    def refresh(self) -> None:
        now = time.time()
        if take_show_request():
            self.small = False
            self.greet_until = time.monotonic() + GREETING
        found = self.source(now)
        runs.prune()
        self.sessions = visible(found, now)
        if any(s["status"] in ACTIVE for s in found):
            self.active_at = time.monotonic()
        elif self.idle_exit and time.monotonic() - self.active_at > self.idle_exit:
            runs.prune(runs.RETENTION - 5)
            return self.root.quit()
        if not self.held:
            self.draw()

    # Drawing. The whole canvas is redrawn: it is small.

    def fit(self, text: str, name: str, width: float) -> str:
        font = self.fonts[name]
        text = " ".join(text.split())
        if font.measure(text) <= width:
            return text
        while text and font.measure(text + "…") > width:
            text = text[:-1]
        return text.rstrip() + "…" if text else ""

    def text(self, x, y, text, color=TEXT, name="text", anchor="w") -> int:
        self.canvas.create_text(x, y, text=text, fill=color, font=self.fonts[name], anchor=anchor)
        return self.fonts[name].measure(text)

    def dot(self, x, y, color, hollow=False) -> None:
        r = self.px(4)
        self.canvas.create_oval(x - r, y - r, x + r, y + r, fill=BACK if hollow else color, outline=color)

    def button(self, right, y, label, action) -> int:
        w, h = self.fonts["small"].measure(label) + self.px(20), self.px(24)
        self.canvas.create_rectangle(right - w, y, right, y + h, fill=RAISED, outline=EDGE)
        self.text(right - w / 2, y + h / 2, label, name="small", anchor="center")
        self.hits.append((right - w, y, right, y + h, action))
        return right - w - self.px(8)

    def draw(self) -> None:
        current = pick(self.sessions, None)
        self.canvas.delete("all")
        self.hits = []
        self.width, self.height = self.px(WIDTH), self.px(HEIGHT)
        self.open = self.open and bool(current)
        if self.small or not current and time.monotonic() >= self.greet_until:
            self.draw_pill(current)
            return self.show()
        panel = 0
        if self.open and current:
            panel = self.draw_details(current, 0)
            self.above = self.y - panel >= self.screen()[1]
            if not self.above:
                self.canvas.delete("all")
                self.hits = []
                self.draw_details(current, self.px(HEIGHT))
            self.height += panel
        self.offset = panel if panel and self.above else 0
        if current:
            self.draw_bar(current, self.offset)
        else:
            self.text(self.px(14), self.px(HEIGHT) / 2, self.fit(WORDS[self.lang]["idle"], "text", self.px(WIDTH - 90)), SOFT)
            self.button(self.px(WIDTH - 8), self.px(8), WORDS[self.lang]["quit"], ("quit",))
        self.show()

    def show(self) -> None:
        self.canvas.create_rectangle(0, 0, self.width - 1, self.height - 1, outline=EDGE)
        self.move()
        if not self.shown:
            self.root.deiconify()
            self.root.attributes("-topmost", True)
            self.shown = True

    def move(self) -> None:
        self.root.geometry(f"{self.width}x{self.height}+{self.left()}+{self.y - self.offset}")

    def draw_pill(self, s: Optional[dict]) -> None:
        px, (text, tone) = self.px, pill(self.sessions, s, self.lang)
        self.offset = 0
        self.dot(px(16), px(HEIGHT - 3) / 2, tone)
        used = self.text(px(28), px(HEIGHT - 3) / 2, text, TEXT if s else SOFT, "bold" if s else "text")
        self.width = px(28) + used + px(14)
        if s:
            self.meter(0, self.width)
        self.hits.append((0, 0, self.width, self.height, ("grow",)))

    def meter(self, top: int, width: int) -> None:
        """One segment per task, so that parallel work reads at a glance."""
        many = is_many(self.sessions)
        items = [s for s in ordered(self.sessions) if s["status"] != "done"][:12] if many else [
            pick(self.sessions, None)]
        if not many and items[0]["percent"] is None:
            return
        gap, high = self.px(2) if len(items) > 1 else 0, top + self.px(HEIGHT)
        each = (width - gap * (len(items) - 1)) / len(items)
        for i, s in enumerate(items):
            x = i * (each + gap)
            self.canvas.create_rectangle(x, high - self.px(4), x + each, high, fill=TRACK, width=0)
            # A failed or silent task has no length to show: its color says it.
            part = 1 if s["status"] == "stopped" and many else (s["percent"] or 0) / 100
            self.canvas.create_rectangle(x, high - self.px(4), x + each * part, high, fill=TONE[s["status"]], width=0)

    def draw_summary(self, top: int) -> None:
        px, found = self.px, summary(self.sessions, self.lang)
        middle, right = top + px(HEIGHT - 3) / 2, px(WIDTH - 14)
        self.dot(px(18), middle, found["tone"])
        for text, color in ((found["failed"], TONE["stopped"]), (found["left"], TEXT)):
            if text:
                right -= self.text(right, middle, text, color, anchor="e") + px(14)
        left = px(32) + self.text(px(32), middle, found["count"], name="bold") + px(10)
        self.text(left, middle, self.fit(found["names"], "text", right - left), SOFT)
        self.meter(top, px(WIDTH))

    def draw_bar(self, s: dict, top: int) -> None:
        px, tone = self.px, TONE[s["status"]]
        self.hits.append((0, top, px(WIDTH), top + px(HEIGHT), ("toggle",)))
        if is_many(self.sessions):
            return self.draw_summary(top)
        middle, right = top + px(HEIGHT - 3) / 2, px(WIDTH - 14)
        self.dot(px(18), middle, tone)
        note, color = badge(self.sessions, s, self.lang)
        if note:
            right -= self.text(right, middle, note, color, anchor="e") + px(14)
        values = figures(s, self.lang)
        for i, value in reversed(list(enumerate(values))):
            right -= self.text(right, middle, value, TEXT if i else tone, "text" if i else "bold", "e") + px(14)
        left, step = px(32), step_text(s)
        if s.get("project"):  # the project first, then what it does
            step = s.get("phase") or (f"{s['title']}, {step}" if step else s["title"])
        wanted = self.fonts["bold"].measure(name(s))
        room = right - left
        share = room if not step or room < px(150) else min(wanted, room * 0.6)
        used = self.text(left, middle, self.fit(name(s), "bold", share), name="bold")
        left += used + px(10)
        if step and right - left > px(50):
            self.text(left, middle, self.fit(step, "text", right - left), SOFT)
        self.meter(top, px(WIDTH))

    def draw_details(self, current: dict, top: int) -> int:
        chosen = next((s for s in self.sessions if s["session_id"] == self.chosen), None)
        if len(self.sessions) > 1 and not chosen:
            return self.draw_list(top)
        return self.draw_panel(chosen or current, top)

    def draw_list(self, top: int) -> int:
        """One line per task: project, what it does, how far."""
        px, w = self.px, WORDS[self.lang]
        left, right, y = px(10), px(WIDTH - 10), top + px(12)
        edge = self.button(right, y, w["quit"], ("quit",))
        self.button(edge, y, w["shrink"], ("shrink",))
        self.text(left + px(6), y + px(12), w["tasks"], name="bold")
        y += px(34)
        items = ordered(self.sessions)
        pages = -(-len(items) // ROWS)
        first = self.page % pages * ROWS
        column = min(px(150), max(self.fonts["bold"].measure(name(s)) for s in items))
        for s in items[first:first + ROWS]:
            box = (left, y, right, y + px(30))
            self.canvas.create_rectangle(*box, fill=RAISED, outline=RAISED)
            middle, edge = y + px(15), right - px(10)
            self.dot(left + px(14), middle, TONE[s["status"]])
            values = figures(s, self.lang)
            for i, value in reversed(list(enumerate(values))):
                edge -= self.text(edge, middle, value, TONE[s["status"]] if i == 0 else TEXT, anchor="e") + px(12)
            x = left + px(28)
            self.text(x, middle, self.fit(name(s), "bold", min(column, edge - x)), name="bold")
            x += column + px(12)
            if s.get("project") and edge - x > px(40):
                self.text(x, middle, self.fit(s.get("phase") or s["title"], "text", edge - x), SOFT)
            self.hits.append((*box, ("pick", s["session_id"])))
            y += px(33)
        rest = len(items) - ROWS
        if rest > 0:
            self.text(left + px(28), y + px(12), w["more"].format(n=rest), SOFT)
            self.hits.append((left, y, right, y + px(24), ("more",)))
            y += px(26)
        return y - top + px(6)

    def draw_panel(self, s: dict, top: int) -> int:
        """Draws from `top` and returns the height used."""
        px, w, lang = self.px, WORDS[self.lang], self.lang
        left, right, y = px(16), px(WIDTH - 16), top + px(14)
        edge = self.button(right, y, w["quit"], ("quit",))
        edge = self.button(edge, y, w["shrink"], ("shrink",))
        if len(self.sessions) > 1:
            edge = self.button(edge, y, w["back"], ("back",))
        self.text(left, y + px(12), self.fit(name(s), "bold", edge - left), name="bold")
        y += px(36)
        if s.get("project"):
            self.text(left, y, self.fit(s["title"], "text", right - left), SOFT)
            y += px(22)
        # The reason of a failure exists only in the engine's own sentence.
        note = s["detail_text"] if s["status"] == "stopped" and s["detail_text"] else w[s["status"]]
        self.text(left, y, self.fit(note, "text", right - left), TONE[s["status"]])
        y += px(24)
        x = left
        for label, value in facts(s, lang):
            wide = max(self.text(x, y, label, SOFT, "small"), self.text(x, y + px(18), value, name="bold"))
            x += wide + px(24)
        y += px(46)
        limit = 8
        first = max(0, min((s["current_step_index"] or 0) - 3, len(s["steps"]) - limit))
        for step in s["steps"][first:first + limit]:
            color = {"pending": SOFT, "running": TONE["running"], "done": TONE["done"]}.get(step["state"], TONE["stopped"])
            state = w[{"running": "step", "done": "ok"}.get(step["state"], step["state"])]
            self.dot(left + px(4), y, color, hollow=step["state"] == "pending")
            width = self.text(right, y, state, SOFT if step["state"] != "failed" else color, "small", "e")
            font = "bold" if step["state"] == "running" else "text"
            self.text(left + px(18), y, self.fit(step["label"], font, right - left - width - px(30)), name=font)
            y += px(24)
        return y - top + px(6)


# --- its process ---------------------------------------------------------

def _lock_path():
    return runtime.data_dir() / "bar.lock"


def running() -> bool:
    try:
        fd = os.open(_lock_path(), os.O_RDWR | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return False
    try:
        return not runtime._try_lock(fd)
    finally:
        os.close(fd)


def take_show_request() -> bool:
    try:
        os.unlink(runtime.data_dir() / "bar.show")
        return True
    except OSError:
        return False


def check_toolkit() -> None:
    try:
        import tkinter  # noqa: F401
    except ImportError:
        raise TaskEtaError("this Python has no tkinter, which the bar needs. On Windows, reinstall Python with "
                           "\"tcl/tk\" checked; on Linux, install python3-tk") from None


def start(lang: Optional[str] = None, wait: bool = True) -> str:
    """Open the bar in a process of its own, or bring back the one that is open."""
    check_toolkit()
    if running():
        if not wait:
            return "the bar is already open"  # `run --bar` leaves it as it is, pill or not
        with contextlib.suppress(OSError):
            os.close(os.open(runtime.data_dir() / "bar.show", os.O_CREAT | os.O_WRONLY, 0o600))
        return "the bar is already open"
    child = runtime.launch(["bar", "--foreground", *(["--lang", lang] if lang else [])])
    deadline = time.monotonic() + 10
    while wait and not running():
        if child.poll() is not None or time.monotonic() > deadline:
            raise TaskEtaError("the bar did not open: run `claude-task-eta bar --foreground` to see why")
        time.sleep(0.05)
    return "the bar is open: drag it where you like, click it for details"


def _windows_look(root) -> None:
    """Never take the keyboard from the app underneath, no taskbar entry, round corners."""
    import ctypes

    user32 = ctypes.windll.user32
    user32.GetParent.restype = ctypes.c_void_p
    user32.GetParent.argtypes = [ctypes.c_void_p]
    user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
    root.update_idletasks()
    window = user32.GetParent(root.winfo_id())
    no_activate, tool_window = 0x08000000, 0x00000080
    user32.SetWindowLongW(window, -20, user32.GetWindowLongW(window, -20) | no_activate | tool_window)
    corner = ctypes.c_int(2)
    ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(window), 33, ctypes.byref(corner), 4)


def make_root():
    import tkinter as tk

    if os.name == "nt":
        import ctypes

        with contextlib.suppress(OSError, AttributeError):  # sharp text on scaled screens
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
    try:
        root = tk.Tk(className="claude-task-eta")
    except tk.TclError as exc:
        raise TaskEtaError(f"no window can be opened here: {exc}") from None
    root.withdraw()
    root.title("claude-task-eta")
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    if os.name == "nt":
        with contextlib.suppress(Exception):  # looks only
            _windows_look(root)
    return root


def run(lang: Optional[str], idle_exit: float) -> int:
    check_toolkit()
    runtime._ensure_dir()
    fd = os.open(_lock_path(), os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        deadline = time.monotonic() + 1  # another command may hold it for an instant, only to look
        while not runtime._try_lock(fd):
            if time.monotonic() > deadline:
                raise TaskEtaError("the bar is already open")
            time.sleep(0.05)
        take_show_request()
        root = make_root()
        signal.signal(signal.SIGINT, lambda *_: root.quit())
        bar = Bar(root, lang or detect(), idle_exit)
        bar.tick()
        root.mainloop()
        root.destroy()
    finally:
        os.close(fd)
    return 0
