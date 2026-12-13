#!/usr/bin/env python3
"""gsc_quickwins: striking-distance queries from Google Search Console.

Rows with average position 4-20, high impressions and low CTR become action
cards (DE+EN) in <out>/channels/seo-stats.jsonl. All numbers come straight from
the GSC data; nothing is estimated or invented.

Usage:
  gsc_quickwins.py --input gsc.json --out DIR            # local fixture
  GSC_ACCESS_TOKEN=... gsc_quickwins.py --site https://receptorindex.com/ --out DIR   # live

Input shape (Search Analytics API response, dimensions [query, page]):
  {"rows":[{"keys":["query","https://receptorindex.com/..."],"clicks":3,
            "impressions":410,"ctr":0.007,"position":8.4}]}
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import guardrails as g  # noqa: E402

CHANNEL = "seo-stats"


def fetch_live(site: str, token: str, days: int = 28, timeout: int = 30) -> dict[str, Any]:
    end = dt.date.today() - dt.timedelta(days=2)
    start = end - dt.timedelta(days=days)
    url = "https://www.googleapis.com/webmasters/v3/sites/" + urllib.parse.quote(site, safe="") + "/searchAnalytics/query"
    body = json.dumps({"startDate": start.isoformat(), "endDate": end.isoformat(),
                       "dimensions": ["query", "page"], "rowLimit": 5000}).encode()
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed https host
        return json.load(resp)


def striking_distance(rows: list[dict[str, Any]], *, min_impressions: int = 100, max_ctr: float = 0.03,
                      pos_min: float = 4.0, pos_max: float = 20.0) -> list[dict[str, Any]]:
    out = []
    for r in rows:
        keys = r.get("keys") or []
        if len(keys) < 2:
            continue
        pos, imp, ctr = r.get("position"), r.get("impressions"), r.get("ctr")
        if None in (pos, imp, ctr):
            continue
        if pos_min <= pos <= pos_max and imp >= min_impressions and ctr <= max_ctr:
            out.append(r)
    out.sort(key=lambda r: r["impressions"] * (1 - r["ctr"]), reverse=True)
    return out


def build_card(row: dict[str, Any]) -> dict[str, Any]:
    query, page = row["keys"][0], row["keys"][1]
    pos, imp, ctr, clicks = row["position"], int(row["impressions"]), row["ctr"], int(row.get("clicks", 0))
    ctr_pct = f"{ctr * 100:.1f}".rstrip("0").rstrip(".") or "0"
    return {
        "id": g.card_id(CHANNEL, query, page),
        "channel": CHANNEL,
        "kind": "striking-distance",
        "created_at": g.utc_now(),
        "query": query,
        "page": page,
        "position": round(pos, 1),
        "impressions": imp,
        "clicks": clicks,
        "ctr": round(ctr, 4),
        "title_de": f"Quick Win: „{query}“ (Position {pos:.1f})",
        "title_en": f"Quick win: “{query}” (position {pos:.1f})",
        "action_de": (
            f"Suchanfrage „{query}“: Ø Position {pos:.1f}, {imp} Impressionen, {clicks} Klicks, CTR {ctr_pct} %. "
            f"Aktion: Title und Meta-Description von {page} auf diese Anfrage schärfen, "
            f"Überschrift/Einleitung anpassen, interne Links auf die Seite ergänzen."
        ),
        "action_en": (
            f"Query “{query}”: avg. position {pos:.1f}, {imp} impressions, {clicks} clicks, CTR {ctr_pct}%. "
            f"Action: sharpen title and meta description of {page} for this query, "
            f"adjust heading/intro, add internal links to the page."
        ),
    }


def run(doc: dict[str, Any], out: Path, **kw: Any) -> dict[str, Any]:
    cards, rejected = [], []
    for row in striking_distance(doc.get("rows", []), **kw):
        card = build_card(row)
        try:
            g.validate_card(card)
        except g.GuardrailError as exc:
            rejected.append({"query": row["keys"][0], "errors": exc.errors})
            continue
        cards.append(card)
    written, skipped = g.append_cards(g.channel_path(out, CHANNEL), cards)
    return {"cards": written, "duplicates": skipped, "rejected": rejected}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g.add_common_args(ap)
    ap.add_argument("--input", help="local GSC analytics JSON (fixture)")
    ap.add_argument("--site", help="GSC property for live mode (token via env GSC_ACCESS_TOKEN)")
    ap.add_argument("--min-impressions", type=int, default=100)
    ap.add_argument("--max-ctr", type=float, default=0.03)
    args = ap.parse_args(argv)
    if args.input:
        doc = g.load_json(args.input)
    else:
        token = os.environ.get("GSC_ACCESS_TOKEN")
        if not (args.site and token):
            ap.error("need --input FILE, or --site plus env GSC_ACCESS_TOKEN")
        doc = fetch_live(args.site, token)
    res = run(doc, Path(args.out), min_impressions=args.min_impressions, max_ctr=args.max_ctr)
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
