#!/usr/bin/env python3
"""data_card_generator: archival "Research-Zine" data cards (1080x1350 PNG, Pillow only).

Per entry/target/quote with a verbatim PubMed quote + numeric PMID it renders
<out>/data-cards/<slug>-<n>.png (paper #F7F6F2, ink #1A1A18) and appends a card
with DE + EN captions to <out>/channels/data-cards.jsonl.
Quotes are only taken verbatim from the input. Missing quote/PMID/target ->
no card, BACKLOG.md item instead. Guardrail violations reject the whole card.

Usage:
  data_card_generator.py --entries entries.json --out DIR [--slug bpc-157] [--backlog BACKLOG.md]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
import guardrails as g  # noqa: E402

CHANNEL = "data-cards"
W, H = 1080, 1350
PAPER, INK = "#F7F6F2", "#1A1A18"
MUTED = "#6B6A63"
_FONT_DIR = "/usr/share/fonts"
_SERIF = {
    "regular": ["gnu-free/FreeSerif.otf", "TTF/DejaVuSerif.ttf", "liberation/LiberationSerif-Regular.ttf"],
    "bold": ["gnu-free/FreeSerifBold.otf", "TTF/DejaVuSerif-Bold.ttf", "liberation/LiberationSerif-Bold.ttf"],
    "italic": ["gnu-free/FreeSerifItalic.otf", "TTF/DejaVuSerif-Italic.ttf", "liberation/LiberationSerif-Italic.ttf"],
}


def font(style: str, size: int) -> ImageFont.ImageFont:
    for rel in _SERIF[style]:
        p = Path(_FONT_DIR) / rel
        if p.exists():
            return ImageFont.truetype(str(p), size)
    for name in ("DejaVuSerif.ttf", "LiberationSerif-Regular.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def wrap(draw: ImageDraw.ImageDraw, text: str, fnt: ImageFont.ImageFont, max_w: int) -> list[str]:
    lines: list[str] = []
    for para in text.split("\n"):
        cur = ""
        for word in para.split():
            trial = f"{cur} {word}".strip()
            if draw.textlength(trial, font=fnt) <= max_w:
                cur = trial
            else:
                if cur:
                    lines.append(cur)
                cur = word
        lines.append(cur)
    return lines


def render_png(path: Path, *, compound: str, target: str, evidence: str, quote: str, pmid: str) -> None:
    """Render one card. Raises ValueError if the quote does not fit (never truncates)."""
    img = Image.new("RGB", (W, H), PAPER)
    d = ImageDraw.Draw(img)
    m = 90
    d.rectangle([40, 40, W - 40, H - 40], outline=INK, width=3)
    d.rectangle([52, 52, W - 52, H - 52], outline=INK, width=1)
    d.text((m, 95), "RECEPTOR INDEX · RESEARCH ZINE", font=font("bold", 28), fill=INK)
    d.line([m, 145, W - m, 145], fill=INK, width=2)
    y = 200
    f_title = font("bold", 96)
    size = 96
    while d.textlength(compound, font=f_title) > W - 2 * m and size > 40:
        size -= 4
        f_title = font("bold", size)
    d.text((m, y), compound, font=f_title, fill=INK)
    y += size + 30
    d.text((m, y), f"Target / Ziel: {target}", font=font("regular", 44), fill=INK)
    y += 70
    d.text((m, y), f"Evidenz / Evidence: {evidence}", font=font("italic", 34), fill=MUTED)
    y += 90
    d.line([m, y, W - m, y], fill=INK, width=1)
    y += 50
    d.text((m, y - 20), "“", font=font("bold", 140), fill=INK)
    y += 70
    bottom = H - 260
    for qsize in (46, 42, 38, 34, 30, 26):
        qf = font("italic", qsize)
        lines = wrap(d, quote, qf, W - 2 * m - 20)
        if y + len(lines) * int(qsize * 1.35) <= bottom:
            break
    else:
        raise ValueError("quote too long for a single card")
    for ln in lines:
        d.text((m + 10, y), ln, font=qf, fill=INK)
        y += int(qsize * 1.35)
    y += 30
    d.text((m + 10, y), f"PubMed PMID {pmid}", font=font("bold", 32), fill=INK)
    d.line([m, H - 175, W - m, H - 175], fill=INK, width=2)
    d.text((m, H - 150), "receptorindex.com", font=font("bold", 34), fill=INK)
    d.text((m, H - 105), "frei · nicht kommerziell / free · non-commercial", font=font("regular", 26), fill=MUTED)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "PNG")


def build_card(entry: dict[str, Any], target: str, quote: dict[str, Any], image_rel: str, link: str) -> dict[str, Any]:
    name, ev, pmid, q = entry["name"], entry["evidence"], str(quote["pmid"]), quote["text"]
    return {
        "id": g.card_id(CHANNEL, entry["slug"], target, pmid, q),
        "channel": CHANNEL,
        "kind": "data-card",
        "created_at": g.utc_now(),
        "slug": entry["slug"],
        "pmid": pmid,
        "evidence": ev,
        "link": link,
        "image": image_rel,
        "title_de": f"{name} · {target}",
        "title_en": f"{name} · {target}",
        "caption_de": (
            f"{name} und das Ziel {target}. Evidenztyp: {ev}. "
            f"Originalzitat (PubMed, PMID {pmid}): „{q}“\n"
            f"{g.RISK_NOTE_DE}\nMehr: {link} (frei, nicht kommerziell)"
        ),
        "caption_en": (
            f"{name} and the target {target}. Evidence type: {ev}. "
            f"Original quote (PubMed, PMID {pmid}): “{q}”\n"
            f"{g.RISK_NOTE_EN}\nMore: {link} (free, non-commercial)"
        ),
    }


def run(entries_doc: dict[str, Any], out: Path, backlog: Path, *, slug: str | None = None,
        gaps_doc: Path | None = None, link_template: str = g.DEFAULT_LINK_TEMPLATE) -> dict[str, Any]:
    cards, rejected, backlog_items = [], [], 0
    pending_png: list[tuple[Path, dict[str, Any]]] = []
    for e in entries_doc.get("entries", []):
        if slug and e.get("slug") != slug:
            continue
        key = e.get("slug") or e.get("name", "?")
        quotes = e.get("quotes") or []
        problems = []
        if not (e.get("name") and e.get("slug")):
            problems.append("name/slug")
        if e.get("evidence") not in g.EVIDENCE_LABELS:
            problems.append("evidence label")
        if not e.get("targets"):
            problems.append("target")
        usable = [q for q in quotes if q.get("text", "").strip() and re.fullmatch(r"\d{1,9}", str(q.get("pmid", "")))]
        if not usable:
            problems.append("verbatim PubMed quote + PMID")
        if problems:
            if g.append_backlog(backlog, f"datacard-{key}",
                                f"[data-card] '{e.get('name', key)}': no card, missing {', '.join(problems)}.",
                                gaps_doc=gaps_doc):
                backlog_items += 1
            continue
        link = g.entry_link(e, link_template)
        for n, q in enumerate(usable, 1):
            target = q.get("target") or e["targets"][0]
            png = out / "data-cards" / f"{e['slug']}-{n}.png"
            card = build_card(e, target, q, f"data-cards/{png.name}", link)
            try:
                g.validate_card(card)
                for part in (e["name"], target):  # image text is public too
                    errs = g.check_text(part)
                    if errs:
                        raise g.GuardrailError(errs)
            except g.GuardrailError as exc:
                rejected.append({"id": card["id"], "errors": exc.errors})
                if g.append_backlog(backlog, f"datacard-rejected-{card['id']}",
                                    f"[data-card] '{e['name']}' quote PMID {q['pmid']} rejected by guardrails: "
                                    f"{'; '.join(exc.errors)[:300]}", gaps_doc=gaps_doc):
                    backlog_items += 1
                continue
            pending_png.append((png, dict(compound=e["name"], target=target, evidence=e["evidence"],
                                         quote=q["text"], pmid=str(q["pmid"]))))
            cards.append(card)
    ok_cards = []
    for (png, kw), card in zip(pending_png, cards):
        try:
            render_png(png, **kw)
        except ValueError as exc:
            rejected.append({"id": card["id"], "errors": [str(exc)]})
            if g.append_backlog(backlog, f"datacard-toolong-{card['id']}",
                                f"[data-card] '{kw['compound']}' PMID {kw['pmid']}: {exc}; supply a shorter verbatim quote.",
                                gaps_doc=gaps_doc):
                backlog_items += 1
            continue
        ok_cards.append(card)
    written, skipped = g.append_cards(g.channel_path(out, CHANNEL), ok_cards)
    return {"cards": written, "duplicates": skipped, "rejected": rejected, "backlog_items": backlog_items,
            "images": [str(p) for p, _ in pending_png if p.exists()]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g.add_common_args(ap)
    ap.add_argument("--entries", required=True)
    ap.add_argument("--slug", help="only this entry")
    ap.add_argument("--link-template", default=g.DEFAULT_LINK_TEMPLATE)
    args = ap.parse_args(argv)
    res = run(g.load_json(args.entries), Path(args.out), g.backlog_path(args), slug=args.slug,
              gaps_doc=Path(args.gaps_doc) if args.gaps_doc else None, link_template=args.link_template)
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
