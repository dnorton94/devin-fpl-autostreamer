import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import fpl_engine
import news
import twitch_chat


class TestFactLogAndDeduplication(unittest.TestCase):
    def test_canonical_fact_id_normalizes(self):
        self.assertEqual(
            fpl_engine.canonical_fact_id("Transfers_In", 8, 42),
            "transfers_in:8:42",
        )

    def test_fact_log_exact_and_covers_persist(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "said.jsonl"
            log = fpl_engine.FactLog(path)
            log.remember("status:most_bought:8:42", "Cherki most bought", "https://example.com", covers=["transfers_in:8:42"])
            self.assertTrue(log.has("status:most_bought:8:42"))
            self.assertTrue(log.has("transfers_in:8:42"))
            self.assertFalse(log.has("transfers_in:8:99"))

            reloaded = fpl_engine.FactLog(path)
            self.assertTrue(reloaded.has("transfers_in:8:42"))

    def test_drain_inbox_and_covers(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            inbox = tmp_path / "inbox"
            done = tmp_path / "done"
            inbox.mkdir()
            (inbox / "01_chat.json").write_text(
                json.dumps({
                    "fact_id": "inbox:semenyo",
                    "title": "Team news",
                    "evidence": "Semenyo ruled out",
                    "analysis": "Semenyo is out with a knee injury.",
                    "covers": ["availability:101:"],
                }),
                encoding="utf-8",
            )
            log = fpl_engine.FactLog(tmp_path / "said.jsonl")
            with mock.patch.object(fpl_engine, "STATE_DIR", tmp_path), \
                 mock.patch.object(fpl_engine, "INBOX_DIR", inbox), \
                 mock.patch.object(fpl_engine, "DONE_DIR", done), \
                 mock.patch.object(fpl_engine, "PAUSE_FILE", tmp_path / "PAUSE"):
                aired = fpl_engine.drain_inbox(log, dry_run=True)
            self.assertEqual(aired, 1)
            self.assertTrue((done / "01_chat.json").is_file())
            self.assertTrue(log.has("availability:101:abc"))


class TestFixtureBeats(unittest.TestCase):
    def test_null_scores_after_kickoff_default_to_zero(self):
        fix = {
            "id": 70,
            "started": True,
            "finished": False,
            "team_h": 1,
            "team_a": 2,
            "team_h_score": None,
            "team_a_score": None,
            "minutes": 2,
        }
        beat = fpl_engine.build_fixture_beat(fix, {1: "Man City", 2: "Ipswich"}, 7)
        self.assertIsNotNone(beat)
        self.assertIn("0 - 0", beat["evidence"])
        self.assertNotIn("None", beat["analysis"])
        self.assertIn("Both defences still hold clean sheets", beat["analysis"])

    def test_away_goal_removes_home_clean_sheet(self):
        fix = {
            "id": 71,
            "started": True,
            "finished": False,
            "team_h": 3,
            "team_a": 4,
            "team_h_score": 0,
            "team_a_score": 2,
            "minutes": 54,
        }
        beat = fpl_engine.build_fixture_beat(fix, {3: "Everton", 4: "Chelsea"}, 7)
        self.assertIn("Everton's clean sheet is gone", beat["analysis"])


class TestNewsEngine(unittest.TestCase):
    def test_offtopic_filter(self):
        self.assertTrue(news.is_offtopic("Heavyweight boxing clash announced for Wembley"))
        self.assertTrue(news.is_offtopic("Championship side Leeds face tough run"))
        self.assertFalse(news.is_offtopic("Arsenal midfielder Saka returns to training"))

    def test_similar_headline_dedup(self):
        seen = [news.content_words("Haaland scores hat-trick as Manchester City beat Aston Villa")]
        self.assertTrue(
            news.is_similar_headline("Manchester City beat Aston Villa after Haaland hat-trick", seen)
        )
        self.assertFalse(news.is_similar_headline("Chelsea sign new goalkeeper before deadline", seen))

    def test_player_matching_uses_element_id_and_team_context(self):
        players = {
            10: {"id": 10, "first_name": "Josh", "second_name": "Dasilva", "web_name": "Dasilva", "team": 1, "selected_by_percent": "0.1"},
            20: {"id": 20, "first_name": "Jay", "second_name": "Dasilva", "web_name": "Dasilva", "team": 2, "selected_by_percent": "1.3"},
        }
        teams = {1: "Brentford", 2: "Coventry"}
        eng = news.NewsEngine(players, teams, my_squad_ids={20})
        text = "Coventry defender Dasilva impressed in training ahead of the weekend."
        tids = eng.match_team_ids(text)
        pids = eng.match_player_ids(text, tids)
        self.assertEqual(tids, [2])
        self.assertEqual(pids, [20])

    def test_extract_article_and_rss(self):
        xml = """<rss><channel><item>
            <title>Foden shines in win</title>
            <link>https://www.skysports.com/football/news/123?utm=1</link>
            <description>Phil Foden scored twice.</description>
            <pubDate>Fri, 18 Dec 2026 00:00:00 GMT</pubDate>
        </item></channel></rss>"""
        items = news.parse_rss_items(xml, "Sky Sports", max_age_seconds=86400, now=1797553000)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["link"], "https://www.skysports.com/football/news/123")

        h1, paras = news.extract_article(
            "<html><body><h1>Foden shines</h1><p>Short</p>"
            "<p>Phil Foden scored a brilliant second-half winner for Manchester City on Tuesday night.</p></body></html>"
        )
        self.assertEqual(h1, "Foden shines")
        self.assertEqual(len(paras), 1)


class TestTwitchChat(unittest.TestCase):
    def test_parse_privmsg_and_spam_filter(self):
        parsed = twitch_chat.parse_privmsg(":fan123!fan123@fan123.tmi.twitch.tv PRIVMSG #dominiconorton :Captain Haaland or Salah?")
        self.assertEqual(parsed, ("fan123", "Captain Haaland or Salah?"))
        self.assertFalse(twitch_chat.is_spam(*parsed))
        self.assertTrue(twitch_chat.is_spam("bot99", "Best viewers on streamboo . com"))


if __name__ == "__main__":
    unittest.main()
