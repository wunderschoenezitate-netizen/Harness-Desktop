#!/usr/bin/env python3
"""Post-merge sync: zero tokens unless the last commit touched relevant code/docs.

1. `git diff HEAD~1 HEAD` (name list; 0 tokens). Nothing relevant -> exit, no LLM call.
2. Gemini Free (DI `llm` or notes_formatter.gemini_generate; env AION_GEMINI_MOCK for tests)
   returns JSON: state_md, done_items, log_summary, rule_proposals.
3. Updates STATE.md, checks off matching `- [ ]` items in WORKMAP.md, appends a log line to
   <data-dir>/channels/workmap-log.jsonl, runs `node scripts/sync-skill-index.mjs`.
RULES.md is never written by this script (only sync-skill-index's own marker block): rule changes become proposal cards in <data-dir>/rule-proposals/.

CLI: post_merge_sync.py --repo . [--project-root .] [--data-dir <root>/.aion] [--channel workmap-log]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
from notes_formatter import gemini_generate  # noqa: E402

RELEVANT_EXT = {".mjs", ".js", ".cjs", ".ts", ".tsx", ".jsx", ".py", ".md", ".mdx", ".css", ".json", ".sh"}
IGNORED_NAMES = {"STATE.md", "WORKMAP.md", "RULES.md", "package-lock.json", "workmap-log.jsonl"}

PROMPT = """You maintain project bookkeeping after a merge. Use ONLY the facts below; invent nothing.
Return strict JSON with keys:
  "state_md": full updated STATE.md text (or "" for no change),
  "done_items": exact text of WORKMAP.md open items completed by this change,
  "log_summary": one-sentence summary of the change,
  "rule_proposals": list of {{"rule": str, "reason": str}} (may be empty; never edit RULES.md).

Commit: {commit} {subject}
Changed files:
{files}

Diff stat:
{stat}

Current STATE.md:
{state}

Open WORKMAP items:
{open_items}
"""


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout


def changed_files(repo: Path) -> list[str]:
    out = git(repo, "diff", "--name-only", "HEAD~1", "HEAD")
    return [l for l in out.splitlines() if l.strip()]


def is_relevant(path: str) -> bool:
    p = Path(path)
    return p.name not in IGNORED_NAMES and p.suffix.lower() in RELEVANT_EXT


def _extract_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("no JSON in model response")
    return json.loads(m.group(0))


def check_off(workmap: str, done_items: list[str]) -> tuple[str, list[str]]:
    wanted = {d.strip().lower() for d in done_items if d.strip()}
    checked, lines = [], []
    for line in workmap.splitlines(keepends=True):
        m = re.match(r"^(\s*[-*]\s+)\[ \](\s+)(.*?)(\r?\n?)$", line)
        if m and m.group(3).strip().lower() in wanted:
            line = f"{m.group(1)}[x]{m.group(2)}{m.group(3)}{m.group(4)}"
            checked.append(m.group(3).strip())
        lines.append(line)
    return "".join(lines), checked


def default_skill_index(repo: Path) -> None:
    script = repo / "scripts" / "sync-skill-index.mjs"
    if script.exists():
        subprocess.run(["node", "scripts/sync-skill-index.mjs"], cwd=repo, check=True)


def sync(repo: Path, project_root: Optional[Path] = None, data_dir: Optional[Path] = None,
         channel: str = "workmap-log",
         llm: Optional[Callable[[str], Optional[str]]] = None,
         skill_index: Optional[Callable[[Path], None]] = None) -> dict:
    repo = Path(repo)
    root = Path(project_root) if project_root else repo
    data = Path(data_dir) if data_dir else root / ".aion"
    files = changed_files(repo)
    if not any(is_relevant(f) for f in files):
        return {"status": "skipped", "reason": "no relevant changes", "llm_calls": 0}

    state_p, workmap_p = root / "STATE.md", root / "WORKMAP.md"
    state = state_p.read_text(encoding="utf-8") if state_p.exists() else ""
    workmap = workmap_p.read_text(encoding="utf-8") if workmap_p.exists() else ""
    open_items = [m.group(1).strip() for m in re.finditer(r"^\s*[-*]\s+\[ \]\s+(.*)$", workmap, re.M)]
    commit = git(repo, "rev-parse", "--short", "HEAD").strip()
    subject = git(repo, "log", "-1", "--format=%s").strip()
    prompt = PROMPT.format(commit=commit, subject=subject, files="\n".join(files),
                           stat=git(repo, "diff", "--stat", "HEAD~1", "HEAD"),
                           state=state, open_items="\n".join(open_items))
    raw = (llm or gemini_generate)(prompt)
    if not raw:
        return {"status": "skipped", "reason": "llm unavailable", "llm_calls": 1}
    reply = _extract_json(raw)

    if reply.get("state_md", "").strip():
        state_p.write_text(reply["state_md"].rstrip() + "\n", encoding="utf-8")
    checked: list[str] = []
    if workmap:
        new_map, checked = check_off(workmap, reply.get("done_items") or [])
        if checked:
            workmap_p.write_text(new_map, encoding="utf-8")

    log_p = data / "channels" / f"{channel}.jsonl"
    log_p.parent.mkdir(parents=True, exist_ok=True)
    entry = {"ts": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "commit": commit,
             "summary": reply.get("log_summary") or subject, "files": files, "checked": checked}
    with log_p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    proposals = reply.get("rule_proposals") or []
    cards = []
    if proposals:
        pdir = data / "rule-proposals"
        pdir.mkdir(parents=True, exist_ok=True)
        card = pdir / f"{commit}.json"
        card.write_text(json.dumps({"type": "rule-proposal", "commit": commit, "proposals": proposals},
                                   ensure_ascii=False, indent=2), encoding="utf-8")
        cards.append(str(card))

    (skill_index or default_skill_index)(repo)

    return {"status": "synced", "commit": commit, "checked": checked, "proposal_cards": cards, "llm_calls": 1}


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--repo", default=".")
    p.add_argument("--project-root")
    p.add_argument("--data-dir")
    p.add_argument("--channel", default="workmap-log")
    a = p.parse_args(argv)
    try:
        res = sync(Path(a.repo), Path(a.project_root) if a.project_root else None,
                   Path(a.data_dir) if a.data_dir else None, a.channel)
    except Exception as e:  # noqa: BLE001
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
