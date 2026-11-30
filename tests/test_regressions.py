"""Tests for the faults found while taking over the server, and for the two new tools.

These cover behaviour v0.4 got wrong or did not have. They run on the small fixture plus
EDGE_ROWS, which are shaped like the awkward rows in the real snapshot.
"""
import datetime as dt
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from recalls_server import limits, matching, quality, tools  # noqa: E402
from tests import fixture  # noqa: E402

UTC = dt.timezone.utc
# The fixture's newest recall is 2026-03-20 and its last load ran 2026-03-25T02:00Z.
JUST_AFTER_LOAD = dt.datetime(2026, 3, 26, 0, 0, tzinfo=UTC)
WEEKS_LATER = dt.datetime(2026, 4, 20, 9, 0, tzinfo=UTC)


class FixtureCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "recalls.db")
        fixture.build(self.path, fixture.ROWS + fixture.EDGE_ROWS)
        os.environ["RECALLS_DB"] = self.path
        clock = mock.patch.object(tools, "now", return_value=JUST_AFTER_LOAD)
        clock.start()
        self.addCleanup(clock.stop)

    def tearDown(self):
        os.environ.pop("RECALLS_DB", None)
        self.tmp.cleanup()


class YearTests(FixtureCase):
    def test_year_is_the_calendar_year_of_the_announcement(self):
        # 26-001 was announced in October 2025: fiscal 2026, calendar 2025.
        numbers = [r["recall_number"] for r in tools.search_recalls(year=2025)["results"]]
        self.assertEqual(sorted(numbers), ["25201", "25202", "26001"])
        self.assertEqual(tools.count_recalls(year=2025)["count"], 3)

    def test_fiscal_year_keeps_the_recall_number_meaning(self):
        self.assertEqual(tools.count_recalls(fiscal_year=2025)["count"], 2)
        self.assertEqual(tools.count_recalls(fiscal_year=2026)["count"], 16)

    def test_answer_says_which_year_it_used(self):
        self.assertIn("calendar", tools.count_recalls(year=2025)["scope"]["year_means"])
        self.assertIn("October 2025", tools.count_recalls(fiscal_year=2026)["scope"]["fiscal_year_means"])

    def test_two_digit_year_is_refused_not_guessed(self):
        with self.assertRaises(ValueError):
            tools.count_recalls(year=25)


class PagingTests(FixtureCase):
    def walk(self, **kwargs):
        seen, cursor, trimmed_pages = [], 0, 0
        while True:
            out = tools.search_recalls(cursor=cursor, **kwargs)
            self.assertLessEqual(limits.sent_size(out), limits.MAX_RESPONSE_CHARS)
            self.assertEqual(out["returned"], len(out["results"]))
            trimmed_pages += "trimmed" in out
            seen += [r["recall_number"] for r in out["results"]]
            if "next_cursor" not in out:
                return seen, out["total"], trimmed_pages
            cursor = out["next_cursor"]

    def test_paging_reaches_every_row_when_pages_are_trimmed(self):
        # v0.4 advanced the cursor by `limit` even when the size cap had dropped rows from the page.
        with mock.patch.object(limits, "MAX_RESPONSE_CHARS", 3_500):
            seen, total, trimmed_pages = self.walk(limit=10)
        self.assertGreater(trimmed_pages, 0, "the cap should have trimmed at least one page")
        self.assertEqual(total, 18)
        self.assertEqual(sorted(seen), sorted(set(seen)))
        self.assertEqual(len(seen), 18)

    def test_paging_always_moves_forward(self):
        # A budget too small for even one row must not return an empty page with the same cursor.
        seen, cursor = [], 0
        with mock.patch.object(limits, "MAX_RESPONSE_CHARS", 10):
            for _ in range(30):
                out = tools.search_recalls(cursor=cursor, limit=10)
                seen += [r["recall_number"] for r in out["results"]]
                if "next_cursor" not in out:
                    break
                self.assertGreater(out["next_cursor"], cursor)
                cursor = out["next_cursor"]
        self.assertEqual(len(set(seen)), 18)

    def test_sort_by_units_puts_the_largest_first_and_still_pages(self):
        seen, _, _ = self.walk(limit=5, sort="units")
        self.assertEqual(seen[0], "26003")
        self.assertEqual(len(set(seen)), 18)

    def test_unknown_sort_is_an_error(self):
        with self.assertRaises(ValueError):
            tools.search_recalls(sort="biggest")

    def test_like_wildcards_are_literal(self):
        self.assertEqual(tools.count_recalls("%")["count"], 0)
        self.assertEqual(tools.count_recalls("_")["count"], 0)

    def test_recent_stays_under_the_cap_with_its_extra_fields(self):
        with mock.patch.object(limits, "MAX_RESPONSE_CHARS", 3_500):
            out = tools.recent_recalls(365, limit=50, today=dt.date(2026, 3, 25))
            self.assertIn("trimmed", out)
            self.assertLessEqual(limits.sent_size(out), 3_500)

    def test_recent_reports_the_true_total_and_pages(self):
        # v0.4 reported `count` as the rows on the page, capped at 50.
        first = tools.recent_recalls(365, limit=5, today=dt.date(2026, 3, 25))
        self.assertEqual((first["total"], first["count"], first["returned"]), (17, 17, 5))
        second = tools.recent_recalls(365, limit=5, cursor=first["next_cursor"], today=dt.date(2026, 3, 25))
        self.assertFalse({r["recall_number"] for r in first["results"]} & {r["recall_number"] for r in second["results"]})
        self.assertEqual(first["scope"]["announced"], {"from": "2025-03-25", "to": "2026-03-25"})


class NoteTests(FixtureCase):
    def notes_table(self):
        con = sqlite3.connect(self.path)
        try:
            return con.execute("SELECT recall_number, body FROM notes ORDER BY id").fetchall()
        finally:
            con.close()

    def test_note_added_with_a_dash_shows_on_the_recall(self):
        # v0.4 stored "26-101" as typed; get_recall looked for "26101" and found nothing.
        saved = tools.add_note("26-101", "Legal is reviewing our listings.")
        self.assertEqual((saved["saved"], saved["recall_number"]), (True, "26101"))
        self.assertEqual([n["body"] for n in tools.get_recall("26-101")["notes"]], ["Legal is reviewing our listings."])

    def test_note_on_a_recall_that_does_not_exist_is_refused(self):
        out = tools.add_note("99-999", "Nobody will ever see this.")
        self.assertFalse(out["saved"])
        self.assertIn("99-999", out["error"])
        self.assertEqual(self.notes_table(), [])

    def test_every_note_is_kept_under_the_stored_number(self):
        # The same wording weeks apart is two real notes; nothing is dropped as a duplicate.
        tools.add_note("26101", "Checked: no matching listings.", author="agent:a")
        tools.add_note("26-101", "Checked: no matching listings.", author="agent:a")
        self.assertEqual(self.notes_table(), [("26101", "Checked: no matching listings.")] * 2)

    def test_notes_saved_with_a_dash_by_the_old_version_are_shown(self):
        con = sqlite3.connect(self.path)
        con.execute("INSERT INTO notes (recall_number, author, body, created_at) VALUES ('26-102', 'agent', 'old note', '2026-03-01T00:00:00Z')")
        con.commit()
        con.close()
        self.assertEqual([n["body"] for n in tools.get_recall("26102")["notes"]], ["old note"])

    def test_overlong_note_is_refused(self):
        self.assertFalse(tools.add_note("26101", "x" * (tools.MAX_NOTE_CHARS + 1))["saved"])


class SoldAtTests(FixtureCase):
    def numbers(self, retailer, **kwargs):
        return sorted(r["recall_number"] for r in tools.recalls_sold_at(retailer, **kwargs)["results"])

    def test_matches_the_sold_at_text_not_the_title(self):
        # 26-002 is titled "Walmart Recalls ..." but was sold on Amazon.
        self.assertEqual(self.numbers("Walmart"), ["25201", "26003", "26106"])
        self.assertIn("26002", self.numbers("Amazon"))
        self.assertEqual(tools.count_recalls("Walmart")["count"], 4)  # free-text search is looser, by design

    def test_spelling_variants_are_one_retailer(self):
        self.assertEqual(self.numbers("Amazon"), self.numbers("amazon.com"))
        self.assertEqual(self.numbers("Wal-Mart"), self.numbers("Walmart"))
        self.assertEqual(self.numbers("TJ Maxx"), ["26004", "26005"])
        self.assertEqual(self.numbers("Kohls"), self.numbers("Kohl's"))
        self.assertEqual(self.numbers("Lowes"), ["26001"])

    def test_whole_names_only(self):
        # "targeted online ads" is not Target; "atwww.Target.com" (missing space) is.
        self.assertEqual(self.numbers("Target"), ["26003", "26102"])

    def test_year_and_days_narrow_the_list(self):
        self.assertEqual(self.numbers("Amazon", year=2025), ["25202"])
        self.assertEqual(self.numbers("Amazon", days=30, today=dt.date(2026, 3, 25)), ["26002", "26105"])

    def test_total_is_the_count_and_the_rule_is_stated(self):
        out = tools.recalls_sold_at("Amazon")
        self.assertEqual(out["total"], 4)
        self.assertIn("sold at", out["scope"]["sold_at_means"])

    def test_doubtful_sold_at_text_is_reported_both_ways(self):
        # 26-005 carries 26-004's sold-at text. It shows under TJ Maxx though it may not belong,
        # and is missing from Walmart though its title says "Sold Exclusively on Walmart.com".
        tjmaxx = tools.recalls_sold_at("TJ Maxx")["sold_at_doubts"]
        self.assertEqual([e["recall_number"] for e in tjmaxx["included_but_doubtful"]["examples"]], ["26005"])
        walmart = tools.recalls_sold_at("Walmart")["sold_at_doubts"]
        self.assertEqual([e["recall_number"] for e in walmart["left_out_but_name_the_retailer_elsewhere"]["examples"]], ["26005"])
        self.assertNotIn("sold_at_doubts", tools.recalls_sold_at("Costco"))

    def test_unknown_retailer_gets_a_hint_and_a_blank_one_is_an_error(self):
        out = tools.recalls_sold_at("Nonesuch Mart")
        self.assertEqual(out["total"], 0)
        self.assertIn("hint", out)
        with self.assertRaises(ValueError):
            tools.recalls_sold_at("  ")

    def test_a_list_of_retailers_is_refused_not_answered_for_the_first_one(self):
        for several in ("Amazon.com and Walmart.com", "Costco / Sam's Club", "Amazon, Walmart", "Target or Walmart"):
            with self.subTest(retailer=several), self.assertRaises(ValueError):
                tools.recalls_sold_at(several)
        self.assertEqual(tools.recalls_sold_at("T.J. Maxx")["total"], 2)  # dots in a name are not a list


class MatchingTests(unittest.TestCase):
    def test_retailer_matching_rules(self):
        cases = [
            ("Online at Amazon.com from May 2025", "Amazon", True),
            ("Online exclusively atwww.Amazon.com from May 2023", "amazon", True),
            ("Online atAmazon.com from December 2022", "Amazon", True),
            ("www.amazon.com, www.walmart.com and www.target.com", "Target", True),
            ("Wal-Mart stores nationwide", "Walmart", True),
            ("Sam's Club stores nationwide", "Walmart", False),
            ("Sam’s Club stores nationwide", "Sams Club", True),
            ("TJMaxx, Marshalls and Sierra stores", "T.J. Maxx", True),
            ("Marshalls and T.J. Maxx stores nationwide", "tjmaxx", True),
            ("Kohl's, Macy's and Dillard's", "Kohls", True),
            ("HomeDepot.com and Lowes.com", "Home Depot", True),
            ("Online at eBay.com", "ebay", True),
            ("Bed Bath & Beyond stores", "Bed Bath Beyond", True),
            ("Bed Bath and Beyond stores", "Bed Bath & Beyond", True),
            ("Barnes & Noble stores", "Barnes and Noble", True),
            ("The Home Depot, Lowe's and Menards", "Home Depot", True),
            ("Home Depot stores nationwide", "The Home Depot", True),
            ("Tractor Supply stores nationwide", "Tractor Supply Co.", True),
            ("Costco stores nationwide", "Costco Wholesale", True),
            ("At Home stores nationwide", "At Home", True),
            ("online at walmart.com from May 2024", "Walmart", True),
            # Written as prose, or part of a longer name: not the retailer.
            ("Online at Home Depot.com, Lowes.com", "At Home", False),
            ("showrooms and at home, boat and RV shows", "At Home", False),
            ("Sam's Club and other home goods stores", "HomeGoods", False),
            ("Online at AliExpress.com from March 2024", "Express", False),
            ("Online at eBay.com", "Bay", False),
            ("Sold through targeted online ads", "Target", False),
            ("Flower shops nationwide", "Lowe's", False),
            ("", "Amazon", False),
            (None, "Amazon", False),
            ("Amazon.com", "", False),
        ]
        for text, retailer, expected in cases:
            with self.subTest(text=text, retailer=retailer):
                self.assertEqual(matching.matches(text, retailer), expected)


class UnitsTests(FixtureCase):
    def test_totals_for_a_year_and_for_a_retailer(self):
        year = tools.total_units(year=2025)
        self.assertEqual((year["total_units"], year["recalls_counted"]), (7_100, 3))
        amazon = tools.total_units(retailer="Amazon")
        self.assertEqual((amazon["total_units"], amazon["recalls_counted"]), (900 + 4_000 + 3_300 + 9_000, 4))
        both = tools.total_units(year=2026, retailer="Amazon")
        self.assertEqual(both["total_units"], 4_000 + 3_300 + 9_000)

    def test_total_agrees_with_count_for_the_same_scope(self):
        for kwargs in ({}, {"year": 2026}, {"fiscal_year": 2026}, {"query": "fire"}):
            with self.subTest(**kwargs):
                self.assertEqual(tools.total_units(**kwargs)["recalls_counted"], tools.count_recalls(**kwargs)["count"])

    def test_largest_answers_which_recall_covered_the_most_units(self):
        largest = tools.total_units(year=2026)["largest"]
        self.assertEqual((largest[0]["recall_number"], largest[0]["units"]), ("26003", 75_400))
        self.assertEqual([r["units"] for r in largest], sorted((r["units"] for r in largest), reverse=True))

    def test_caveats_name_the_recalls_the_stored_figure_gets_wrong(self):
        caveats = {c["issue"]: c for c in tools.total_units()["caveats"]}
        # 26-003 lists two figures; 26-009 is CPSC's "17, 370" typo stored as 17.
        self.assertEqual(sorted(e["recall_number"] for e in caveats["undercount"]["examples"]), ["26003", "26009"])
        self.assertEqual([e["recall_number"] for e in caveats["possible double count"]["examples"]], ["26004"])
        self.assertEqual(caveats["possible double count"]["units_in_these_recalls"], 2_000)
        self.assertEqual(caveats["US only"]["recalls"], 1)
        self.assertNotIn("per recall, not per retailer", caveats)

    def test_retailer_totals_say_they_are_per_recall(self):
        issues = [c["issue"] for c in tools.total_units(retailer="Walmart")["caveats"]]
        self.assertIn("per recall, not per retailer", issues)

    def test_units_flags(self):
        cases = {
            "About 2,650": [],
            "1,770,000 (In addition, about 13,054 were sold in Canada)": [quality.OUTSIDE_US],
            "About 60 13-Piece Sets": [],
            "About 2,000 5-Drawer Dressers, 28 3-Drawer Dressers and 22 4-Drawer Dressers": [quality.INCOMPLETE],
            "About 7,640 pajamas and about 300 headbands": [quality.INCOMPLETE],
            "About 17, 370": [quality.INCOMPLETE],
            "About 34,000 (About 32,000 were previously recalled in March 2022)": [quality.EARLIER_RECALL],
            "About 330,000, Curtis International previously recalled 634,000 minifridges in July 2024": [quality.EARLIER_RECALL],
            "About 30,000 (including the 28,000 gas ranges recalled in December 2022)": [quality.EARLIER_RECALL],
            "About 800,000 (730,000 of the 800,000 were recalled on December 1, 2022)": [quality.EARLIER_RECALL],
            "About 1.2 million": [quality.INCOMPLETE],
            "About 7,000 sold since 2019": [],
            "About 500 expandable hoses": [],
            None: [],
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(quality.units_flags(text), expected)


class FreshnessTests(FixtureCase):
    def test_search_count_list_and_total_answers_say_how_current_the_data_is(self):
        for out in (tools.count_recalls(), tools.search_recalls(), tools.recent_recalls(30),
                    tools.recalls_sold_at("Amazon"), tools.total_units()):
            self.assertEqual(out["data_as_of"]["newest_recall"], "2026-03-20")
            self.assertEqual(out["data_as_of"]["last_load_at"], "2026-03-25T02:00:07Z")

    def test_stale_data_is_called_out_even_when_the_load_says_ok(self):
        with mock.patch.object(tools, "now", return_value=WEEKS_LATER):
            warnings = " ".join(tools.recalls_sold_at("Amazon", days=30)["data_as_of"]["warnings"])
            status = tools.server_status()
        self.assertIn("load last ran 2026-03-25T02:00:07Z, 26 days ago", warnings)
        self.assertEqual(quality._ago(dt.timedelta(hours=37)), "37 hours")
        self.assertIn("newest recall in the data is dated 2026-03-20, 31 days ago", warnings)
        self.assertEqual(status["last_load_status"], "ok")
        self.assertEqual(len(status["warnings"]), 3)

    def test_rows_the_log_claims_but_the_table_never_got_are_called_out(self):
        # The fixture's log says the 2026-03-25 load wrote 1 row; nothing is dated after 2026-03-20.
        warnings = tools.server_status()["warnings"]
        self.assertEqual(len(warnings), 1)
        self.assertIn("report 1 row written", warnings[0])
        self.assertIn("since 2026-03-20", warnings[0])

    def test_a_current_snapshot_has_no_warnings(self):
        con = sqlite3.connect(self.path)
        con.execute("UPDATE load_log SET rows_upserted = 0")
        con.commit()
        con.close()
        self.assertEqual(tools.server_status()["warnings"], [])
        self.assertNotIn("warnings", tools.count_recalls()["data_as_of"])

    def test_an_unreadable_load_time_is_a_warning_not_a_crash(self):
        con = sqlite3.connect(self.path)
        con.execute("INSERT INTO load_log VALUES ('9999 not a time', 'ok', 0)")
        con.commit()
        con.close()
        warnings = tools.count_recalls()["data_as_of"]["warnings"]
        self.assertTrue(any("could not be read" in w for w in warnings))

    def test_status_counts_doubtful_sold_at_text(self):
        self.assertEqual(tools.server_status()["sold_at_text_in_doubt"], 2)  # 26-005 copied, 26-006 cut off

    def test_sold_at_issue(self):
        long_text = "Online at Amazon.com from May 2025 through November 2025 for about $23."
        self.assertEqual(quality.sold_at_issue("", None), "empty")
        self.assertEqual(quality.sold_at_issue("The play kitchens were sold", None), "cut off before the retailer")
        self.assertEqual(quality.sold_at_issue(long_text, long_text), "identical to the previous recall's text")
        self.assertIsNone(quality.sold_at_issue("Amazon.com", "Amazon.com"))  # short, legitimately repeats
        self.assertIsNone(quality.sold_at_issue(long_text, "Costco stores nationwide"))


if __name__ == "__main__":
    unittest.main()
