"""Checks against the real snapshot in data/recalls.db.

The fixture tests prove the logic; these prove it holds on real CPSC text, which is where v0.4
went wrong (its tests passed while paging on real data silently dropped rows). Every answer is
compared with a direct SQL query written independently of the server code. Runs on a temporary
copy, so the snapshot is never modified.
"""
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from recalls_server import db, limits, quality, tools  # noqa: E402

SNAPSHOT = db.DEFAULT_DB


@unittest.skipUnless(os.path.exists(SNAPSHOT), "data/recalls.db is not present")
class RealDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.path = os.path.join(cls.tmp.name, "recalls.db")
        shutil.copy(SNAPSHOT, cls.path)
        os.environ["RECALLS_DB"] = cls.path
        cls.con = sqlite3.connect(cls.path)

    @classmethod
    def tearDownClass(cls):
        cls.con.close()
        os.environ.pop("RECALLS_DB", None)
        cls.tmp.cleanup()

    def sql(self, statement, *params):
        return self.con.execute(statement, params).fetchall()

    def walk(self, tool, **kwargs):
        seen, cursor = [], 0
        while True:
            out = tool(cursor=cursor, **kwargs)
            self.assertLessEqual(limits.sent_size(out), limits.MAX_RESPONSE_CHARS)
            seen += [r["recall_number"] for r in out["results"]]
            if "next_cursor" not in out:
                return seen, out["total"]
            cursor = out["next_cursor"]

    def test_paging_reaches_every_recall_and_stays_under_the_size_cap(self):
        everything = sorted(n for (n,) in self.sql("SELECT recall_number FROM recalls"))
        for kwargs in ({}, {"limit": 50}, {"sort": "units"}):
            with self.subTest(**kwargs):
                seen, total = self.walk(tools.search_recalls, **kwargs)
                self.assertEqual(total, len(everything))
                self.assertEqual(sorted(seen), everything)

    def test_paging_a_filtered_search_reaches_every_match(self):
        expected = sorted(n for (n,) in self.sql(
            "SELECT recall_number FROM recalls WHERE recall_date LIKE '2025%' AND "
            "(title LIKE '%fire%' OR product_name LIKE '%fire%' OR hazard LIKE '%fire%' OR sold_at LIKE '%fire%')"))
        seen, total = self.walk(tools.search_recalls, query="fire", year=2025)
        self.assertEqual((sorted(seen), total), (expected, len(expected)))

    def test_year_counts_follow_the_announcement_date(self):
        by_year = dict(self.sql("SELECT CAST(substr(recall_date, 1, 4) AS INTEGER), COUNT(*) FROM recalls GROUP BY 1"))
        for year, expected in by_year.items():
            with self.subTest(year=year):
                self.assertEqual(tools.count_recalls(year=year)["count"], expected)
                self.assertEqual(tools.search_recalls(year=year)["total"], expected)
        self.assertEqual(sum(by_year.values()), tools.count_recalls()["count"])

    def test_calendar_and_fiscal_year_really_differ(self):
        # The reason the old prefix filter was wrong: 341 fiscal-2025 recalls, 411 announced in 2025.
        self.assertNotEqual(tools.count_recalls(year=2025)["count"], tools.count_recalls(fiscal_year=2025)["count"])
        (prefix,) = self.sql("SELECT COUNT(*) FROM recalls WHERE recall_number LIKE '25%'")[0]
        self.assertEqual(tools.count_recalls(fiscal_year=2025)["count"], prefix)

    def test_unit_totals_match_sql(self):
        for year, units, recalls in self.sql(
                "SELECT CAST(substr(recall_date, 1, 4) AS INTEGER), SUM(units), COUNT(*) FROM recalls GROUP BY 1"):
            with self.subTest(year=year):
                out = tools.total_units(year=year)
                self.assertEqual((out["total_units"], out["recalls_counted"]), (units, recalls))
                top = self.sql("SELECT recall_number, units FROM recalls WHERE recall_date LIKE ? "
                               "ORDER BY units DESC LIMIT 1", f"{year}%")[0]
                self.assertEqual((out["largest"][0]["recall_number"], out["largest"][0]["units"]), top)
        (grand,) = self.sql("SELECT SUM(units) FROM recalls")[0]
        self.assertEqual(tools.total_units()["total_units"], grand)

    def test_retailer_matching_agrees_with_a_plain_substring_where_it_should(self):
        rows = self.sql("SELECT recall_number, lower(sold_at) FROM recalls")
        for retailer, needles in (("Amazon", ("amazon",)), ("Walmart", ("walmart", "wal-mart")),
                                  ("Costco", ("costco",)), ("Wayfair", ("wayfair",)), ("Temu", ("temu",))):
            with self.subTest(retailer=retailer):
                expected = sorted(n for n, text in rows if any(needle in text for needle in needles))
                seen, total = self.walk(tools.recalls_sold_at, retailer=retailer)
                self.assertEqual((sorted(seen), total), (expected, len(expected)))
                units = tools.total_units(retailer=retailer)
                self.assertEqual(units["recalls_counted"], len(expected))

    def test_every_retailer_match_contains_the_name(self):
        rows = dict(self.sql("SELECT recall_number, lower(sold_at) FROM recalls"))
        for retailer, core in (("Target", "target"), ("Lowe's", "lowe"), ("Home Depot", "depot"),
                               ("T.J. Maxx", "maxx"), ("Kohl's", "kohl"), ("Best Buy", "best")):
            with self.subTest(retailer=retailer):
                seen, _ = self.walk(tools.recalls_sold_at, retailer=retailer)
                self.assertTrue(seen)
                self.assertEqual([n for n in seen if core not in rows[n]], [])

    def test_long_lists_page_to_the_end_under_the_size_cap(self):
        import datetime as dt
        today = dt.date(2026, 11, 20)
        (expected,) = self.sql("SELECT COUNT(*) FROM recalls WHERE recall_date >= '2025-11-20'")[0]
        seen, total = self.walk(tools.recent_recalls, days=365, limit=50, today=today)  # walk() checks every page's size
        self.assertEqual((len(set(seen)), total), (expected, expected))

    def test_names_that_are_also_ordinary_words_do_not_match_prose(self):
        # Found in review: "at Home Depot" is not At Home, AliExpress is not Express.
        at_home, _ = self.walk(tools.recalls_sold_at, retailer="At Home")
        self.assertEqual(sorted(at_home), ["24284", "26479"])
        express, _ = self.walk(tools.recalls_sold_at, retailer="Express")
        aliexpress, _ = self.walk(tools.recalls_sold_at, retailer="AliExpress")
        self.assertFalse(set(express) & set(aliexpress))
        self.assertEqual(len(aliexpress), 14)

    def test_recent_window_matches_sql(self):
        import datetime as dt
        today = dt.date(2026, 11, 20)
        (expected,) = self.sql("SELECT COUNT(*) FROM recalls WHERE recall_date >= '2026-10-21'")[0]
        seen, total = self.walk(tools.recent_recalls, days=30, today=today)
        self.assertEqual((len(set(seen)), total), (expected, expected))

    def test_stored_units_equal_the_first_figure_unless_flagged(self):
        # The total is only as good as the loader's parse. Any row where the stored number is not
        # the first figure in the text must be one the undercount caveat already names.
        unflagged = []
        for number, text, units in self.sql("SELECT recall_number, units_text, units FROM recalls"):
            first = re.search(r"\d[\d,]*", text or "")
            parsed = int(first.group(0).replace(",", "")) if first else None
            ok = parsed == units and not re.match(r"\D*\d[\d,]*,\s+\d", text or "")
            if not ok and quality.INCOMPLETE not in quality.units_flags(text):
                unflagged.append((number, units, text))
        self.assertEqual(unflagged, [])

    def test_every_tool_answer_fits_the_size_cap(self):
        answers = [
            tools.count_recalls(year=2025), tools.total_units(), tools.total_units(year=2024),
            tools.total_units(retailer="Amazon"), tools.recalls_sold_at("Amazon", limit=50),
            tools.recalls_sold_at("Walmart", limit=50), tools.recent_recalls(365, limit=50),
            tools.search_recalls("Amazon", limit=50), tools.server_status(), tools.get_recall("27-010"),
        ]
        for out in answers:
            self.assertLessEqual(limits.sent_size(out), limits.MAX_RESPONSE_CHARS)


@unittest.skipUnless(os.path.exists(SNAPSHOT), "data/recalls.db is not present")
class SnapshotFindings(unittest.TestCase):
    """What is wrong with this particular snapshot, pinned so the note's claims can be re-run.

    These describe the data, not the code. Each was confirmed by hand against the recall's page
    on cpsc.gov. Delete this class once the loader is fixed and the snapshot is reloaded.
    """

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.path = os.path.join(cls.tmp.name, "recalls.db")
        shutil.copy(SNAPSHOT, cls.path)
        os.environ["RECALLS_DB"] = cls.path

    @classmethod
    def tearDownClass(cls):
        os.environ.pop("RECALLS_DB", None)
        cls.tmp.cleanup()

    def test_load_log_is_green_but_the_data_stopped(self):
        status = tools.server_status()
        self.assertEqual(status["last_load_status"], "ok")
        self.assertEqual(status["newest_recall"], "2026-11-05")
        self.assertGreater(status["last_load_at"], "2026-11-19")
        self.assertEqual(status["unseen_upserts"], 19)  # rows the log claims after 2026-11-06

    def test_two_recalls_carry_the_previous_recalls_retailer(self):
        doubts = {d["recall_number"]: d for d in db.sold_at_doubts(db.Scope())}
        # cpsc.gov: 25-351 was sold "Online at www.walmart.com"; the snapshot says Amazon.
        self.assertIn("Amazon", doubts["25351"]["sold_at"])
        self.assertIn("Walmart.com", doubts["25351"]["title"])
        # cpsc.gov: 26-104 was sold on Amazon for about $15; the snapshot says mower dealers.
        self.assertIn("Spartan dealers", doubts["26104"]["sold_at"])
        self.assertEqual(len(doubts), 27)

    def test_one_units_figure_is_misparsed(self):
        # cpsc.gov prints "About 17, 370" (their typo) for 24-018; the loader stored 17.
        recall = tools.get_recall("24-018")
        self.assertEqual((recall["units"], recall["units_text"][:13]), (17, "About 17, 370"))
        undercounts = next(c for c in tools.total_units(year=2023)["caveats"] if c["issue"] == "undercount")
        self.assertIn("24018", [e["recall_number"] for e in undercounts["examples"]])


if __name__ == "__main__":
    unittest.main()
