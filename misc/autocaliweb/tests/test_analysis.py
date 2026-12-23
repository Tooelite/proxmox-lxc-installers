import unittest

from metadata_tools.metadata_cleanup.analysis import (
    Value, candidates, preview_merge,
)


class CandidatesTest(unittest.TestCase):
    def test_unicode_case_whitespace(self):
        values = [Value(1, " Science  Fiction ", (1,)), Value(2, "science fiction", (2, 3)),
                  Value(3, "Fantasy", (4,))]
        groups = candidates("tags", values)
        self.assertEqual(len(groups), 1)
        self.assertEqual([v.id for v in groups[0].values], [2, 1])
        self.assertIn("case/whitespace", groups[0].reasons)

    def test_accents_are_suggestions(self):
        values = [Value(1, "García", (1,)), Value(2, "Garcia", (2,))]
        group, = candidates("authors", values)
        self.assertEqual(group.reasons, ("diacritics",))

    def test_unicode_composition(self):
        values = [Value(1, "Café", (1,)), Value(2, "Cafe\u0301", (2,))]
        self.assertIn("case/whitespace", candidates("tags", values)[0].reasons)

    def test_author_order_only_for_authors(self):
        values = [Value(1, "Doe| Jane", (1,)), Value(2, "Jane Doe", (2,))]
        self.assertEqual(candidates("authors", values)[0].reasons, ("author order",))
        self.assertEqual(candidates("tags", values), ())

    def test_separator_variations(self):
        values = [Value(1, "Science-Fiction", ()), Value(2, "Science Fiction", ())]
        self.assertEqual(candidates("tags", values)[0].reasons, ("separators",))

    def test_combined_spelling_variants(self):
        for field, names in [("tags", ("Café-Noir", "Cafe Noir")),
                             ("authors", ("García| María", "Maria Garcia"))]:
            with self.subTest(field=field):
                values = [Value(i, name, (i,)) for i, name in enumerate(names, 1)]
                self.assertEqual(candidates(field, values)[0].reasons, ("combined variants",))

    def test_typos_opt_in(self):
        for other in ("Fantazy", "Fantays", "Fantassy", "Fantas"):
            with self.subTest(other=other):
                values = [Value(1, "Fantasy", ()), Value(2, other, ())]
                self.assertEqual(candidates("tags", values), ())
                self.assertEqual(candidates("tags", values, include_typos=True)[0].reasons,
                                 ("possible typo",))

    def test_typo_does_not_group_transitively(self):
        values = [Value(1, "ABCDE", ()), Value(2, "ABXDE", ()), Value(3, "ABXDY", ())]
        groups = candidates("tags", values, include_typos=True)
        self.assertEqual({frozenset(v.id for v in g.values) for g in groups},
                         {frozenset((1, 2)), frozenset((2, 3))})

    def test_short_typos_excluded(self):
        values = [Value(1, "Art", ()), Value(2, "Ant", ())]
        self.assertEqual(candidates("tags", values, include_typos=True), ())

    def test_empty_and_unrelated(self):
        self.assertEqual(candidates("tags", [Value(1, " ", ()), Value(2, "", ())]), ())
        self.assertEqual(candidates("series", []), ())

    def test_deterministic(self):
        values = [Value(1, "Ä", ()), Value(2, "ä", ()), Value(3, "A", ())]
        self.assertEqual(candidates("tags", values), candidates("tags", reversed(values)))

    def test_duplicate_ids_rejected(self):
        with self.assertRaises(ValueError):
            candidates("tags", [Value(1, "A", ()), Value(1, "B", ())])


class PreviewTest(unittest.TestCase):
    def setUp(self):
        self.values = [Value(1, "Sci-Fi", (1, 2)), Value(2, "Sci Fi", (2, 3)),
                       Value(3, "Fantasy", (2, 4)), Value(4, "SF", (3,))]
        self.preview = preview_merge("tags", self.values, 1, [2, 4])

    def test_preview_removes_duplicate_links_and_preserves_unrelated(self):
        self.assertEqual([(c.book_id, c.before, c.after) for c in self.preview.changes],
                         [(2, (1, 2, 3), (1, 3)), (3, (2, 4), (1,))])

    def test_validation_accepts_unchanged(self):
        self.assertEqual(self.preview, preview_merge("tags", list(reversed(self.values)), 1, [2, 4]))

    def test_validation_rejects_renames_and_new_links(self):
        for changed in [Value(2, "Science Fiction", (2, 3)),
                        Value(2, "Sci Fi", (2, 3, 5)),
                        Value(2, "Sci Fi", (3,))]:
            with self.subTest(changed=changed):
                self.assertNotEqual(self.preview, preview_merge("tags", [self.values[0], changed, *self.values[2:]], 1, [2, 4]))

    def test_validation_rejects_unrelated_membership_on_affected_book(self):
        changed = [*self.values, Value(5, "Drama", (3,))]
        self.assertNotEqual(self.preview, preview_merge("tags", changed, 1, [2, 4]))

    def test_invalid_selection(self):
        for selection in ([], [1], [2, 2], [99]):
            with self.subTest(selection=selection), self.assertRaises(ValueError):
                preview_merge("tags", self.values, 1, selection)

    def test_orphan_source(self):
        preview = preview_merge("tags", [*self.values, Value(5, "Old", ())], 1, [5])
        self.assertEqual(preview.changes, ())
        self.assertEqual(preview.sources[0].id, 5)

    def test_unsupported_field(self):
        with self.assertRaises(ValueError):
            preview_merge("title", self.values, 1, [2])


if __name__ == "__main__":
    unittest.main()
