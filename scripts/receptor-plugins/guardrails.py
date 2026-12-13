#!/usr/bin/env python3
"""Shared Receptor Index guardrails + I/O helpers for the channel plugins.

Design rule: a card that violates a guardrail is REJECTED as a whole
(GuardrailError / error list). Text is never silently rewritten.

Layout written by the plugins (matches the UI ticket):
    <out>/channels/<channel>.jsonl     one JSON card per line
    <out>/BACKLOG.md                   structured backlog (never RULES.md)
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlparse

RI_HOSTS = {"receptorindex.com", "www.receptorindex.com"}

# Evidence labels must be passed through unchanged (never relabelled).
EVIDENCE_LABELS = {"Mensch", "Tier", "In vitro", "übernommen"}

# The only accepted way to talk about missing risk data.
RISK_NOTE_DE = "Risiken: in unseren Quellen nicht erfasst, kein Sicherheitsnachweis."
RISK_NOTE_EN = "Risks: not captured in our sources, not proof of safety."
_CANONICAL_RISK = (
    "in unseren Quellen nicht erfasst, kein Sicherheitsnachweis",
    "not captured in our sources, not proof of safety",
)

# Keys whose values are machine metadata, not public text.
NON_TEXT_KEYS = {
    "id", "channel", "kind", "created_at", "link", "source", "source_url",
    "slug", "pmid", "evidence", "image", "status", "position", "impressions",
    "clicks", "ctr", "page", "query", "subreddit", "post_id", "permalink",
}

_I = re.IGNORECASE
_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("forbidden word 'protocol'", re.compile(r"\bprotocol(?:s)?\b|\bprotokoll(?:e|en)?\b", _I)),
    ("dosage amount", re.compile(
        r"\b\d+(?:[.,]\d+)?\s?(?:mg|mcg|µg|μg|ug|iu|i\.e\.|ie|ml|kg|g)(?:/(?:kg|day|d|tag|ml))?(?![\w])", _I)),
    ("dosage wording", re.compile(r"\bdosage(?:s)?\b|\bdosing\b|\bdosierung(?:en)?\b|\bdosis\b|\bdoses\s+of\b", _I)),
    ("cycle wording", re.compile(
        r"(?<!cell )(?<!cell-)(?<!zell)(?<!zell-)\b(?:cycles?|cycling|zyklus|zyklen)\b|\bon[- ]cycle\b|\bpost[- ]cycle\b", _I)),
    ("stack wording", re.compile(r"\bstack(?:s|ed|ing)?\b", _I)),
    ("ancillary/protective drug schedule", re.compile(
        r"\bPCT\b|\bpost[- ]cycle therapy\b|\banastrozole\b|\btamoxifen\b|\bclomid\b|\bclomiphene\b"
        r"|\baromatase inhibitor\b|\bAI\s+schedule\b|\bliver support\b|\bTUDCA\s+(?:daily|during)\b", _I)),
    ("healing promise", re.compile(
        r"\b(?:heals|cures|will heal|will cure|heilt|heilt dich|garantiert|guaranteed|miracle|wundermittel)\b", _I)),
    ("shop/vendor/purchase cue", re.compile(
        r"\b(?:buy|buying|purchase|purchasing|pre-?order|order now|shop|webshop|vendor|vendors|supplier|seller|"
        r"affiliate|discount|coupon|promo code|for sale|on sale|prices?|preise?|kaufen|kauf|bestellen|"
        r"bestellung|händler|haendler|anbieter|rabatt|gutschein|bezugsquelle|where to get|sponsor(?:ed)?|"
        r"patreon|donate|spenden)\b|[€$£]\s?\d|\d\s?[€$£]", _I)),
    ("'no risks' claim", re.compile(
        r"\bno risks?\b|\bkeine risiken\b|\brisk[- ]free\b|\brisikofrei\b|\bwithout risks?\b|\bohne risiko\b"
        r"|\bno side effects?\b|\bkeine nebenwirkungen\b|\bharmless\b|\bunbedenklich\b|\bungef(?:ä|ae)hrlich\b"
        r"|\bsafe(?:ly)?\b|\bsafety\b|\bsicherheit\b", _I)),
    ("good/bad combination colour-coding", re.compile(
        r"\b(?:good|bad|great|best|worst|dangerous|safe|toxic)\s+(?:combo|combos|combination|combinations|mix)\b"
        r"|\b(?:gute|guter|schlechte|schlechter|gef(?:ä|ae)hrliche|gef(?:ä|ae)hrlicher|beste|bester)\s+kombination(?:en)?\b"
        r"|[🟢🟡🔴🟩🟨🟥✅❌]", _I)),
]
_URL = re.compile(r"(?:https?://|www\.)[^\s)>\]\"']+", _I)


class GuardrailError(ValueError):
    """Raised when a card violates one or more guardrails."""

    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


def _strip_canonical(text: str) -> str:
    for phrase in _CANONICAL_RISK:
        text = re.sub(re.escape(phrase), " ", text, flags=_I)
    # "Sicherheitsnachweis" / "proof of safety" only count inside the canonical note.
    return text


def is_ri_url(url: str) -> bool:
    try:
        p = urlparse(url)
    except ValueError:
        return False
    return p.scheme == "https" and (p.hostname or "").lower() in RI_HOSTS


def check_text(text: str) -> list[str]:
    """Return a list of guardrail violations for one public text string."""
    errors: list[str] = []
    probe = _strip_canonical(text)
    for url in _URL.findall(probe):
        if not is_ri_url(url if url.startswith("http") else "https://" + url):
            errors.append(f"non-receptorindex.com URL: {url}")
    probe = _URL.sub(" ", probe)
    for label, rx in _RULES:
        m = rx.search(probe)
        if m:
            errors.append(f"{label}: {m.group(0)!r}")
    return errors


def _walk_text(value: Any, key: str = "") -> Iterable[tuple[str, str]]:
    if key in NON_TEXT_KEYS:
        return
    if isinstance(value, str):
        yield key, value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _walk_text(v, k)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _walk_text(v, key)


def validate_card(card: dict[str, Any], *, bilingual: bool = True) -> None:
    """Raise GuardrailError if the card breaks any guardrail. Never rewrites."""
    errors: list[str] = []
    for key, text in _walk_text(card):
        for e in check_text(text):
            errors.append(f"{key}: {e}")
    link = card.get("link")
    if link is not None and not is_ri_url(str(link)):
        errors.append(f"link: not an https receptorindex.com URL: {link!r}")
    ev = card.get("evidence")
    if ev is not None and ev not in EVIDENCE_LABELS:
        errors.append(f"evidence: unknown label {ev!r} (allowed: {sorted(EVIDENCE_LABELS)})")
    pmid = card.get("pmid")
    if pmid is not None and not re.fullmatch(r"\d{1,9}", str(pmid)):
        errors.append(f"pmid: not numeric: {pmid!r}")
    if bilingual:
        de = {k[:-3] for k, v in _flat_strings(card) if k.endswith("_de") and _nonempty(v)}
        en = {k[:-3] for k, v in _flat_strings(card) if k.endswith("_en") and _nonempty(v)}
        has = {k[:-3] for k in card if k.endswith(("_de", "_en"))}
        if not has:
            errors.append("bilingual: no *_de/*_en fields")
        for base in sorted(has):
            if base not in de:
                errors.append(f"bilingual: {base}_de missing/empty")
            if base not in en:
                errors.append(f"bilingual: {base}_en missing/empty")
    if errors:
        raise GuardrailError(errors)


def _nonempty(v: Any) -> bool:
    if isinstance(v, str):
        return bool(v.strip())
    if isinstance(v, (list, tuple)):
        return len(v) > 0 and all(_nonempty(x) for x in v)
    return v is not None


def _flat_strings(card: dict[str, Any]) -> Iterable[tuple[str, Any]]:
    yield from card.items()


# ----------------------------------------------------------------- I/O helpers

def utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def card_id(kind: str, *parts: str) -> str:
    return hashlib.sha1("|".join((kind, *parts)).encode("utf-8")).hexdigest()[:12]


def load_json(path: str | Path) -> Any:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def channel_path(out: str | Path, channel: str) -> Path:
    return Path(out) / "channels" / f"{channel}.jsonl"


def _existing_ids(path: Path) -> set[str]:
    ids: set[str] = set()
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                ids.add(json.loads(line).get("id", ""))
            except json.JSONDecodeError:
                continue
    return ids


def append_cards(path: str | Path, cards: list[dict[str, Any]], *, bilingual: bool = True) -> tuple[int, int]:
    """Validate (again) and append cards; skip ids already present. -> (written, skipped)."""
    path = Path(path)
    for c in cards:
        validate_card(c, bilingual=bilingual)
    if not cards:
        return 0, 0
    path.parent.mkdir(parents=True, exist_ok=True)
    seen = _existing_ids(path)
    written = skipped = 0
    with path.open("a", encoding="utf-8") as fh:
        for c in cards:
            if c.get("id") in seen:
                skipped += 1
                continue
            fh.write(json.dumps(c, ensure_ascii=False, sort_keys=True) + "\n")
            seen.add(c.get("id", ""))
            written += 1
    return written, skipped


def append_backlog(path: str | Path, key: str, text: str, *, gaps_doc: str | Path | None = None) -> bool:
    """Append a structured, de-duplicated item to BACKLOG.md. Never RULES.md."""
    path = Path(path)
    if path.name.lower() == "rules.md":
        raise ValueError("refusing to write backlog items into RULES.md")
    marker = f"[ri:{key}]"
    line = f"- [ ] {marker} {text.strip()} ({utc_now()[:10]})\n"
    wrote = False
    for target, header in ((path, "# BACKLOG\n\n"), (Path(gaps_doc) if gaps_doc else None, "# Content-Lücken\n\n")):
        if target is None:
            continue
        if target.name.lower() == "rules.md":
            raise ValueError("refusing to write backlog items into RULES.md")
        target.parent.mkdir(parents=True, exist_ok=True)
        existing = target.read_text(encoding="utf-8") if target.exists() else header
        if marker in existing:
            continue
        if not existing.endswith("\n"):
            existing += "\n"
        target.write_text(existing + line, encoding="utf-8")
        wrote = True
    return wrote


def add_common_args(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--out", default=".", help="project-data root; cards go to <out>/channels/<channel>.jsonl")
    ap.add_argument("--backlog", default=None, help="BACKLOG.md path (default <out>/BACKLOG.md)")
    ap.add_argument("--gaps-doc", default=None, help="optional docs/content-luecken.md to mirror gaps into")


def backlog_path(args: argparse.Namespace) -> Path:
    return Path(args.backlog) if args.backlog else Path(args.out) / "BACKLOG.md"


def entry_link(entry: dict[str, Any], template: str) -> str:
    return entry.get("url") or template.format(slug=entry["slug"])


DEFAULT_LINK_TEMPLATE = "https://receptorindex.com/compounds/{slug}"
