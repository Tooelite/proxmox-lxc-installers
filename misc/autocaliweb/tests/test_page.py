import unittest

from metadata_tools.shared.values import Value
from metadata_tools.metadata_cleanup.page import field_name, merge_preview, positive_id, scan, selected_groups


class PageTest(unittest.TestCase):
    def setUp(self):
        self.values = (Value(1, "Science Fiction", (1,)), Value(2, "Science-Fiction", (1, 2)))

    def test_scan(self):
        result = scan("tags", self.values)
        self.assertEqual((result.value_count, result.total_groups, result.pages), (2, 1, 1))

    def test_preview_explicit_selection(self):
        preview = merge_preview("tags", self.values, "1", ["2"])
        self.assertEqual(preview.target.id, 1)
        self.assertEqual(len(preview.changes), 2)

    def test_reject_invisible_and_invalid_ids(self):
        for target, sources in [("99", ["2"]), ("1", ["99"]), ("1", ["1"]), ("1", []),
                                ("1", ["2", "2"]), ("x", ["2"]), (None, ["2"])]:
            with self.subTest(target=target, sources=sources), self.assertRaises(ValueError):
                merge_preview("tags", self.values, target, sources)

    def test_invalid_identifiers(self):
        for value in ("0", "-1", "1.0", "1e2", " 1", "١", "", "9" * 100, str(2**63)):
            with self.subTest(value=value), self.assertRaises(ValueError):
                positive_id(value)
        self.assertEqual(positive_id(str(2**63 - 1)), 2**63 - 1)

    def test_invalid_field(self):
        with self.assertRaises(ValueError):
            field_name("invalid")

    def test_pagination_never_drops_groups(self):
        values = [Value(i * 2 + j, f"Topic {i}" + (" " if j else ""), (i,))
                  for i in range(1, 52) for j in (0, 1)]
        first, second = scan("tags", values), scan("tags", values, page=2)
        self.assertEqual((first.total_groups, first.pages, len(first.groups), len(second.groups)),
                         (51, 2, 50, 1))
        with self.assertRaises(ValueError):
            scan("tags", values, page=3)


    def test_selected_groups_are_distinct_and_on_current_page(self):
        values = self.values + (Value(3, "Crime Fiction", (3,)), Value(4, "Crime-Fiction", (4,)))
        result = scan("tags", values)
        selections = []
        for i, group in enumerate(result.groups):
            ids = sorted(v.id for v in group.values)
            selections.append(dict(group=i, target=str(ids[0]), sources=[str(ids[1])]))
        self.assertEqual(len(selected_groups(result, selections)), 2)
        for invalid in [selections[:1], [selections[0]] * 2,
                        [selections[0], dict(selections[1], group=99)],
                        [selections[0], dict(selections[1], sources=["99"])],
                        [selections[0], dict(selections[1], sources=[selections[1]["target"]])]]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                selected_groups(result, invalid)


    def test_manual_search_all_fields(self):
        values = (Value(1, "Jason Dark", (1,)), Value(2, "Dark| Jason", (2,)),
                  Value(3, "J. Dark", (3,)), Value(4, "Other", (4,)))
        for field in ("tags", "authors", "series", "publishers"):
            with self.subTest(field=field):
                result = scan(field, values, True, mode="like", query="%dark%")
                self.assertEqual(result.match_count, 3)
                self.assertTrue(result.include_typos)
                self.assertEqual(scan(field, values, mode="contains", query="dark").match_count, 3)
                self.assertEqual({v.id for v in result.groups[0].values}, {1, 2, 3})
                self.assertEqual(result.groups[0].reasons, ("manual search",))
                exact = scan(field, values, mode="exact", query="Jason Dark\nOther")
                self.assertEqual({v.id for v in exact.groups[0].values}, {1, 4})
        result = scan("authors", values, mode="exact", query="Dark, Jason")
        self.assertEqual(result.groups[0].values[0].id, 2)
        self.assertEqual(scan("authors", values, mode="exact", query="Dark| Jason").match_count, 1)
        self.assertEqual(scan("authors", values, mode="exact", query="jason dark").match_count, 0)
        self.assertEqual(scan("authors", values, mode="like", query="").groups, ())
        with self.assertRaises(ValueError):
            scan("authors", values, mode="bad", query="%")

    def test_like_wildcards_and_literal_characters(self):
        values = (Value(1, "Book1", (1,)), Value(2, "Book12", (2,)),
                  Value(3, "Book*", (3,)), Value(4, "Book[1]", (4,)),
                  Value(5, "Book1 ", (5,)), Value(6, "Élan", (6,)), Value(7, "Straße", (7,)))
        def ids(mode, query):
            result = scan("tags", values, mode=mode, query=query)
            return {v.id for group in result.groups for v in group.values}
        self.assertEqual(ids("like", "book_"), {1, 3})
        self.assertEqual(ids("like", "Book*\nBook[1]"), {3, 4})
        self.assertEqual(ids("like", "éL%"), {6})
        self.assertEqual(ids("like", "STRA_E"), {7})
        self.assertEqual(ids("exact", "Book1 "), {5})
        self.assertEqual(ids("exact", "Book*"), {3})
