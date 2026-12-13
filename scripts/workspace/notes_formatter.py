#!/usr/bin/env python3
"""Format raw user notes into clean Markdown, preserving every user fact.

CLI: raw note on stdin -> Markdown on stdout (exit 0).
Uses Gemini Free API (google-genai, lazy import, key via GEMINI_API_KEY env) when available;
otherwise a deterministic offline fallback. LLM output is verified: if any non-empty
source line's content is missing, the fallback is used instead.
Test hook: env AION_GEMINI_MOCK holds a canned model response.
"""
from __future__ import annotations

import os
import re
import sys
from typing import Callable, Optional

MODEL = os.environ.get("AION_GEMINI_MODEL", "gemini-2.0-flash")

PROMPT = (
    "Format the following raw note as clean Markdown (headings, lists, emphasis where natural). "
    "Preserve EVERY fact, number, name and line of the original; do not add, infer or invent anything. "
    "Return only the Markdown.\n\n---\n{note}\n---"
)

_BULLET = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s+")


def gemini_generate(prompt: str) -> Optional[str]:
    """Return model text, or None when unavailable (no mock, no key, no library, error)."""
    mock = os.environ.get("AION_GEMINI_MOCK")
    if mock is not None:
        return mock
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        return None
    try:
        from google import genai  # lazy: optional dependency
    except ImportError:
        return None
    try:
        client = genai.Client(api_key=key)
        return client.models.generate_content(model=MODEL, contents=prompt).text
    except Exception:  # network/quota: degrade gracefully
        return None


def _core(line: str) -> str:
    """Line content stripped of markdown decoration, for fact comparison."""
    text = _BULLET.sub("", line.strip())
    text = re.sub(r"^#{1,6}\s+", "", text)
    text = re.sub(r"[*_`]", "", text)
    return re.sub(r"\s+", " ", text).strip().lower()


def preserves_facts(source: str, formatted: str) -> bool:
    haystack = re.sub(r"\s+", " ", re.sub(r"[*_`]", "", formatted)).lower()
    return all(_core(l) in haystack for l in source.splitlines() if l.strip())


def fallback_format(note: str) -> str:
    """Deterministic: keep every line, normalise bullets, blank-line separated paragraphs."""
    out: list[str] = []
    for raw in note.splitlines():
        line = raw.rstrip()
        if not line.strip():
            if out and out[-1] != "":
                out.append("")
            continue
        if _BULLET.match(line):
            out.append("- " + _BULLET.sub("", line.strip()))
        else:
            out.append(line.strip())
    return "\n".join(out).strip() + "\n"


def format_note(note: str, llm: Optional[Callable[[str], Optional[str]]] = None) -> str:
    if not note.strip():
        return ""
    result = (llm or gemini_generate)(PROMPT.format(note=note))
    if result and result.strip():
        result = re.sub(r"^```(?:markdown|md)?\n|\n```\s*$", "", result.strip())
        if preserves_facts(note, result):
            return result.strip() + "\n"
    return fallback_format(note)


def main() -> int:
    sys.stdout.write(format_note(sys.stdin.read()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
