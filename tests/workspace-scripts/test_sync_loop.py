import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "workspace"))
import entries_mcp_client as emc  # noqa: E402
import notes_formatter as nf  # noqa: E402
import post_merge_sync as pms  # noqa: E402


def git(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout


def make_repo(tmp):
    repo = Path(tmp)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@example.invalid")
    git(repo, "config", "user.name", "T")
    (repo / "RULES.md").write_text("# Rules\n- user rule: never X\n")
    (repo / "STATE.md").write_text("old state\n")
    (repo / "WORKMAP.md").write_text("- [ ] Build login\n- [ ] Write docs\n")
    (repo / "a.py").write_text("x = 1\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "init")
    return repo


def commit_file(repo, name, content="y = 2\n"):
    (repo / name).write_text(content)
    git(repo, "add", ".")
    git(repo, "commit", "-qm", f"change {name}")


REPLY = json.dumps({
    "state_md": "# State\nLogin built.",
    "done_items": ["Build login"],
    "log_summary": "Login added",
    "rule_proposals": [{"rule": "Always test", "reason": "regressions"}],
})


class SyncTests(unittest.TestCase):
    def test_mocked_sync_updates_everything_and_protects_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(tmp)
            commit_file(repo, "b.py")
            rules_before = (repo / "RULES.md").read_bytes()
            calls = []
            res = pms.sync(repo, llm=lambda p: calls.append(p) or REPLY, skill_index=lambda r: calls.append("idx"))
            self.assertEqual(res["status"], "synced")
            self.assertIn("idx", calls)
            self.assertEqual((repo / "STATE.md").read_text(), "# State\nLogin built.\n")
            self.assertEqual((repo / "WORKMAP.md").read_text(), "- [x] Build login\n- [ ] Write docs\n")
            self.assertEqual((repo / "RULES.md").read_bytes(), rules_before)
            log = (repo / ".aion" / "channels" / "workmap-log.jsonl").read_text().splitlines()
            self.assertEqual(json.loads(log[0])["summary"], "Login added")
            card = json.loads(Path(res["proposal_cards"][0]).read_text())
            self.assertEqual(card["type"], "rule-proposal")

    def test_irrelevant_change_costs_zero_tokens(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(tmp)
            commit_file(repo, "pic.png", "bin")
            res = pms.sync(repo, llm=lambda p: self.fail("LLM must not be called"))
            self.assertEqual(res["status"], "skipped")
            self.assertEqual(res["llm_calls"], 0)

    def test_state_only_change_is_not_relevant(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(tmp)
            commit_file(repo, "STATE.md", "new\n")
            self.assertEqual(pms.sync(repo, llm=lambda p: self.fail("no"))["status"], "skipped")

    def test_env_mock_and_offline_no_key(self):
        os.environ.pop("GEMINI_API_KEY", None)
        os.environ.pop("AION_GEMINI_MOCK", None)
        self.assertIsNone(nf.gemini_generate("hi"))
        os.environ["AION_GEMINI_MOCK"] = "mocked"
        try:
            self.assertEqual(nf.gemini_generate("hi"), "mocked")
        finally:
            del os.environ["AION_GEMINI_MOCK"]


NOTE = """meeting tuesday
* call Anna about 12.5 mg dose
2) buy milk

- keep   receipt #4711
"""


class NotesTests(unittest.TestCase):
    def test_fallback_preserves_all_facts(self):
        out = nf.format_note(NOTE, llm=lambda p: None)
        self.assertTrue(nf.preserves_facts(NOTE, out))
        for fact in ["meeting tuesday", "call Anna about 12.5 mg dose", "buy milk", "keep receipt #4711"]:
            self.assertIn(fact, " ".join(out.split()))

    def test_llm_output_dropping_fact_is_rejected(self):
        bad = "# Notes\n- call Anna\n- buy milk\n"
        out = nf.format_note(NOTE, llm=lambda p: bad)
        self.assertEqual(out, nf.fallback_format(NOTE))

    def test_good_llm_output_used(self):
        good = "## Meeting\nmeeting tuesday\n- call Anna about 12.5 mg dose\n- **buy milk**\n- keep receipt #4711\n"
        self.assertEqual(nf.format_note(NOTE, llm=lambda p: good), good)

    def test_cli_stdin_stdout(self):
        env = {k: v for k, v in os.environ.items() if k not in ("GEMINI_API_KEY", "AION_GEMINI_MOCK")}
        script = Path(nf.__file__)
        r = subprocess.run([sys.executable, str(script)], input=NOTE, capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0)
        self.assertTrue(nf.preserves_facts(NOTE, r.stdout))


class McpTests(unittest.TestCase):
    def test_mocked_fetch(self):
        seen = []

        def transport(url, body, headers):
            req = json.loads(body)
            seen.append((url, req["params"]["name"], req["params"]["arguments"]))
            if req["params"]["name"] == "get_pubchem_cid":
                return "event: message\ndata: " + json.dumps(
                    {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": "{\"cid\": 2244}"}]}})
            if req["params"]["name"] == "get_verbatim_quote":
                return json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"structuredContent": {"quote": "exact words"}}})
            return json.dumps({"jsonrpc": "2.0", "id": 3, "error": {"message": "unknown"}})

        c = emc.EntriesClient(url="http://mock.invalid/mcp", transport=transport)
        self.assertEqual(c.get_pubchem_cid("aspirin"), {"cid": 2244})
        self.assertEqual(c.get_quote("q1"), {"quote": "exact words"})
        with self.assertRaises(emc.EntriesError):
            c.get_compound("x")
        self.assertEqual(seen[0], ("http://mock.invalid/mcp", "get_pubchem_cid", {"name": "aspirin"}))

    def test_url_required(self):
        os.environ.pop("ENTRIES_MCP_URL", None)
        with self.assertRaises(emc.EntriesError):
            emc.EntriesClient()


if __name__ == "__main__":
    unittest.main()
