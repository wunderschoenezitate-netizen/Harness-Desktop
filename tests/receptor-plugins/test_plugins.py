"""Offline regression tests for scripts/receptor-plugins (no network, no API keys)."""
import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "receptor-plugins"))

import data_card_generator as dcg  # noqa: E402
import gsc_quickwins as gsc  # noqa: E402
import guardrails as g  # noqa: E402
import reddit_radar as rr  # noqa: E402
import tiktok_feed_import as tfi  # noqa: E402
import weekly_changelog as wc  # noqa: E402

QUOTE = "BPC 157 modulated VEGFR2 expression in cultured endothelial cells."
ENTRIES = {
    "entries": [
        {"slug": "bpc-157", "name": "BPC-157", "aliases": ["BPC157"], "evidence": "Tier",
         "targets": ["VEGFR2"], "quotes": [{"text": QUOTE, "pmid": "12345678"}]},
        {"slug": "no-quote", "name": "Foopep", "evidence": "Mensch", "targets": ["X1"], "quotes": []},
    ],
    "watchlist": ["Semax", "BPC-157"],
}
POSTS = [
    {"subreddit": "Peptides", "id": "p1", "title": "Anyone read about BPC157?", "body": "curious",
     "permalink": "https://www.reddit.com/r/Peptides/comments/p1/x/"},
    {"subreddit": "Nootropics", "id": "p2", "title": "Semax thoughts", "body": "",
     "permalink": "https://www.reddit.com/r/Nootropics/comments/p2/y/"},
]


def lines(path):
    return [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines()]


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.out = Path(self._tmp.name)
        self.backlog = self.out / "BACKLOG.md"
        self.addCleanup(self._tmp.cleanup)


class GuardrailTests(unittest.TestCase):
    def rejected(self, text):
        return bool(g.check_text(text))

    def test_forbidden_terms_rejected(self):
        for bad in ["Our protocol works", "Protokoll lesen", "take 5 mg daily", "250mcg", "Dosierung beachten",
                    "run a 8 week cycle", "BPC stack", "heals your gut", "buy it here", "Rabatt sichern",
                    "affiliate link", "vendor list", "no risks", "keine Risiken", "risk-free",
                    "a good combination", "gute Kombination", "🟢", "see https://shop.example.com/x",
                    "anastrozole on cycle"]:
            self.assertTrue(self.rejected(bad), bad)

    def test_clean_and_canonical_text_passes(self):
        for ok in ["BPC-157 binds VEGFR2. Evidenztyp: Tier.", "cell cycle arrest in vitro",
                   g.RISK_NOTE_DE, g.RISK_NOTE_EN, "Mehr: https://receptorindex.com/compounds/bpc-157"]:
            self.assertEqual(g.check_text(ok), [], ok)

    def test_validate_card_requires_parity_and_valid_link_and_evidence(self):
        base = {"id": "1", "title_de": "a", "title_en": "b"}
        g.validate_card(base)
        with self.assertRaises(g.GuardrailError):
            g.validate_card({"id": "1", "title_de": "a"})
        with self.assertRaises(g.GuardrailError):
            g.validate_card({**base, "title_en": " "})
        with self.assertRaises(g.GuardrailError):
            g.validate_card({**base, "link": "https://example.com/x"})
        with self.assertRaises(g.GuardrailError):
            g.validate_card({**base, "evidence": "Human"})
        g.validate_card({**base, "evidence": "In vitro", "link": "https://receptorindex.com/a"})

    def test_backlog_never_rules_md(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                g.append_backlog(Path(d) / "RULES.md", "k", "t")
            self.assertTrue(g.append_backlog(Path(d) / "BACKLOG.md", "k", "t"))
            self.assertFalse(g.append_backlog(Path(d) / "BACKLOG.md", "k", "t"))  # dedupe


class RedditTests(Base):
    def test_reply_card_and_backlog_routing(self):
        res = rr.run(ENTRIES, POSTS, self.out, self.backlog)
        self.assertEqual(res["cards"], 1)
        card = lines(g.channel_path(self.out, "reddit-radar"))[0]
        self.assertEqual(card["kind"], "reply-draft")
        self.assertTrue(card["link"].startswith("https://receptorindex.com/"))
        self.assertIn(card["link"], card["reply_de"])
        self.assertIn(card["link"], card["reply_en"])
        self.assertNotIn("curious", json.dumps(card))  # no third-party text copied
        text = self.backlog.read_text(encoding="utf-8")
        self.assertIn("Expansion gap: 'Semax'", text)
        self.assertNotIn("BPC-157", text.split("Semax")[0].replace("# BACKLOG", ""))
        # idempotent
        res2 = rr.run(ENTRIES, POSTS, self.out, self.backlog)
        self.assertEqual((res2["cards"], res2["duplicates"], res2["backlog_items"]), (0, 1, 0))
        self.assertEqual(len(lines(g.channel_path(self.out, "reddit-radar"))), 1)

    def test_entry_with_forbidden_link_template_rejected(self):
        res = rr.run(ENTRIES, POSTS, self.out, self.backlog, link_template="https://shop.example.com/{slug}")
        self.assertEqual(res["cards"], 0)
        self.assertEqual(len(res["rejected"]), 1)

    def test_cli_with_feed(self):
        (self.out / "e.json").write_text(json.dumps(ENTRIES), encoding="utf-8")
        (self.out / "f.json").write_text(json.dumps(POSTS), encoding="utf-8")
        rc = rr.main(["--entries", str(self.out / "e.json"), "--feed", str(self.out / "f.json"),
                      "--out", str(self.out)])
        self.assertEqual(rc, 0)
        self.assertTrue(g.channel_path(self.out, "reddit-radar").exists())


class GscTests(Base):
    def rows(self):
        return {"rows": [
            {"keys": ["bpc-157 vegfr2", "https://receptorindex.com/compounds/bpc-157"], "clicks": 4,
             "impressions": 400, "ctr": 0.01, "position": 8.2},
            {"keys": ["too high", "https://receptorindex.com/a"], "clicks": 50, "impressions": 900, "ctr": 0.2, "position": 1.5},
            {"keys": ["too low imp", "https://receptorindex.com/b"], "clicks": 0, "impressions": 10, "ctr": 0.0, "position": 9},
            {"keys": ["far away", "https://receptorindex.com/c"], "clicks": 0, "impressions": 500, "ctr": 0.0, "position": 35},
            {"keys": ["buy bpc-157", "https://receptorindex.com/d"], "clicks": 1, "impressions": 800, "ctr": 0.001, "position": 6},
        ]}

    def test_striking_distance_cards(self):
        res = gsc.run(self.rows(), self.out)
        self.assertEqual(res["cards"], 1)
        self.assertEqual(len(res["rejected"]), 1)  # shop-cue query rejected, not rewritten
        card = lines(g.channel_path(self.out, "seo-stats"))[0]
        self.assertEqual(card["query"], "bpc-157 vegfr2")
        self.assertEqual(card["position"], 8.2)
        self.assertEqual(card["impressions"], 400)
        self.assertIn("8.2", card["action_de"])
        self.assertIn("action_en", card)

    def test_cli_fixture(self):
        p = self.out / "gsc.json"
        p.write_text(json.dumps(self.rows()), encoding="utf-8")
        self.assertEqual(gsc.main(["--input", str(p), "--out", str(self.out)]), 0)
        self.assertEqual(len(lines(g.channel_path(self.out, "seo-stats"))), 1)


class DataCardTests(Base):
    def test_png_dimensions_colors_and_caption(self):
        res = dcg.run(ENTRIES, self.out, self.backlog)
        self.assertEqual(res["cards"], 1)
        png = self.out / "data-cards" / "bpc-157-1.png"
        with Image.open(png) as im:
            self.assertEqual(im.size, (1080, 1350))
            self.assertEqual(im.convert("RGB").getpixel((5, 5)), (0xF7, 0xF6, 0xF2))
        card = lines(g.channel_path(self.out, "data-cards"))[0]
        self.assertIn(QUOTE, card["caption_de"])
        self.assertIn(QUOTE, card["caption_en"])
        self.assertIn(g.RISK_NOTE_DE, card["caption_de"])
        self.assertIn(g.RISK_NOTE_EN, card["caption_en"])
        self.assertEqual(card["pmid"], "12345678")
        self.assertEqual(card["evidence"], "Tier")

    def test_missing_quote_goes_to_backlog_not_card(self):
        dcg.run(ENTRIES, self.out, self.backlog)
        text = self.backlog.read_text(encoding="utf-8")
        self.assertIn("[ri:datacard-no-quote]", text)
        self.assertFalse((self.out / "data-cards" / "no-quote-1.png").exists())

    def test_missing_pmid_no_card(self):
        doc = {"entries": [{"slug": "x", "name": "X", "evidence": "Tier", "targets": ["T"],
                            "quotes": [{"text": "something", "pmid": ""}]}]}
        res = dcg.run(doc, self.out, self.backlog)
        self.assertEqual(res["cards"], 0)
        self.assertIn("datacard-x", self.backlog.read_text(encoding="utf-8"))

    def test_forbidden_quote_rejected_and_no_png(self):
        doc = {"entries": [{"slug": "y", "name": "Y", "evidence": "Mensch", "targets": ["T"],
                            "quotes": [{"text": "Patients received 5 mg per day.", "pmid": "99"}]}]}
        res = dcg.run(doc, self.out, self.backlog)
        self.assertEqual(res["cards"], 0)
        self.assertEqual(len(res["rejected"]), 1)
        self.assertFalse((self.out / "data-cards" / "y-1.png").exists())
        self.assertIn("rejected by guardrails", self.backlog.read_text(encoding="utf-8"))

    def test_unknown_evidence_label_goes_to_backlog(self):
        doc = {"entries": [{"slug": "z", "name": "Z", "evidence": "Human", "targets": ["T"],
                            "quotes": [{"text": "ok", "pmid": "5"}]}]}
        self.assertEqual(dcg.run(doc, self.out, self.backlog)["cards"], 0)
        self.assertIn("evidence label", self.backlog.read_text(encoding="utf-8"))

    def test_overlong_quote_not_truncated(self):
        doc = {"entries": [{"slug": "l", "name": "L", "evidence": "Tier", "targets": ["T"],
                            "quotes": [{"text": "word " * 600, "pmid": "7"}]}]}
        res = dcg.run(doc, self.out, self.backlog)
        self.assertEqual(res["cards"], 0)
        self.assertFalse(g.channel_path(self.out, "data-cards").exists())


class ChangelogTests(Base):
    COMMITS = [
        {"hash": "a1", "subject": "feat(ui): add channel list"},
        {"hash": "a2", "subject": "fix: crash on empty feed"},
        {"hash": "a3", "subject": "feat: new ACP protocol bridge"},
        {"hash": "a4", "subject": "chore: bump deps"},
    ]

    def test_markdown_and_thread(self):
        res = wc.run(self.COMMITS, self.out, today=dt.date(2026, 12, 13))
        self.assertEqual(res["cards"], 1)
        self.assertEqual(res["excluded_by_guardrails"], 1)
        md = (self.out / "changelog" / "2026-W50.md").read_text(encoding="utf-8")
        self.assertIn("ui: add channel list", md)
        self.assertNotIn("protocol", md.lower())
        card = lines(g.channel_path(self.out, "changelog"))[0]
        self.assertEqual(len(card["thread_de"]), len(card["thread_en"]))
        self.assertTrue(all(len(t) <= 280 for t in card["thread_de"] + card["thread_en"]))

    def test_gemini_without_key_falls_back(self):
        import os
        os.environ.pop("GEMINI_API_KEY", None)
        res = wc.run(self.COMMITS, self.out, today=dt.date(2026, 12, 13), use_gemini=True)
        self.assertEqual(res["cards"], 1)

    def test_cli_commits_file(self):
        p = self.out / "c.json"
        p.write_text(json.dumps(self.COMMITS), encoding="utf-8")
        self.assertEqual(wc.main(["--commits", str(p), "--out", str(self.out)]), 0)
        self.assertTrue(g.channel_path(self.out, "changelog").exists())


class FeedImportTests(Base):
    EXPORT = {"items": [
        {"id": "111", "url": "https://www.tiktok.com/@a/video/111", "author": "@alice",
         "caption": "my thoughts on BPC157 and VEGFR2"},
        {"id": "222", "url": "https://www.tiktok.com/@b/video/222", "author": "bob",
         "caption": "BPC-157 buy now with discount code"},
        {"id": "333", "url": "https://www.tiktok.com/@c/video/333", "author": "c", "caption": "5 mg daily"},
        {"caption": "no id"},
    ]}

    def test_import(self):
        res = tfi.run(self.EXPORT, self.out, ENTRIES["entries"])
        self.assertEqual(res["cards"], 1)
        self.assertEqual(len(res["rejected"]), 2)
        self.assertEqual(res["invalid"], 1)
        card = lines(g.channel_path(self.out, "data-cards"))[0]
        self.assertEqual(card["kind"], "feed-import")
        self.assertEqual(card["slug"], "bpc-157")
        self.assertEqual(card["status"], "needs-review")
        self.assertNotIn("my thoughts", json.dumps(card))  # caption not copied
        self.assertIn("BPC-157", card["body_en"])
        self.assertEqual(tfi.run(self.EXPORT, self.out, ENTRIES["entries"])["duplicates"], 1)

    def test_cli_list_shape(self):
        p = self.out / "x.json"
        p.write_text(json.dumps(self.EXPORT["items"][:1]), encoding="utf-8")
        self.assertEqual(tfi.main(["--export", str(p), "--out", str(self.out)]), 0)
        self.assertEqual(len(lines(g.channel_path(self.out, "data-cards"))), 1)


if __name__ == "__main__":
    unittest.main()
