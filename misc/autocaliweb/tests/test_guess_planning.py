import math
import unittest

from metadata_tools.guess_series_numbers import extraction
from metadata_tools.guess_series_numbers.planning import (
    _as_index, plan_guess, rule_choice, visible_books)
from metadata_tools.shared.values import Value


class RuleChoiceTest(unittest.TestCase):
    def test_accepts_registered_rules_only(self):
        self.assertEqual(rule_choice("trailing_number"), "trailing_number")
        for bad in ("", "nope", None, 5):
            with self.subTest(bad=bad), self.assertRaisesRegex(
                    ValueError, "Unknown series numbering rule"):
                rule_choice(bad)


class AsIndexTest(unittest.TestCase):
    def test_coerces_and_rejects(self):
        self.assertIsInstance(_as_index(1), float)
        self.assertEqual(_as_index(1), 1.0)
        self.assertEqual(_as_index("2.5"), 2.5)
        for bad in ("x", None, math.inf, -math.inf, math.nan):
            with self.subTest(bad=bad):
                self.assertTrue(math.isnan(_as_index(bad)))


class VisibleBooksTest(unittest.TestCase):
    def test_sorted_with_unknown_links_ignored(self):
        rows = [(2, "Story 2", 2.5), (1, "Story 1", 1.0)]
        values = (Value(1, "Beta", (1, 2)), Value(2, "alpha", (1, 99)))
        books = visible_books(rows, values)
        self.assertEqual([book.id for book in books], [1, 2])
        self.assertEqual(books[0].title, "Story 1")
        self.assertEqual(books[0].series, ("alpha", "Beta"))
        self.assertEqual(books[0].series_index, 1.0)
        self.assertEqual(books[1].series, ("Beta",))


class PlanGuessTest(unittest.TestCase):
    def setUp(self):
        self.guessed = [extraction.Book(1, "Saga 1", ("Saga",), 0.5),
                        extraction.Book(2, "Saga 2", ("Saga",), 0.5),
                        extraction.Book(3, "Saga 3", ("Saga",), 0.5)]
        self.result = extraction.guess(self.guessed, "trailing_number")
        self.assertEqual(len(self.result.proposals), 3)
        self.books = {book.id: {"uuid": f"u{book.id}", "series": list(book.series),
                                "series_index": book.series_index}
                      for book in self.guessed}

    def test_plan_structure(self):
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
        with self.assertRaisesRegex(ValueError, "Unknown series numbering rule"):
            plan_guess(self.result, self.books, "bogus", "library-1")
        del self.books[2]
        with self.assertRaisesRegex(ValueError, "identity unavailable"):
            plan_guess(self.result, self.books, "trailing_number", "library-1")
        self.books[2] = {"uuid": "", "series": ["Saga"], "series_index": 0.5}
        with self.assertRaisesRegex(ValueError, "identity unavailable"):
            plan_guess(self.result, self.books, "trailing_number", "library-1")

    def test_rejects_series_changes(self):
        for series, pattern in (([], "series changed"),
                                (["Saga", "Other"], "multiple series"),
                                (["Other"], "series changed")):
            with self.subTest(series=series):
                self.books[2]["series"] = series
                with self.assertRaisesRegex(ValueError, pattern):
                    plan_guess(self.result, self.books, "trailing_number", "library-1")

    def test_rejects_stale_and_invalid_indexes(self):
        self.books[2]["series_index"] = 0.75
        with self.assertRaisesRegex(ValueError, "index changed"):
            plan_guess(self.result, self.books, "trailing_number", "library-1")
        self.books[2]["series_index"] = math.nan
        with self.assertRaisesRegex(ValueError, "series index is invalid"):
            plan_guess(self.result, self.books, "trailing_number", "library-1")

    def test_requires_proposals(self):
        correct = extraction.guess([extraction.Book(1, "Saga 1", ("Saga",), 1.0),
                                     extraction.Book(2, "Saga 2", ("Saga",), 2.0)],
                                   "trailing_number")
        self.assertEqual(correct.proposals, ())
        books = {1: {"uuid": "u1", "series": ["Saga"], "series_index": 1.0},
                 2: {"uuid": "u2", "series": ["Saga"], "series_index": 2.0}}
        with self.assertRaisesRegex(ValueError, "No proposed series numbers"):
            plan_guess(correct, books, "trailing_number", "library-1")

    def test_nan_passthrough_is_rejected(self):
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
    def test_whole_numbers_lose_the_trailing_zero(self):
        from metadata_tools.guess_series_numbers.planning import format_index
        self.assertEqual(format_index(1.0), 1)
        self.assertEqual(format_index(9.0), 9)
        self.assertEqual(format_index("2.0"), 2)

    def test_fractional_numbers_stay_floats(self):
        from metadata_tools.guess_series_numbers.planning import format_index
        self.assertEqual(format_index(1.5), 1.5)
        self.assertEqual(format_index("2.25"), 2.25)

    def test_unusable_values_pass_through(self):
        from metadata_tools.guess_series_numbers.planning import format_index
        self.assertIsNone(format_index(None))
        self.assertEqual(format_index(""), "")
