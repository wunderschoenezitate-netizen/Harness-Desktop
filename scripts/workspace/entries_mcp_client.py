#!/usr/bin/env python3
"""Lightweight client for the user's Entries MCP endpoint (JSON-RPC 2.0 over HTTP).

Endpoint from --url or env ENTRIES_MCP_URL (no default); optional bearer token from
ENTRIES_MCP_TOKEN. Handles plain JSON and single-event SSE ("data: {...}") responses.
Tool names are configurable because servers differ.

CLI: entries_mcp_client.py compound <name> | cid <name> | quote <id-or-query>
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from typing import Any, Callable, Optional

DEFAULT_TOOLS = {
    "compound": "get_compound",
    "cid": "get_pubchem_cid",
    "quote": "get_verbatim_quote",
}


class EntriesError(RuntimeError):
    pass


def _http_post(url: str, body: bytes, headers: dict[str, str], timeout: float = 20.0) -> str:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - user-supplied endpoint
        return resp.read().decode("utf-8")


def _parse_body(text: str) -> dict:
    text = text.strip()
    if text.startswith("data:") or "\ndata:" in text:
        events = [l[5:].strip() for l in text.splitlines() if l.startswith("data:")]
        text = events[-1] if events else ""
    return json.loads(text)


class EntriesClient:
    def __init__(self, url: Optional[str] = None, token: Optional[str] = None,
                 tools: Optional[dict[str, str]] = None,
                 transport: Optional[Callable[[str, bytes, dict[str, str]], str]] = None):
        self.url = url or os.environ.get("ENTRIES_MCP_URL")
        if not self.url:
            raise EntriesError("Entries MCP URL missing (--url or ENTRIES_MCP_URL)")
        self.token = token or os.environ.get("ENTRIES_MCP_TOKEN")
        self.tools = {**DEFAULT_TOOLS, **(tools or {})}
        self._transport = transport or _http_post
        self._id = 0

    def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        self._id += 1
        payload = {"jsonrpc": "2.0", "id": self._id, "method": "tools/call",
                   "params": {"name": name, "arguments": arguments}}
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        msg = _parse_body(self._transport(self.url, json.dumps(payload).encode(), headers))
        if "error" in msg:
            raise EntriesError(str(msg["error"].get("message", msg["error"])))
        result = msg.get("result", {})
        if result.get("isError"):
            raise EntriesError(_text(result) or "tool error")
        if "structuredContent" in result:
            return result["structuredContent"]
        text = _text(result)
        try:
            return json.loads(text)
        except (ValueError, TypeError):
            return text

    def get_compound(self, name: str) -> Any:
        return self.call_tool(self.tools["compound"], {"name": name})

    def get_pubchem_cid(self, name: str) -> Any:
        return self.call_tool(self.tools["cid"], {"name": name})

    def get_quote(self, query: str) -> Any:
        return self.call_tool(self.tools["quote"], {"query": query})


def _text(result: dict) -> str:
    return "\n".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--url")
    p.add_argument("kind", choices=["compound", "cid", "quote"])
    p.add_argument("query")
    a = p.parse_args(argv)
    try:
        c = EntriesClient(url=a.url)
        out = {"compound": c.get_compound, "cid": c.get_pubchem_cid, "quote": c.get_quote}[a.kind](a.query)
    except Exception as e:  # noqa: BLE001
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(out if isinstance(out, str) else json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
