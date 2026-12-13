#!/usr/bin/env python3
"""reddit_radar: match subreddit posts against existing Receptor Index entries.

* existing entry mentioned  -> factual reply-draft card (DE+EN) with a canonical
  receptorindex.com deep link -> <out>/channels/reddit-radar.jsonl
* watchlist compound without entry -> structured item in BACKLOG.md (never RULES.md)

Third-party post text is never copied: only the permalink/id is stored.

Usage:
  reddit_radar.py --entries entries.json [--feed posts.json] --out DIR
                  [--subreddits Peptides Biohackers Nootropics] [--backlog BACKLOG.md]
Without --feed the public JSON endpoint of each subreddit is fetched (no key needed).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import guardrails as g  # noqa: E402

DEFAULT_SUBS = ["Peptides", "Biohackers", "Nootropics"]
CHANNEL = "reddit-radar"


def fetch_subreddit(sub: str, limit: int = 50, timeout: int = 15) -> list[dict[str, Any]]:
    req = urllib.request.Request(
        f"https://www.reddit.com/r/{sub}/new.json?limit={limit}",
        headers={"User-Agent": "receptor-index-radar/1.0"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed https host
        data = json.load(resp)
    posts = []
    for child in data.get("data", {}).get("children", []):
        d = child.get("data", {})
        posts.append({
            "subreddit": d.get("subreddit", sub),
            "id": d.get("id", ""),
            "title": d.get("title", ""),
            "body": d.get("selftext", ""),
            "permalink": "https://www.reddit.com" + d.get("permalink", ""),
        })
    return posts


def _pattern(names: list[str]) -> re.Pattern[str]:
    alts = "|".join(re.escape(n) for n in sorted(set(names), key=len, reverse=True) if n)
    return re.compile(rf"(?<![\w-])(?:{alts})(?![\w-])", re.IGNORECASE)


def _entry_ready(entry: dict[str, Any]) -> bool:
    return bool(entry.get("slug") and entry.get("name") and entry.get("evidence") and entry.get("targets"))


def build_reply_card(entry: dict[str, Any], post: dict[str, Any], link_template: str) -> dict[str, Any]:
    name = entry["name"]
    targets = ", ".join(entry["targets"])
    ev = entry["evidence"]
    link = g.entry_link(entry, link_template)
    reply_de = (
        f"{name} ist bei Receptor Index erfasst. Genannte Ziele: {targets}. "
        f"Evidenztyp: {ev}. Quellen und Einordnung: {link} "
        f"(frei, nicht kommerziell). {g.RISK_NOTE_DE}"
    )
    reply_en = (
        f"{name} is listed on Receptor Index. Listed targets: {targets}. "
        f"Evidence type: {ev}. Sources and context: {link} "
        f"(free, non-commercial). {g.RISK_NOTE_EN}"
    )
    return {
        "id": g.card_id(CHANNEL, post["id"], entry["slug"]),
        "channel": CHANNEL,
        "kind": "reply-draft",
        "created_at": g.utc_now(),
        "subreddit": post["subreddit"],
        "post_id": post["id"],
        "permalink": post["permalink"],
        "slug": entry["slug"],
        "evidence": ev,
        "link": link,
        "title_de": f"Antwortentwurf: {name} in r/{post['subreddit']}",
        "title_en": f"Reply draft: {name} in r/{post['subreddit']}",
        "reply_de": reply_de,
        "reply_en": reply_en,
    }


def run(entries_doc: dict[str, Any], posts: list[dict[str, Any]], out: Path, backlog: Path, *,
        gaps_doc: Path | None = None, link_template: str = g.DEFAULT_LINK_TEMPLATE) -> dict[str, Any]:
    entries = entries_doc.get("entries", [])
    watch = entries_doc.get("watchlist", [])
    known = {e["name"].lower() for e in entries} | {a.lower() for e in entries for a in e.get("aliases", [])}
    cards: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    backlog_items = 0
    for e in entries:
        pat = _pattern([e["name"], *e.get("aliases", [])])
        hits = [p for p in posts if pat.search(f"{p.get('title', '')}\n{p.get('body', '')}")]
        if not hits:
            continue
        if not _entry_ready(e):
            if g.append_backlog(backlog, f"reddit-incomplete-{e.get('slug', e.get('name'))}",
                                f"[reddit-radar] Entry '{e.get('name')}' mentioned on Reddit but lacks "
                                f"evidence/targets data; no reply draft created.", gaps_doc=gaps_doc):
                backlog_items += 1
            continue
        for p in hits:
            card = build_reply_card(e, p, link_template)
            try:
                g.validate_card(card)
            except g.GuardrailError as exc:
                rejected.append({"id": card["id"], "errors": exc.errors})
                continue
            cards.append(card)
    for w in watch:
        if w.lower() in known:
            continue
        pat = _pattern([w])
        hits = [p for p in posts if pat.search(f"{p.get('title', '')}\n{p.get('body', '')}")]
        if hits:
            links = ", ".join(sorted({p["permalink"] for p in hits})[:5])
            if g.append_backlog(backlog, f"reddit-gap-{re.sub(r'[^a-z0-9]+', '-', w.lower())}",
                                f"[reddit-radar] Expansion gap: '{w}' mentioned {len(hits)}x in "
                                f"{', '.join(sorted({'r/' + p['subreddit'] for p in hits}))}; no entry yet. Seen: {links}",
                                gaps_doc=gaps_doc):
                backlog_items += 1
    written, skipped = g.append_cards(g.channel_path(out, CHANNEL), cards)
    return {"cards": written, "duplicates": skipped, "rejected": rejected, "backlog_items": backlog_items}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g.add_common_args(ap)
    ap.add_argument("--entries", required=True, help="JSON fixture: {entries:[...], watchlist:[...]}")
    ap.add_argument("--feed", help="JSON file with posts [{subreddit,id,title,body,permalink}] (skips network)")
    ap.add_argument("--subreddits", nargs="*", default=DEFAULT_SUBS)
    ap.add_argument("--link-template", default=g.DEFAULT_LINK_TEMPLATE)
    args = ap.parse_args(argv)
    doc = g.load_json(args.entries)
    if args.feed:
        posts = g.load_json(args.feed)
    else:
        posts = []
        for sub in args.subreddits:
            try:
                posts.extend(fetch_subreddit(sub))
            except Exception as exc:  # network is best-effort
                print(f"warn: r/{sub} fetch failed: {exc}", file=sys.stderr)
    res = run(doc, posts, Path(args.out), g.backlog_path(args),
              gaps_doc=Path(args.gaps_doc) if args.gaps_doc else None, link_template=args.link_template)
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
