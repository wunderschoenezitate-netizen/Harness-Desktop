#!/usr/bin/env python3
"""weekly_changelog: merged weekly commits -> /changelog Markdown + X-thread draft.

Deterministic by default. With --gemini and env GEMINI_API_KEY the intro is
rewritten via the Gemini free API (google-genai imported lazily); any failure or
guardrail hit falls back to the deterministic text. Commits whose subject
violates a guardrail are excluded (not rewritten) and counted.

Outputs:
  <out>/changelog/<YYYY-Www>.md          bilingual changelog
  <out>/channels/changelog.jsonl         card with DE + EN X-thread drafts (each tweet <= 280)

Usage:
  weekly_changelog.py --repo . --since "7 days ago" --out DIR
  weekly_changelog.py --commits commits.json --out DIR      # [{"hash","subject"}] (offline)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import guardrails as g  # noqa: E402

CHANNEL = "changelog"
GROUPS = [("feat", "Neu", "New"), ("fix", "Behoben", "Fixed"), ("perf", "Schneller", "Faster"),
          ("docs", "Doku", "Docs"), ("other", "Sonstiges", "Other")]
_CC = re.compile(r"^(?P<type>[a-z]+)(?:\((?P<scope>[^)]+)\))?!?:\s*(?P<msg>.+)$")
TWEET_MAX = 280


def git_commits(repo: str, since: str) -> list[dict[str, str]]:
    res = subprocess.run(["git", "-C", repo, "log", "--no-merges", f"--since={since}", "--pretty=%h%x09%s"],
                         capture_output=True, text=True, check=True)
    return [{"hash": h, "subject": s} for h, _, s in (ln.partition("\t") for ln in res.stdout.splitlines()) if s]


def classify(subject: str) -> tuple[str, str]:
    m = _CC.match(subject)
    if not m:
        return "other", subject
    t = m["type"] if m["type"] in {"feat", "fix", "perf", "docs"} else "other"
    msg = f"{m['scope']}: {m['msg']}" if m["scope"] else m["msg"]
    return t, msg


def week_label(day: dt.date) -> str:
    y, w, _ = day.isocalendar()
    return f"{y}-W{w:02d}"


def summarize(commits: list[dict[str, str]]) -> tuple[dict[str, list[str]], int]:
    groups: dict[str, list[str]] = {k: [] for k, _, _ in GROUPS}
    excluded = 0
    for c in commits:
        t, msg = classify(c["subject"])
        if g.check_text(msg):
            excluded += 1
            continue
        groups[t].append(msg)
    return groups, excluded


def render_markdown(label: str, groups: dict[str, list[str]], intro_de: str, intro_en: str) -> str:
    out = [f"# Changelog {label}", "", "## Deutsch", "", intro_de, ""]
    for lang_idx, lang in ((1, "de"), (2, "en")):
        if lang == "en":
            out += ["## English", "", intro_en, ""]
        for key, *names in GROUPS:
            items = groups[key]
            if items:
                out += [f"### {names[lang_idx - 1]}", ""] + [f"- {i}" for i in items] + [""]
    return "\n".join(out).rstrip() + "\n"


def _counts(groups: dict[str, list[str]]) -> int:
    return sum(len(v) for v in groups.values())


def deterministic_intro(groups: dict[str, list[str]], label: str) -> tuple[str, str]:
    n = _counts(groups)
    return (f"Änderungen in {label}: {n} Einträge, davon {len(groups['feat'])} neu und {len(groups['fix'])} behoben.",
            f"Changes in {label}: {n} entries, {len(groups['feat'])} new and {len(groups['fix'])} fixed.")


def gemini_intro(groups: dict[str, list[str]], label: str, timeout: int = 30) -> tuple[str, str] | None:
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        return None
    try:
        from google import genai  # lazy: optional dependency
    except Exception:
        return None
    try:
        client = genai.Client(api_key=key)
        bullets = "\n".join(f"- {i}" for v in groups.values() for i in v)
        prompt = (
            "Write a one-sentence neutral changelog intro, first in German then in English, separated by a line "
            "containing only '---'. Use only facts from the list. No dosages, no shop or vendor wording, no "
            f"promises. Week {label}:\n{bullets}")
        text = client.models.generate_content(model="gemini-2.0-flash", contents=prompt).text or ""
        de, sep, en = text.partition("\n---\n")
        if not sep or not de.strip() or not en.strip():
            return None
        de, en = de.strip(), en.strip()
        if g.check_text(de) or g.check_text(en):
            return None
        return de, en
    except Exception:
        return None


def build_thread(label: str, groups: dict[str, list[str]], lang: str, url: str) -> list[str]:
    head = (f"Receptor Index – Changelog {label} 🧵" if lang == "en" else f"Receptor Index – Changelog {label} 🧵")
    tweets = [head]
    names = {k: (de if lang == "de" else en) for k, de, en in GROUPS}
    for key, *_ in GROUPS:
        for item in groups[key]:
            t = f"{names[key]}: {item}"
            tweets.append(t if len(t) <= TWEET_MAX else t[:TWEET_MAX - 1] + "…")
    tweets.append(f"{'Alle Details' if lang == 'de' else 'Full details'}: {url} "
                  f"({'frei, nicht kommerziell' if lang == 'de' else 'free, non-commercial'})")
    return tweets


def run(commits: list[dict[str, str]], out: Path, *, today: dt.date | None = None, use_gemini: bool = False,
        changelog_url: str = "https://receptorindex.com/changelog") -> dict[str, Any]:
    today = today or dt.date.today()
    label = week_label(today)
    groups, excluded = summarize(commits)
    if _counts(groups) == 0:
        return {"cards": 0, "duplicates": 0, "excluded_by_guardrails": excluded, "note": "no publishable commits"}
    intro = (gemini_intro(groups, label) if use_gemini else None) or deterministic_intro(groups, label)
    md = render_markdown(label, groups, *intro)
    md_path = out / "changelog" / f"{label}.md"
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text(md, encoding="utf-8")
    card = {
        "id": g.card_id(CHANNEL, label, md),
        "channel": CHANNEL,
        "kind": "weekly-changelog",
        "created_at": g.utc_now(),
        "link": changelog_url,
        "source": f"changelog/{md_path.name}",
        "title_de": f"Changelog {label}",
        "title_en": f"Changelog {label}",
        "thread_de": build_thread(label, groups, "de", changelog_url),
        "thread_en": build_thread(label, groups, "en", changelog_url),
    }
    g.validate_card(card)
    written, skipped = g.append_cards(g.channel_path(out, CHANNEL), [card])
    return {"cards": written, "duplicates": skipped, "excluded_by_guardrails": excluded,
            "markdown": str(md_path)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g.add_common_args(ap)
    ap.add_argument("--repo", default=".")
    ap.add_argument("--since", default="7 days ago")
    ap.add_argument("--commits", help="JSON [{hash,subject}] instead of git log")
    ap.add_argument("--gemini", action="store_true", help="try Gemini free API for the intro (env GEMINI_API_KEY)")
    ap.add_argument("--url", default="https://receptorindex.com/changelog")
    args = ap.parse_args(argv)
    commits = g.load_json(args.commits) if args.commits else git_commits(args.repo, args.since)
    print(json.dumps(run(commits, Path(args.out), use_gemini=args.gemini, changelog_url=args.url), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
