"""Combinable search and selection for the guess series numbers addon.

What: Checks that the guess search combines the metadata filter and the
      title filter, that disabled filters keep no restrictions, and that
      the selection only allows books from the current results.
When: Runs with the local regression suite, after every change to the
      guess search module or to this suite.
How:  Each test builds a fixed set of titles and series values, runs
      search, validate_search or selection, and compares the result.
Where: Part of the metadata tools test suite in misc/autocaliweb/tests;
       runs without a live Calibre installation.
"""
import unittest

from metadata_tools.guess_series_numbers.search import (
    METADATA_MODES, MODES, SearchGroup, search, selection, validate_search)
from metadata_tools.shared.values import Value

TITLES = {1: "Band 1", 2: "Band 2", 3: "Other Book", 4: "Lonely"}
SERIES = (Value(10, "Gespenster", (1, 2)), Value(11, "Gänsehaut", (3,)))


class ValidateSearchTest(unittest.TestCase):
    # What: Suite for validate_search(), the check of the search form
    #      before any query runs.

    def test_modes_match_addon_convention(self):
        # What: The mode lists are the fixed addon convention; changes
        #      here would break the form and the routes.
        self.assertEqual(MODES, ("contains", "exact", "like"))
        self.assertEqual(METADATA_MODES, ("contains", "exact", "like", "empty"))

    def test_only_enabled_criteria_are_validated(self):
        # What: Disabled filters may be empty, enabled filters need a
        #      mode and a value (or the empty mode), and unknown modes
        #      are rejected.
        validate_search("contains", "", "contains", "",
                        metadata_enabled=False, title_enabled=False)
        with self.assertRaises(ValueError):
            validate_search("contains", "", "contains", "",
                            metadata_enabled=True, title_enabled=False)
        validate_search("empty", "", "contains", "",
                        metadata_enabled=True, title_enabled=False)
        with self.assertRaises(ValueError):
            validate_search("contains", "x", "contains", "",
                            metadata_enabled=False, title_enabled=True)
        with self.assertRaises(ValueError):
            validate_search("bogus", "x", "contains", "",
                            metadata_enabled=True, title_enabled=False)


class SearchTest(unittest.TestCase):
    # What: Suite for search(), the combined query of both filters.

    def test_no_filters_no_results(self):
        # What: Without any enabled filter the search returns nothing,
        #      so the page starts empty until the admin searches.
        self.assertEqual(search("series", (), TITLES, "contains", "", "contains", "",
                                metadata_enabled=False, title_enabled=False), ())

    def test_title_filter_matches(self):
        # What: The title filter alone groups all matching books under
        #      one empty-named group.
        groups = search("series", (), TITLES, "contains", "", "contains", "Band",
                        metadata_enabled=False, title_enabled=True)
        self.assertEqual(groups, (SearchGroup("", (1, 2)),))

    def test_metadata_groups_intersect_title_filter(self):
        # What: Both filters enabled: books must match the metadata
        #      filter and the title filter, and stay in their metadata
        #      group.
        groups = search("series", SERIES, TITLES, "contains", "ges", "contains", "Band",
                        metadata_enabled=True, title_enabled=True)
        self.assertEqual(groups, (SearchGroup("Gespenster", (1, 2)),))

    def test_empty_mode_finds_books_without_value(self):
        # What: The empty mode finds books that have no value in the
        #      selected field, here books without a series.
        groups = search("series", SERIES, TITLES, "empty", "", "contains", "",
                        metadata_enabled=True, title_enabled=False)
        self.assertEqual(groups, (SearchGroup("", (4,)),))

    def test_author_names_use_comma_conversion(self):
        # What: Author values use the Calibre "last|first" form; the
        #      search matches them by their "last,first" display form.
        authors = (Value(20, "Meier|Hans", (1,)),)
        groups = search("authors", authors, TITLES, "exact", "Meier|Hans", "contains", "",
                        metadata_enabled=True, title_enabled=False)
        self.assertEqual(groups, (SearchGroup("Meier,Hans", (1,)),))


class SelectionTest(unittest.TestCase):
    # What: Suite for selection(), the check of the posted book choice.

    def test_selection_must_be_subset_of_results(self):
        # What: The posted ids must come from the current results and
        #      must not be empty, so stale or foreign ids are rejected.
        groups = (SearchGroup("Gespenster", (1, 2)),)
        self.assertEqual(selection(groups, ["1", "2"]), {1, 2})
        with self.assertRaises(ValueError):
            selection(groups, ["3"])
        with self.assertRaises(ValueError):
            selection(groups, [])


if __name__ == "__main__":
    unittest.main()
