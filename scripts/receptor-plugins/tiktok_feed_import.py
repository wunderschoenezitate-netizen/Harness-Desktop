#!/usr/bin/env python3
"""tiktok_feed_import: import RI Feed (Firefox extension) JSON exports into data-cards.jsonl.

Accepted shapes: a list of items, or {"items":[...]} / {"videos":[...]} / {"feed":[...]}.
Per item (tolerant key names): url|link, id|video_id, author|username|handle,
caption|text|description, timestamp|created_at, hashtags.

Third-party captions are NOT copied. The card stores only a reference
(source url, video id, author handle) plus which known Receptor Index entries the
caption mentions (from the injected entries fixture); status is "needs-review".
Items whose caption trips a guardrail (shop/vendor/dosage/... cues) are skipped
and reported, never rewritten.

Usage:
  tiktok_feed_import.py --export ri-feed.json --out DIR [--entries entries.json]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import guardrails as g  # noqa: E402

CHANNEL = "data-cards"


def _first(item: dict[str, Any], *keys: str) -> str:
    for k in keys:
        v = item.get(k)
        if v not in (None, ""):
            return str(v)
    return ""


def extract_items(doc: Any) -> list[dict[str, Any]]:
    if isinstance(doc, list):
        return [i for i in doc if isinstance(i, dict)]
    if isinstance(doc, dict):
        for k in ("items", "videos", "feed", "data"):
            if isinstance(doc.get(k), list):
                return [i for i in doc[k] if isinstance(i, dict)]
    return []


def _mentions(text: str, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    found = []
    for e in entries:
        names = [e.get("name", ""), *e.get("aliases", [])]
        alts = "|".join(re.escape(n) for n in names if n)
        if alts and re.search(rf"(?<![\w-])(?:{alts})(?![\w-])", text, re.IGNORECASE):
            found.append(e)
    return found


def build_card(item: dict[str, Any], matches: list[dict[str, Any]]) -> dict[str, Any] | None:
    url = _first(item, "url", "link")
    vid = _first(item, "id", "video_id") or url
    if not vid:
        return None
    author = _first(item, "author", "username", "handle").lstrip("@")
    names = ", ".join(e["name"] for e in matches) or "–"
    names_en = ", ".join(e["name"] for e in matches) or "-"
    card = {
        "id": g.card_id(CHANNEL, "feed-import", vid),
        "channel": CHANNEL,
        "kind": "feed-import",
        "created_at": g.utc_now(),
        "status": "needs-review",
        "source": "ri-feed-firefox-export",
        "source_url": url,
        "post_id": vid,
        "title_de": f"Feed-Import {vid}",
        "title_en": f"Feed import {vid}",
        "body_de": f"Referenz auf ein externes Video{' von @' + author if author else ''}. "
                   f"Erwähnte Receptor-Index-Einträge: {names}. Inhalt nicht übernommen; manuelle Prüfung nötig.",
        "body_en": f"Reference to an external video{' by @' + author if author else ''}. "
                   f"Receptor Index entries mentioned: {names_en}. Content not copied; manual review required.",
    }
    slugs = [e["slug"] for e in matches if e.get("slug")]
    if slugs:
        card["slug"] = ",".join(slugs)
    return card


def run(doc: Any, out: Path, entries: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    entries = entries or []
    cards, rejected, invalid = [], [], 0
    for item in extract_items(doc):
        caption = _first(item, "caption", "text", "description")
        tags = item.get("hashtags")
        if isinstance(tags, list):
            caption += " " + " ".join(str(t) for t in tags)
        errs = g.check_text(caption)
        author = _first(item, "author", "username", "handle")
        errs += g.check_text(author)
        if errs:
            rejected.append({"id": _first(item, "id", "video_id", "url", "link"), "errors": errs})
            continue
        card = build_card(item, _mentions(caption, entries))
        if card is None:
            invalid += 1
            continue
        g.validate_card(card)
        cards.append(card)
    written, skipped = g.append_cards(g.channel_path(out, CHANNEL), cards)
    return {"cards": written, "duplicates": skipped, "rejected": rejected, "invalid": invalid}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g.add_common_args(ap)
    ap.add_argument("--export", required=True, help="RI Feed Firefox extension JSON export")
    ap.add_argument("--entries", help="entries fixture to detect mentioned compounds")
    args = ap.parse_args(argv)
    entries = g.load_json(args.entries).get("entries", []) if args.entries else []
    print(json.dumps(run(g.load_json(args.export), Path(args.out), entries), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
