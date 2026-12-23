"""Combinable search and selection for the guess series numbers addon."""
import unittest

from metadata_tools.guess_series_numbers.search import (
    METADATA_MODES, MODES, SearchGroup, search, selection, validate_search)
from metadata_tools.shared.values import Value

TITLES = {1: "Band 1", 2: "Band 2", 3: "Other Book", 4: "Lonely"}
SERIES = (Value(10, "Gespenster", (1, 2)), Value(11, "Gänsehaut", (3,)))


class ValidateSearchTest(unittest.TestCase):
    def test_modes_match_addon_convention(self):
        self.assertEqual(MODES, ("contains", "exact", "like"))
        self.assertEqual(METADATA_MODES, ("contains", "exact", "like", "empty"))

    def test_only_enabled_criteria_are_validated(self):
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
    def test_no_filters_no_results(self):
        self.assertEqual(search("series", (), TITLES, "contains", "", "contains", "",
                                metadata_enabled=False, title_enabled=False), ())

    def test_title_filter_matches(self):
        groups = search("series", (), TITLES, "contains", "", "contains", "Band",
                        metadata_enabled=False, title_enabled=True)
        self.assertEqual(groups, (SearchGroup("", (1, 2)),))

    def test_metadata_groups_intersect_title_filter(self):
        groups = search("series", SERIES, TITLES, "contains", "ges", "contains", "Band",
                        metadata_enabled=True, title_enabled=True)
        self.assertEqual(groups, (SearchGroup("Gespenster", (1, 2)),))

    def test_empty_mode_finds_books_without_value(self):
        groups = search("series", SERIES, TITLES, "empty", "", "contains", "",
                        metadata_enabled=True, title_enabled=False)
        self.assertEqual(groups, (SearchGroup("", (4,)),))

    def test_author_names_use_comma_conversion(self):
        authors = (Value(20, "Meier|Hans", (1,)),)
        groups = search("authors", authors, TITLES, "exact", "Meier|Hans", "contains", "",
                        metadata_enabled=True, title_enabled=False)
        self.assertEqual(groups, (SearchGroup("Meier,Hans", (1,)),))


class SelectionTest(unittest.TestCase):
    def test_selection_must_be_subset_of_results(self):
        groups = (SearchGroup("Gespenster", (1, 2)),)
        self.assertEqual(selection(groups, ["1", "2"]), {1, 2})
        with self.assertRaises(ValueError):
            selection(groups, ["3"])
        with self.assertRaises(ValueError):
            selection(groups, [])


if __name__ == "__main__":
    unittest.main()
