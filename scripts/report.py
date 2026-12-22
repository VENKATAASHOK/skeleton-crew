#!/usr/bin/env python3
"""Write a crew run's report: .crew/runs/<id>/report.html.

One self-contained page built from the run state and the guard log: what was asked, each
task with the output of its checks, the review rounds, who held and edited what, every
call the hook denied during the run, and the timeline.

  report.py [--project DIR] [--run ID]

What the page can and cannot show: check results and denials are recorded by the plugin.
"Files edited" lists edits made with the file tools; files a shell command wrote are not
attributed to a member. "Uncommitted changes" is the working tree when the page was written.

Python 3.9+, standard library only.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crewlib  # noqa: E402

LOG_LINE = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d) (DENY|EDIT) (.*)$")
DENY_FIELDS = re.compile(r"^rule=(\S+) agent=(\S+)(?: role=(\S+))?(?: agent_id=(\S+))? tool=(\S+) reason=(.*)$")
EDIT_FIELDS = re.compile(r"^run=(\S+) agent=(\S+) role=(\S+) agent_id=(\S+) tool=(\S+) path=(.*)$")

CSS = """
:root{--bg:#f6f7f9;--fg:#141a26;--fg2:#4a5265;--line:#d6dae2;--card:#fff;--accent:#1f4fd6;--gate:#b86a00;--ok:#1a7f4b;--bad:#b3261e;--mono:ui-monospace,Menlo,monospace}
@media(prefers-color-scheme:dark){:root{--bg:#11151d;--fg:#e8ebf1;--fg2:#aeb5c4;--line:#2d3443;--card:#181d27;--accent:#7aa0ff;--gate:#f0a84a;--ok:#5fcf95;--bad:#ff8a80}}
body{margin:0;padding:32px 16px 64px;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,sans-serif}
.wrap{max-width:960px;margin:0 auto}h1{font-size:1.7rem;margin:0 0 4px}h2{font-size:1.1rem;margin:28px 0 10px;text-transform:uppercase;letter-spacing:.06em;color:var(--fg2)}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:10px}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:14px 16px;min-width:0;margin-bottom:10px}
.tile .v{font-size:1.5rem;font-weight:600}.tile .k{color:var(--fg2);font-size:.85rem}
.n{font-family:var(--mono);font-weight:600}.muted{color:var(--fg2)}
.ok{color:var(--ok)}.bad{color:var(--bad)}.warn{color:var(--gate)}
.tag{display:inline-block;border:1px solid currentColor;border-radius:999px;padding:0 8px;font-size:.8rem;margin-left:6px;white-space:nowrap}
code{font-family:var(--mono);font-size:.85em;background:var(--line);padding:1px 5px;border-radius:3px;word-break:break-all}
pre{font-family:var(--mono);font-size:.8rem;background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:10px;overflow-x:auto;white-space:pre-wrap;word-break:break-word;margin:6px 0 0}
ul{margin:4px 0 0;padding-left:18px}li{margin:2px 0}details{margin-top:6px}summary{cursor:pointer}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:.9rem}th,td{text-align:left;vertical-align:top;padding:6px 10px 6px 0;border-bottom:1px solid var(--line)}
th{color:var(--fg2);font-weight:500}td code{word-break:normal;white-space:nowrap}td.t{font-family:var(--mono);white-space:nowrap;color:var(--fg2)}
"""


def e(value: Any) -> str:
    return html.escape(str(value if value is not None else ""))


def read_log(project: str, run: Dict[str, Any]) -> Dict[str, List[Dict[str, str]]]:
    """Denials inside the run's time window, and the edits logged for this run."""
    out: Dict[str, List[Dict[str, str]]] = {"denials": [], "edits": []}
    start = run.get("created", "")
    end = run.get("closed_at") or time.strftime("%Y-%m-%dT%H:%M:%S")
    try:
        with open(os.path.join(project, crewlib.LOG_REL), "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                m = LOG_LINE.match(line.rstrip("\n"))
                if not m:
                    continue
                at, kind, rest = m.groups()
                if kind == "DENY" and start <= at <= end:
                    d = DENY_FIELDS.match(rest)
                    if d:
                        out["denials"].append({"at": at, "rule": d.group(1), "agent": d.group(2), "role": d.group(3) or "", "agent_id": d.group(4) or "",
                                               "tool": d.group(5), "reason": d.group(6)})
                elif kind == "EDIT":
                    d = EDIT_FIELDS.match(rest)
                    if d and d.group(1) == run.get("id"):
                        out["edits"].append({"at": at, "agent": d.group(2), "role": d.group(3), "agent_id": d.group(4), "tool": d.group(5), "path": d.group(6)})
    except OSError:
        pass
    return out


def working_tree(project: str) -> Optional[List[str]]:
    """Uncommitted paths, or None when this is not a git checkout or git cannot be run."""
    try:
        proc = subprocess.run(["git", "-C", project, "status", "--porcelain", "--untracked-files=all"], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    paths = []
    for line in proc.stdout.splitlines():
        path = line[3:].split(" -> ")[-1].strip().strip('"')
        if path and not path.startswith(".crew/"):
            paths.append(f"{line[:2].strip() or '?'} {path}")
    return paths


def owner_of(path: str, roster: Dict[str, Any]) -> str:
    if roster.get("test_paths") and crewlib.any_match(roster["test_paths"], path):
        return "tests"
    for name, role in roster.get("roles", {}).items():
        if name not in ("tester", "reviewer") and role.get("owns") and crewlib.any_match(role["owns"], path):
            return name
    return ""


def task_status(task: Dict[str, Any]) -> str:
    if task["state"] == "done":
        if task["role"] == "reviewer":
            return "<span class='tag ok'>approved</span>"
        if task.get("verified") == "passed":
            return "<span class='tag ok'>done, checks passed</span>"
        return "<span class='tag warn'>done, unverified: no checks</span>"
    if task["state"] == "claimed":
        return f"<span class='tag bad'>not finished, held by {e(task.get('owner_name'))}</span>"
    return "<span class='tag bad'>not done</span>"


def render(run: Dict[str, Any], roster: Dict[str, Any], log: Dict[str, List[Dict[str, str]]], tree: Optional[List[str]], project_name: str = "") -> str:
    import crew  # for the one-line review status
    tasks = list(run.get("tasks", {}).values())
    done = [t for t in tasks if t["state"] == "done"]
    verified = [t for t in done if t.get("verified") == "passed"]
    unverified = [t for t in done if t.get("verified") != "passed" and t["role"] != "reviewer"]
    denials, edits = log["denials"], log["edits"]
    review = crew.review_status(run)
    p: List[str] = [f"<!doctype html><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
                    f"<title>Crew run {e(run.get('id'))}</title><style>{CSS}</style><div class='wrap'>"]
    state = run.get("state", "?")
    p.append(f"<h1>{e(run.get('request'))}</h1><p class='muted'>Skeleton Crew run <code>{e(run.get('id'))}</code>"
             + (f" in {e(project_name)}" if project_name else "")
             + f" · {e(state)} · members ran as {'agent-team teammates' if run.get('mode') == 'team' else 'subagents'}"
             f" · started {e(run.get('created', '').replace('T', ' '))}"
             + (f" · closed {e(run['closed_at'].replace('T', ' '))}" if run.get("closed_at") else " · still open when this was written") + "</p>")

    review_class = "ok" if review.startswith("review approved") else "warn"
    review_text = review[7:] if review.startswith("review ") else review
    tiles = [(f"{len(done)} / {len(tasks)}", "tasks done", "ok" if tasks and len(done) == len(tasks) else "bad"),
             (f"{len(verified)}", "done with checks passed", "ok" if verified else "muted"),
             (f"{len(unverified)}", "done without any check", "warn" if unverified else "muted"),
             (f"{len(denials)}", "calls the hook denied", "warn" if denials else "muted")]
    p.append("<div class='grid'>" + "".join(f"<div class='card tile'><div class='v {c}'>{e(v)}</div><div class='k'>{e(k)}</div></div>" for v, k, c in tiles) + "</div>")
    p.append(f"<div class='card'><span class='n'>Review</span> <span class='{review_class}'>{e(review_text)}</span>"
             + (f"<div class='muted'>Plan approved {e(run['approved_at'].replace('T', ' '))}</div>" if run.get("approved_at") else "<div class='bad'>The plan was never approved, so no member could change files.</div>")
             + "</div>")
    if run.get("brief"):
        p.append(f"<h2>Brief</h2><div class='card'>{e(run['brief'])}</div>")

    p.append("<h2>Tasks</h2>")
    if not tasks:
        p.append("<div class='card muted'>No tasks were planned.</div>")
    for task in tasks:
        p.append(f"<div class='card'><div><span class='n'>{e(task['id'])}</span> {e(task['title'])} <span class='muted'>· {e(task['role'])}"
                 + (f" · {e(task.get('owner_name'))}" if task.get("owner_name") else "") + f"</span>{task_status(task)}</div>")
        if task.get("files"):
            p.append("<div class='muted'>files: " + " ".join(f"<code>{e(f)}</code>" for f in task["files"]) + "</div>")
        if task.get("depends_on"):
            p.append(f"<div class='muted'>after: {e(', '.join(task['depends_on']))}</div>")
        if task.get("done_when"):
            p.append(f"<div class='muted'>done when: {e(task['done_when'])}</div>")
        if task.get("report"):
            p.append(f"<div>{'Findings' if task['role'] == 'reviewer' else 'Member report'}: {e(task['report'])}</div>")
        if task.get("attempts"):
            p.append(f"<div class='warn'>Checks failed {e(task['attempts'])} time{'s' if task['attempts'] != 1 else ''} before the result below.</div>")
        for result in task.get("results", []):
            word = {"pass": "<span class='ok'>passed</span>", "fail": f"<span class='bad'>failed (exit {e(result.get('exit'))})</span>",
                    "timeout": "<span class='bad'>timed out</span>"}.get(result.get("status"), e(result.get("status")))
            out = (result.get("output") or "").strip()
            body = f"<pre>{e(out)}</pre>" if out else "<div class='muted'>no output</div>"
            p.append(f"<details{' open' if result.get('status') != 'pass' else ''}><summary><code>{e(result.get('command'))}</code> {word} "
                     f"<span class='muted'>{e(result.get('seconds'))}s</span></summary>{body}</details>")
        if task["state"] == "done" and task["role"] != "reviewer" and not task.get("results"):
            p.append("<div class='warn'>No check command is defined for this task or its role, so nothing verified it.</div>")
        p.append("</div>")

    rounds = run.get("reviews", [])
    if rounds:
        p.append("<h2>Review rounds</h2>")
        for r in rounds:
            verdict = "<span class='tag ok'>approved</span>" if r["verdict"] == "approve" else "<span class='tag warn'>changes requested</span>"
            p.append(f"<div class='card'><div><span class='n'>Round {e(r['round'])}</span> <span class='muted'>{e(r['by'])} · {e(r['at'][11:])}</span>{verdict}</div><div>{e(r['report'])}</div></div>")

    p.append("<h2>Denied by the hook</h2>")
    if denials:
        names = {agent_id: m.get("name") for agent_id, m in run.get("members", {}).items()}
        rows = "".join(f"<tr><td class='t'>{e(d['at'][11:])}</td><td>{e(names.get(d['agent_id']) or d['agent'])}" + (f" <span class='muted'>({e(d['role'])})</span>" if d["role"] not in ("", "None") else "")
                       + f"</td><td><code>{e(d['rule'])}</code></td><td>{e(d['tool'])}</td><td>{e(d['reason'])}</td></tr>" for d in denials)
        p.append(f"<div class='card scroll'><table><tr><th>time</th><th>who</th><th>rule</th><th>tool</th><th>why</th></tr>{rows}</table>"
                 "<div class='muted'>Every denial logged between the run's start and its close, including calls from the lead's session.</div></div>")
    else:
        p.append("<div class='card muted'>Nothing was denied during this run.</div>")

    members = run.get("members", {})
    p.append("<h2>Members</h2>")
    if not members:
        p.append("<div class='card muted'>No crew member took part.</div>")
    for agent_id, member in members.items():
        held = [t["id"] for t in tasks if t.get("owner") == agent_id]
        mine: List[str] = []
        for edit in edits:
            if edit["agent_id"] == agent_id and edit["path"] not in mine:
                mine.append(edit["path"])
        blocked = sum(1 for d in denials if d["agent_id"] == agent_id)
        p.append(f"<div class='card'><div><span class='n'>{e(member.get('name'))}</span> <span class='muted'>· {e(member.get('role'))} · first seen {e(str(member.get('first_seen', ''))[11:])}</span></div>"
                 f"<div class='muted'>tasks: {e(', '.join(held) or 'none held at the end')} · denied calls: {blocked}"
                 + (f" · sent back for: {e(', '.join(member['sent_back']))}" if member.get("sent_back") else "") + "</div>"
                 + ("<div class='muted'>files edited with the file tools:</div><ul>" + "".join(f"<li><code>{e(f)}</code></li>" for f in mine) + "</ul>" if mine else "<div class='muted'>no file-tool edits recorded</div>")
                 + "</div>")

    p.append("<h2>Uncommitted changes</h2>")
    if tree is None:
        p.append("<div class='card muted'>Not available: git could not be read here.</div>")
    elif not tree:
        p.append("<div class='card muted'>The working tree had no uncommitted changes when this was written.</div>")
    else:
        rows = "".join(f"<li><code>{e(line)}</code>" + (f" <span class='muted'>{e(owner_of(line.split(' ', 1)[1], roster))}</span>" if owner_of(line.split(' ', 1)[1], roster) else "") + "</li>" for line in tree[:200])
        more = f"<div class='muted'>and {len(tree) - 200} more</div>" if len(tree) > 200 else ""
        p.append(f"<div class='card'><ul>{rows}</ul>{more}<div class='muted'>The working tree when this page was written, with the area each path belongs to. It can include changes from before the run.</div></div>")

    events = run.get("events", [])
    if events:
        rows = "".join(f"<tr><td class='t'>{e(ev['at'][11:])}</td><td>{e(ev['who'])}</td><td>{e(ev['kind'])}{(' ' + e(ev['task'])) if ev.get('task') else ''}</td><td>{e(ev['text'])}</td></tr>" for ev in events)
        p.append(f"<h2>Timeline</h2><div class='card scroll'><table><tr><th>time</th><th>who</th><th>what</th><th></th></tr>{rows}</table></div>")
    p.append(f"<p class='muted'>Written {e(time.strftime('%Y-%m-%d %H:%M:%S'))} from <code>.crew/runs/{e(run.get('id'))}/run.json</code> and <code>.crew/guard.log</code>.</p></div>")
    return "".join(p)


def load(project: str, run_id: Optional[str]) -> Dict[str, Any]:
    if not run_id:
        run_id = crewlib.current_run_id(project)
    if not run_id:
        try:
            ids = sorted(d for d in os.listdir(crewlib.runs_dir(project)) if os.path.isfile(crewlib.run_file(project, d)))
        except OSError:
            ids = []
        if not ids:
            raise ValueError("there is no run to report on")
        run_id = ids[-1]
    if not re.match(r"^[A-Za-z0-9_-]+$", run_id):
        raise ValueError(f"'{run_id}' is not a run id")
    with open(crewlib.run_file(project, run_id), "r", encoding="utf-8") as fh:
        return json.load(fh)


def write(project: str, run_id: Optional[str] = None) -> str:
    run = load(project, run_id)
    roster = crewlib.load_roster(project)
    page = render(run, roster, read_log(project, run), working_tree(project), os.path.basename(project))
    path = os.path.join(crewlib.runs_dir(project), run["id"], "report.html")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(page)
    os.replace(tmp, path)
    return path


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Write a crew run's HTML report.")
    ap.add_argument("--project", default=os.environ.get("CREW_PROJECT") or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    ap.add_argument("--run", default="")
    args = ap.parse_args(argv)
    try:
        print(write(os.path.abspath(args.project), args.run or None))
    except (OSError, ValueError) as exc:
        print(f"report: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
