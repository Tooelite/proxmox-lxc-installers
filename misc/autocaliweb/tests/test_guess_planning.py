"""Tests for the guess planning step between preview and apply.

What: Checks how a confirmed guess becomes an executable plan: rule
      choice, index conversion, the book view, and every reason to
      reject a stale or inconsistent plan.
When: Runs with the local regression suite, after every change to the
      planning module or to this suite.
How:  Each test builds a guessed result and a book map, runs
      plan_guess or one of the small helpers, and compares the plan or
      the expected error.
Where: Part of the metadata tools test suite in misc/autocaliweb/tests;
       runs without a live Calibre installation.
"""
import math
import unittest

from metadata_tools.guess_series_numbers import extraction
from metadata_tools.guess_series_numbers.planning import (
    _as_index, plan_guess, rule_choice, visible_books)
from metadata_tools.shared.values import Value


class RuleChoiceTest(unittest.TestCase):
    # What: Suite for rule_choice(), the gate for the rule parameter.

    def test_accepts_registered_rules_only(self):
        # What: Only registered rule ids pass; anything else is
        #      rejected with a clear error.
        self.assertEqual(rule_choice("trailing_number"), "trailing_number")
        for bad in ("", "nope", None, 5):
            with self.subTest(bad=bad), self.assertRaisesRegex(
                    ValueError, "Unknown series numbering rule"):
                rule_choice(bad)


class AsIndexTest(unittest.TestCase):
    # What: Suite for _as_index(), the conversion of a series index.

    def test_coerces_and_rejects(self):
        # What: Whole numbers and decimal strings become floats; text,
        #      None and non-finite values become NaN and are rejected
        #      later.
        self.assertIsInstance(_as_index(1), float)
        self.assertEqual(_as_index(1), 1.0)
        self.assertEqual(_as_index("2.5"), 2.5)
        for bad in ("x", None, math.inf, -math.inf, math.nan):
            with self.subTest(bad=bad):
                self.assertTrue(math.isnan(_as_index(bad)))


class VisibleBooksTest(unittest.TestCase):
    # What: Suite for visible_books(), the book view for the preview.

    def test_sorted_with_unknown_links_ignored(self):
        # What: Books are sorted by id, keep their title and index, and
        #      links to series values outside the current selection
        #      are ignored.
        rows = [(2, "Story 2", 2.5), (1, "Story 1", 1.0)]
        values = (Value(1, "Beta", (1, 2)), Value(2, "alpha", (1, 99)))
        books = visible_books(rows, values)
        self.assertEqual([book.id for book in books], [1, 2])
        self.assertEqual(books[0].title, "Story 1")
        self.assertEqual(books[0].series, ("alpha", "Beta"))
        self.assertEqual(books[0].series_index, 1.0)
        self.assertEqual(books[1].series, ("Beta",))


class PlanGuessTest(unittest.TestCase):
    # What: Suite for plan_guess(), the step from the confirmed guess
    #      result to the stored, re-checkable plan.

    def setUp(self):
        # How: Three guessed books ("Saga 1" to "Saga 3") with wrong
        #      indices, a guessed result with three proposals, and the
        #      matching book map, shared by all tests in this class.
        self.guessed = [extraction.Book(1, "Saga 1", ("Saga",), 0.5),
                        extraction.Book(2, "Saga 2", ("Saga",), 0.5),
                        extraction.Book(3, "Saga 3", ("Saga",), 0.5)]
        self.result = extraction.guess(self.guessed, "trailing_number")
        self.assertEqual(len(self.result.proposals), 3)
        self.books = {book.id: {"uuid": f"u{book.id}", "series": list(book.series),
                                "series_index": book.series_index}
                      for book in self.guessed}

    def test_plan_structure(self):
        # What: The plan records the field, the rule, the library and
        #      per book the uuid, the series, and old and new index as
        #      floats.
        plan = plan_guess(self.result, self.books, "trailing_number", "library-1")
        self.assertEqual(plan["field"], "series_index")
        self.assertEqual(plan["rule"], "trailing_number")
        self.assertEqual(plan["library"], "library-1")
        self.assertEqual(set(plan["books"]), {"1", "2", "3"})
        change = plan["books"]["2"]
        self.assertEqual(change["uuid"], "u2")
        self.assertEqual(change["series"], "Saga")
        self.assertIsInstance(change["old_index"], float)
        self.assertIsInstance(change["new_index"], float)
        self.assertEqual(change["old_index"], 0.5)
        self.assertEqual(change["new_index"], 2.0)

    def test_rejects_bad_rule_and_identity(self):
        # What: Unknown rules and books without identity data (missing
        #      from the map or empty uuid) are rejected, because the
        #      plan could not be applied safely.
        with self.assertRaisesRegex(ValueError, "Unknown series numbering rule"):
            plan_guess(self.result, self.books, "bogus", "library-1")
        del self.books[2]
        with self.assertRaisesRegex(ValueError, "identity unavailable"):
            plan_guess(self.result, self.books, "trailing_number", "library-1")
        self.books[2] = {"uuid": "", "series": ["Saga"], "series_index": 0.5}
        with self.assertRaisesRegex(ValueError, "identity unavailable"):
            plan_guess(self.result, self.books, "trailing_number", "library-1")

    def test_rejects_series_changes(self):
        # What: The book map must still show the recorded series; a
        #      changed or multiple series is rejected.
        for series, pattern in (([], "series changed"),
                                (["Saga", "Other"], "multiple series"),
                                (["Other"], "series changed")):
            with self.subTest(series=series):
                self.books[2]["series"] = series
                with self.assertRaisesRegex(ValueError, pattern):
                    plan_guess(self.result, self.books, "trailing_number", "library-1")

    def test_rejects_stale_and_invalid_indexes(self):
        # What: A changed index (stale preview) and a NaN index are
        #      rejected with their own errors.
        self.books[2]["series_index"] = 0.75
        with self.assertRaisesRegex(ValueError, "index changed"):
            plan_guess(self.result, self.books, "trailing_number", "library-1")
        self.books[2]["series_index"] = math.nan
        with self.assertRaisesRegex(ValueError, "series index is invalid"):
            plan_guess(self.result, self.books, "trailing_number", "library-1")

    def test_requires_proposals(self):
        # What: A guess without proposals produces no plan, because
        #      there is nothing to confirm.
        correct = extraction.guess([extraction.Book(1, "Saga 1", ("Saga",), 1.0),
                                     extraction.Book(2, "Saga 2", ("Saga",), 2.0)],
                                   "trailing_number")
        self.assertEqual(correct.proposals, ())
        books = {1: {"uuid": "u1", "series": ["Saga"], "series_index": 1.0},
                 2: {"uuid": "u2", "series": ["Saga"], "series_index": 2.0}}
        with self.assertRaisesRegex(ValueError, "No proposed series numbers"):
            plan_guess(correct, books, "trailing_number", "library-1")

    def test_nan_passthrough_is_rejected(self):
        # What: A NaN index that traveled through the guess result is
        #      still caught at planning time.
        shared = float("nan")
        books = [extraction.Book(bid, f"Saga {bid}", ("Saga",), shared) for bid in (1, 2, 3)]
        result = extraction.guess(books, "trailing_number")
        self.assertTrue(result.proposals)
        fresh = {book.id: {"uuid": f"u{book.id}", "series": ["Saga"],
                           "series_index": shared} for book in books}
        with self.assertRaisesRegex(ValueError, "series index is invalid"):
            plan_guess(result, fresh, "trailing_number", "library-1")


if __name__ == "__main__":
    unittest.main()


class FormatIndexTest(unittest.TestCase):
    # What: Suite for format_index(), the display helper for series
    #      indices on the page.

    def test_whole_numbers_lose_the_trailing_zero(self):
        # What: Whole numbers are shown without the ".0" tail.
        from metadata_tools.guess_series_numbers.planning import format_index
        self.assertEqual(format_index(1.0), 1)
        self.assertEqual(format_index(9.0), 9)
        self.assertEqual(format_index("2.0"), 2)

    def test_fractional_numbers_stay_floats(self):
        # What: Fractional indices stay fractional.
        from metadata_tools.guess_series_numbers.planning import format_index
        self.assertEqual(format_index(1.5), 1.5)
        self.assertEqual(format_index("2.25"), 2.25)

    def test_unusable_values_pass_through(self):
        # What: Values that are not indices at all pass through
        #      unchanged instead of raising.
        from metadata_tools.guess_series_numbers.planning import format_index
        self.assertIsNone(format_index(None))
        self.assertEqual(format_index(""), "")
