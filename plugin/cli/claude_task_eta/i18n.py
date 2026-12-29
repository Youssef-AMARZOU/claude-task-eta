"""Interface strings, shared by the terminal and web views."""
from __future__ import annotations

import os
import time

STRINGS = {
    "en": {
        "waiting_title": "No background task yet",
        "waiting": "Start a download or a render in Claude Code and it will appear here.",
        "untitled": "Background task",
        "left": "{t} left", "under_minute": "Less than a minute left", "ends": "Ends around {t}",
        "running": "In progress", "active": "Running",
        "active_msg": "This command does not report its progress. Last output {t} ago.",
        "dip": "Slower than usual", "dip_msg": "Time left will return once the speed settles.", "so_far": "{p}% done",
        "complete": "100% reached", "complete_msg": "The command has gone quiet without confirming that it ended.",
        "ready": "Ready to start", "between": "Waiting for this step’s command",
        "several": "Several sessions are active", "several_msg": "Restart with --session and one of: {s}",
        "stalled": "No progress for {t}", "stalled_msg": "It may resume by itself. If this lasts, ask Claude to check.",
        "finishing": "Finishing up", "finishing_msg": "100% reached, waiting for the command to end.",
        "done": "Finished", "step_done": "Step finished", "step_done_msg": "Waiting for the next step to start.",
        "failed": "Failed", "failed_msg": "The command ended with code {c}. Ask Claude to look at it.",
        "failed_plain": "The task reported a failure. Ask Claude to look at it.",
        "run_failed": "The command ended with code {c}.", "run_stalled": "It may resume by itself.",
        "interrupted": "Interrupted before the end (interrupted).",
        "killed": "Stopped", "killed_msg": "The command was stopped before it ended.",
        "estimating": "Estimating time left", "elapsed": "Elapsed", "details": "Details", "hide": "Hide", "step": "Step {n} of {m}",
        "speed": "Average speed", "transferred": "Transferred",
        "rendered": "Rendered", "items": "Items", "also": "Also running",
        "mini": "Mini window", "restore": "Full view", "notify": "Notify me when finished",
        "notify_on": "You will be notified", "notify_blocked": "Notifications are blocked in this browser",
        "offline": "Dashboard stopped. Run claude-task-eta --web again.",
    },
    "fr": {
        "waiting_title": "Aucune tâche de fond pour l’instant",
        "waiting": "Lancez un téléchargement ou un rendu dans Claude Code : il apparaîtra ici.",
        "untitled": "Tâche de fond",
        "left": "Encore {t}", "under_minute": "Moins d’une minute", "ends": "Fin vers {t}",
        "running": "En cours", "active": "En cours",
        "active_msg": "Cette commande n’indique pas sa progression. Dernière sortie il y a {t}.",
        "dip": "Débit réduit", "dip_msg": "Le temps restant reviendra quand le débit sera stable.", "so_far": "{p} % effectués",
        "complete": "100 % atteints", "complete_msg": "La commande est silencieuse, sans avoir confirmé sa fin.",
        "ready": "Prêt à démarrer", "between": "En attente de la commande de cette étape",
        "several": "Plusieurs sessions sont actives", "several_msg": "Relancez avec --session et l’un de ces identifiants : {s}",
        "stalled": "Aucune progression depuis {t}", "stalled_msg": "La reprise peut être automatique. Si cela dure, demandez à Claude de vérifier.",
        "finishing": "Finalisation", "finishing_msg": "100 % atteints, en attente de la fin de la commande.",
        "done": "Terminé", "step_done": "Étape terminée", "step_done_msg": "En attente de l’étape suivante.",
        "failed": "Échec", "failed_msg": "La commande s’est arrêtée avec le code {c}. Demandez à Claude de regarder.",
        "failed_plain": "La tâche a signalé un échec. Demandez à Claude de regarder.",
        "run_failed": "La commande s’est arrêtée avec le code {c}.", "run_stalled": "La reprise peut être automatique.",
        "interrupted": "Interrompue avant la fin (interrupted).",
        "killed": "Arrêtée", "killed_msg": "La commande a été arrêtée avant la fin.",
        "estimating": "Estimation du temps restant", "elapsed": "Temps écoulé", "details": "Détails", "hide": "Masquer", "step": "Étape {n} sur {m}",
        "speed": "Débit moyen", "transferred": "Transféré",
        "rendered": "Rendu", "items": "Éléments", "also": "Aussi en cours",
        "mini": "Mini-fenêtre", "restore": "Vue complète", "notify": "Me prévenir à la fin",
        "notify_on": "Vous serez prévenu", "notify_blocked": "Notifications bloquées par ce navigateur",
        "offline": "Tableau de bord arrêté. Relancez claude-task-eta --web.",
    },
}


def detect() -> str:
    """English unless asked otherwise, whatever the system speaks."""
    return "fr" if os.environ.get("CLAUDE_TASK_ETA_LANG", "").lower().startswith("fr") else "en"


def duration(seconds: float) -> str:
    s = int(seconds)
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min"
    if s < 172800:
        return f"{s // 3600} h {s % 3600 // 60:02d}"
    return f"{s // 86400} d"


def remaining(seconds: float) -> str:
    """An estimate, so rounded to the nearest minute: 110 s reads as 2 min."""
    return duration(int(seconds / 60 + 0.5) * 60)


def describe(snap: dict, lang: str) -> dict:
    """Decide the wording once, so both views always say the same thing."""
    t = STRINGS[lang]
    task, pipe = snap["task"], snap["pipeline"]
    text = {"tone": "idle", "headline": t["waiting_title"], "note": t["waiting"],
            "title": "claude-task-eta", "badge": ""}
    if snap["candidates"]:
        return {**text, "headline": t["several"], "note": t["several_msg"].format(s=", ".join(snap["candidates"]))}
    if not task and not pipe:
        return text
    task = task or {"state": None, "label": "", "tool": None}
    state, tone, note, badge = task["state"], "run", "", ""
    run = pipe and pipe["run"]
    if run and run["interrupted"]:
        tone, headline, note = "stopped", t["killed"], t["interrupted"]
    elif run and pipe["status"] == "failed":
        tone, headline = "fail", t["failed"]
        note = ". ".join(x.rstrip(".") for x in (pipe["message"], t["run_failed"].format(c=run["exit_code"])) if x) + "."
    elif pipe and pipe["status"] == "failed" or state == "failed" and not (pipe and pipe["status"] == "done"):
        tone, headline = "fail", t["failed"]
        note = (pipe and pipe["message"]) or (
            t["failed_msg"].format(c=task["exit_code"]) if state == "failed" else t["failed_plain"])
    elif pipe and pipe["status"] == "done":
        tone, headline, note = "done", t["done"], pipe["message"]
    elif state is None:
        started = any(s["status"] != "pending" for s in pipe["steps"])
        tone, headline = "idle", t["between"] if started else t["ready"]
    elif state == "killed":
        tone, headline, note = "stopped", t["killed"], t["killed_msg"]
    elif state in ("done", "complete"):
        tone, headline = "done", t[state]
        note = t["complete_msg"] if state == "complete" else ""
        if pipe and state == "done":
            headline, note = t["step_done"], t["step_done_msg"]
    elif state == "stalled":
        tone, headline, note = "warn", t["stalled"].format(t=duration(task["idle"])), t["run_stalled" if run else "stalled_msg"]
    elif state == "dip":
        # The badge carries the news; the headline stays on what is achieved.
        tone, badge, note = "dip", t["dip"], t["dip_msg"]
        headline = t["running"] if task["pct"] is None else t["so_far"].format(p=int(task["pct"]))
    elif state == "finishing":
        headline, note = t["finishing"], t["finishing_msg"]
    elif state == "active":
        headline, note = t["active"], t["active_msg"].format(t=duration(task["idle"]))
    elif task["eta"] is None:
        headline = t["estimating"] if task["pct"] is not None else t["running"]
    else:
        headline = t["under_minute"] if task["eta"] < 60 else t["left"].format(t=remaining(task["eta"]))
        note = t["ends"].format(t=time.strftime("%H:%M", time.localtime(snap["now"] + task["eta"])))
    title = (pipe and pipe["title"]) or task["label"] or task["tool"] or t["untitled"]
    return {"tone": tone, "headline": headline, "note": note, "title": title, "badge": badge}


def amount(value, unit: str) -> str:
    if value is None:
        return "?"
    if unit == "B":
        for suffix in ("B", "KiB", "MiB", "GiB"):
            if value < 1024 or suffix == "GiB":
                return f"{value:.0f} {suffix}" if suffix in ("B", "KiB") else f"{value:.1f} {suffix}"
            value /= 1024
    if unit == "x":
        return f"{int(value) // 60}:{int(value) % 60:02d}"
    return f"{value:g}"


def figures(task: dict, lang: str) -> list:
    """(label, value) pairs worth showing for this task."""
    t, out = STRINGS[lang], []
    if not task or not task["unit"] or task["unit"] == "%":
        return out
    unit = task["unit"]
    if task["done"] is not None:
        text = amount(task["done"], unit)
        if task["total"]:
            text += " / " + amount(task["total"], unit)
        out.append((t[{"B": "transferred", "x": "rendered"}.get(unit, "items")], text))
    if task["speed"] is not None and task["state"] not in ("done", "failed", "killed", "complete"):
        speed = {"B": amount(task["speed"], "B") + "/s", "x": f"{task['speed']:.2g}×"}.get(
            unit, f"{task['speed']:.3g}/s")
        out.append((t["speed"], speed))
    return out


def view(snap: dict, lang: str) -> dict:
    return {**snap, "text": describe(snap, lang), "figures": figures(snap["task"], lang)}


_INSTALL = {
    "en": {"find": "Looking for packages", "found": "{n} found", "download": "Downloading {name}",
           "downloads": "Downloading {n} package{s}", "build": "Building {name}", "install": "Installing {n} package{s}",
           "installing": "Installing", "left": "{t} left", "got": "{n} downloaded", "unpacked": "{w} unpacked", "units": ("kB", "MB", "GB")},
    "fr": {"find": "Recherche des paquets", "found": "{n} trouvé{s}", "download": "Téléchargement de {name}",
           "downloads": "Téléchargement de {n} paquet{s}", "build": "Compilation de {name}",
           "install": "Installation de {n} paquet{s}", "installing": "Installation", "left": "reste {t}",
           "got": "{n} téléchargé{s}", "unpacked": "{w} décompressés", "units": ("ko", "Mo", "Go")},
}


def weight(value: float, lang: str, unit: bool = True) -> str:
    """Decimal units, as installers print them."""
    k, m, g = _INSTALL[lang]["units"]
    for limit, factor, name, form in ((1e6, 1e3, k, ".0f"), (1e9, 1e6, m, ".1f"), (float("inf"), 1e9, g, ".2f")):
        if value < limit:
            text = f"{value / factor:{form}}"
            return (text.replace(".", ",") if lang == "fr" else text) + (f"\u00a0{name}" if unit else "")
    return ""


def install_text(task: dict, lang: str) -> dict:
    """What an install is doing, in words: its phase, its figures, its files."""
    t, got = _INSTALL[lang], task["install"]
    phase, facts = got["phase"], []
    if phase == "download":
        one = (got["tool"] == "pip" or got["unpacked"]) and got["current"]
        title = t["download"].format(name=got["current"]) if one else t["downloads"].format(n=got["wanted"], s="s" if (got["wanted"] or 0) > 1 else "")
        if one and task["done"] is not None:
            total = task["total"]
            facts.append(f"{weight(task['done'], lang)} / {weight(total, lang)}" if total else weight(task["done"], lang))
            if task["speed"]:
                facts.append(weight(task["speed"], lang) + "/s")
            if task["eta"] is not None:
                eta = task["eta"]
                facts.append(t["left"].format(t=f"{max(1, round(eta))} s" if eta < 60 else remaining(eta)))
        if got["unpacked"]:
            facts.append(t["unpacked"].format(w=weight(got["unpacked"], lang)))
    elif phase == "build":
        title = t["build"].format(name=got["building"])
    elif phase == "install":
        title = t["install"].format(n=got["count"], s="s" if (got["count"] or 0) > 1 else "") if got["count"] else t["installing"]
    else:
        title = t["find"]
        if got["found"]:
            facts.append(t["found"].format(n=got["found"], s="s" if got["found"] > 1 else ""))
    if got["over"]:
        done = t["got"].format(n=got["over"], s="s" if got["over"] > 1 else "")
        facts.append(f"{done} ({weight(got['bytes'], lang)})" if got["bytes"] and phase != "download" else done)
    return {
        "phase": title, "facts": facts,
        "files": [{"name": f["name"], "size": weight(f["size"] or f["done"], lang), "over": f["over"]}
                  for f in got["files"]],
    }


def strip(snap: dict, lang: str) -> dict:
    """The small, ready-to-draw view the Claude Code mod shows."""
    t, text = STRINGS[lang], describe(snap, lang)
    task, pipe = snap["task"], snap["pipeline"]
    rows = [list(row) for row in figures(task, lang)]
    step, steps = "", pipe["steps"] if pipe else []
    if pipe:
        rows.append([t["elapsed"], duration(pipe["elapsed"])])
        for number, item in enumerate(steps, 1):
            if item["status"] in ("running", "failed"):
                step = t["step"].format(n=number, m=len(steps)) + ": " + item["label"]
    over = pipe and pipe["status"] == "done"
    pct = 100 if over else int(task["pct"]) if task and task["pct"] is not None else None
    return {
        # Without steps or a percentage there is nothing worth a bar.
        "visible": bool(pipe or task and (task["tool"] or task["install"])),
        "tone": text["tone"], "title": text["title"], "step": step, "pct": pct,
        "headline": text["headline"], "badge": text["badge"], "note": text["note"],
        "steps": steps, "rows": rows,
        "others": [{"label": o["label"] or o["tool"], "pct": None if o["pct"] is None else int(o["pct"])}
                   for o in snap["others"]],
        "install": install_text(task, lang) if task and task["install"] and task["exit_code"] is None else None,
        "words": {"details": t["details"], "hide": t["hide"], "also": t["also"]},
    }
