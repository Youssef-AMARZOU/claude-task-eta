"""Terminal dashboard."""
from __future__ import annotations

import sys
import time

from rich.console import Console, Group
from rich.live import Live
from rich.panel import Panel
from rich.text import Text

from .i18n import STRINGS, view
from .monitor import Monitor

CYAN, INDIGO = (0x22, 0xD3, 0xEE), (0x63, 0x66, 0xF1)
TONES = {"run": "#22d3ee", "dip": "default", "warn": "#fbbf24", "done": "#34d399", "fail": "#fb7185", "idle": "#94a3b8", "stopped": "#94a3b8"}
BLOCKS = "▁▂▃▄▅▆▇█"


def bar(pct: float, width: int, tone: str) -> Text:
    filled = round(width * pct / 100)
    out = Text()
    for i in range(filled):
        color = TONES[tone]
        if tone == "run":
            k = i / max(1, width - 1)
            color = "#%02x%02x%02x" % tuple(round(a + (b - a) * k) for a, b in zip(CYAN, INDIGO))
        out.append("━", color)
    return out.append("━" * (width - filled), "#475569")


def sparkline(values: list, width: int) -> Text:
    values = values[-width:]
    top = max(values) or 1
    return Text("".join(BLOCKS[min(7, int(8 * v / top))] for v in values), "#6366f1")


def pipeline(steps: list, tone: str) -> Text:
    out = Text()
    for i, step in enumerate(steps):
        mark, style = {"done": ("✓", TONES["done"]), "failed": ("✗", "bold " + TONES["fail"]),
                       "pending": ("○", "#7c8ba1"), "running": ("●", "bold " + TONES[tone])}[step["status"]]
        if step["status"] == "running" and tone == "done":
            mark = "✓"
        elif step["status"] == "running" and tone in ("fail", "stopped"):
            mark = {"fail": "✗", "stopped": "■"}[tone]
        if i:
            out.append("  ─  ", "#475569")
        out.append(f"{mark} {step['label']}", style)
    return out


def render(v: dict, lang: str, width: int) -> Panel:
    text, task, pipe = v["text"], v["task"], v["pipeline"]
    inner = max(20, min(width, 90) - 6)
    tone = text["tone"]
    rows = []
    if pipe:
        rows += [pipeline(pipe["steps"], tone), Text()]
    head = Text(text["headline"], "bold " + TONES[tone])
    if text["badge"]:
        head.append("  ").append(f" {text['badge']} ", "bold #1c1917 on #fbbf24")
    rows.append(head)
    if text["note"]:
        rows.append(Text(text["note"], "#94a3b8"))
    if task and task["pct"] is not None:
        line = bar(task["pct"], inner - 6, "run" if tone == "dip" else tone)
        rows += [Text(), line.append(f" {task['pct']:>4.0f}%", "bold")]
    if v["figures"]:
        rows.append(Text("   ".join(f"{k} {val}" for k, val in v["figures"]), "default"))
    if task and len(task["spark"]) > 2 and tone in ("run", "dip", "warn"):
        rows += [Text(), sparkline(task["spark"], inner)]
    if v["others"]:
        rows += [Text(), Text(STRINGS[lang]["also"], "#94a3b8")]
        for o in v["others"]:
            pct = f"{o['pct']:.0f}%" if o["pct"] is not None else "…"
            rows.append(Text(f"{pct:>5}  {o['label'] or o['tool']}", no_wrap=True, overflow="ellipsis"))
    # Text objects, never markup: log content must not be able to style itself.
    return Panel(Group(*rows), title=Text(text["title"], "bold"), title_align="left",
                 border_style="#475569", padding=(1, 2), width=min(width, 90))


def run(monitor: Monitor, lang: str) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    console = Console()
    previous = None
    with Live(console=console, screen=True, auto_refresh=False) as live:
        while True:
            v = view(monitor.poll(), lang)
            tone = v["text"]["tone"]
            if previous in ("run", "dip", "warn") and tone in ("done", "fail", "stopped"):
                console.bell()
            previous = tone
            live.update(render(v, lang, console.width), refresh=True)
            time.sleep(1)
