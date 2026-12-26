"""Tests for the spelling variant analysis of Metadata Cleanup.

What: Checks how candidate groups of related values are found and how
      a merge preview validates the selection before any change.
When: Runs with the local regression suite, after every change to the
      analysis module or to this suite.
How:  Each test builds a small list of Value entries, runs candidates
      or preview_merge, and compares groups, reasons or errors.
Where: Part of the metadata tools test suite in misc/autocaliweb/tests;
       runs without a live Calibre installation.
"""
import unittest

from metadata_tools.metadata_cleanup.analysis import (
    Value, candidates, preview_merge,
)


class CandidatesTest(unittest.TestCase):
    # What: Suite for candidates(), the grouping of spelling variants.

    def test_unicode_case_whitespace(self):
        # What: Case and whitespace differences group values, and the
        #      group keeps a stable, deterministic member order.
        values = [Value(1, " Science  Fiction ", (1,)), Value(2, "science fiction", (2, 3)),
                  Value(3, "Fantasy", (4,))]
        groups = candidates("tags", values)
        self.assertEqual(len(groups), 1)
        self.assertEqual([v.id for v in groups[0].values], [2, 1])
        self.assertIn("case/whitespace", groups[0].reasons)

    def test_accents_are_suggestions(self):
        # What: Accent-only differences are grouped as a weaker hint,
        #      not as a case or whitespace variant.
        values = [Value(1, "García", (1,)), Value(2, "Garcia", (2,))]
        group, = candidates("authors", values)
        self.assertEqual(group.reasons, ("diacritics",))

    def test_unicode_composition(self):
        # What: The same written accent in composed and decomposed form
        #      (one codepoint vs. base letter plus combining mark) still
        #      counts as a case/whitespace variant.
        values = [Value(1, "Café", (1,)), Value(2, "Cafe\u0301", (2,))]
        self.assertIn("case/whitespace", candidates("tags", values)[0].reasons)

    def test_author_order_only_for_authors(self):
        # What: Swapped first and last name groups only in the authors
        #      field; tags with the same pattern stay unrelated.
        values = [Value(1, "Doe| Jane", (1,)), Value(2, "Jane Doe", (2,))]
        self.assertEqual(candidates("authors", values)[0].reasons, ("author order",))
        self.assertEqual(candidates("tags", values), ())

    def test_separator_variations(self):
        # What: Hyphen and space are treated as interchangeable
        #      separators inside a value.
        values = [Value(1, "Science-Fiction", ()), Value(2, "Science Fiction", ())]
        self.assertEqual(candidates("tags", values)[0].reasons, ("separators",))

    def test_combined_spelling_variants(self):
        # What: Values that differ in several ways at once (case,
        #      accents, separators, name order) group as one combined
        #      variant.
        for field, names in [("tags", ("Café-Noir", "Cafe Noir")),
                             ("authors", ("García| María", "Maria Garcia"))]:
            with self.subTest(field=field):
                values = [Value(i, name, (i,)) for i, name in enumerate(names, 1)]
                self.assertEqual(candidates(field, values)[0].reasons, ("combined variants",))

    def test_typos_opt_in(self):
        # What: Possible typos are grouped only when the caller asks for
        #      them with include_typos.
        for other in ("Fantazy", "Fantays", "Fantassy", "Fantas"):
            with self.subTest(other=other):
                values = [Value(1, "Fantasy", ()), Value(2, other, ())]
                self.assertEqual(candidates("tags", values), ())
                self.assertEqual(candidates("tags", values, include_typos=True)[0].reasons,
                                 ("possible typo",))

    def test_typo_does_not_group_transitively(self):
        # What: Typo grouping does not chain: a value similar to two
        #      others does not merge them all into one group.
        values = [Value(1, "ABCDE", ()), Value(2, "ABXDE", ()), Value(3, "ABXDY", ())]
        groups = candidates("tags", values, include_typos=True)
        self.assertEqual({frozenset(v.id for v in g.values) for g in groups},
                         {frozenset((1, 2)), frozenset((2, 3))})

    def test_short_typos_excluded(self):
        # What: Very short values never produce typo suggestions, to
        #      avoid grouping unrelated words.
        values = [Value(1, "Art", ()), Value(2, "Ant", ())]
        self.assertEqual(candidates("tags", values, include_typos=True), ())

    def test_empty_and_unrelated(self):
        # What: Empty or whitespace-only values are ignored, an empty
        #      field produces no groups, and unknown fields raise.
        self.assertEqual(candidates("tags", [Value(1, " ", ()), Value(2, "", ())]), ())
        self.assertEqual(candidates("series", []), ())

    def test_deterministic(self):
        # What: The result does not depend on the order of the input
        #      values.
        values = [Value(1, "Ä", ()), Value(2, "ä", ()), Value(3, "A", ())]
        self.assertEqual(candidates("tags", values), candidates("tags", reversed(values)))

    def test_duplicate_ids_rejected(self):
        # What: Duplicate value ids are rejected, because the ids stand
        #      for database rows.
        with self.assertRaises(ValueError):
            candidates("tags", [Value(1, "A", ()), Value(1, "B", ())])


class PreviewTest(unittest.TestCase):
    # What: Suite for preview_merge(), the check that happens before a
    #      merge: which books change, and which selections are safe.

    def setUp(self):
        # How: One field ("tags") with four values and a fixed selection
        #      (keep 1, merge 2 and 4) shared by all tests in this class.
        self.values = [Value(1, "Sci-Fi", (1, 2)), Value(2, "Sci Fi", (2, 3)),
                       Value(3, "Fantasy", (2, 4)), Value(4, "SF", (3,))]
        self.preview = preview_merge("tags", self.values, 1, [2, 4])

    def test_preview_removes_duplicate_links_and_preserves_unrelated(self):
        # What: Merged books lose only the links to the merged values;
        #      links to unrelated values stay untouched.
        self.assertEqual([(c.book_id, c.before, c.after) for c in self.preview.changes],
                         [(2, (1, 2, 3), (1, 3)), (3, (2, 4), (1,))])

    def test_validation_accepts_unchanged(self):
        # What: The same data in a different order produces the same
        #      preview, so the preview can be re-checked at apply time.
        self.assertEqual(self.preview, preview_merge("tags", list(reversed(self.values)), 1, [2, 4]))

    def test_validation_rejects_renames_and_new_links(self):
        # What: Any change to the recorded data (renamed value, new or
        #      removed book link) makes the stored preview invalid, so a
        #      later apply stops instead of overwriting fresh edits.
        for changed in [Value(2, "Science Fiction", (2, 3)),
                        Value(2, "Sci Fi", (2, 3, 5)),
                        Value(2, "Sci Fi", (3,))]:
            with self.subTest(changed=changed):
                self.assertNotEqual(self.preview, preview_merge("tags", [self.values[0], changed, *self.values[2:]], 1, [2, 4]))

    def test_validation_rejects_unrelated_membership_on_affected_book(self):
        # What: A new value on an affected book also invalidates the
        #      preview, even when the selection itself is unchanged.
        changed = [*self.values, Value(5, "Drama", (3,))]
        self.assertNotEqual(self.preview, preview_merge("tags", changed, 1, [2, 4]))

    def test_invalid_selection(self):
        # What: Only the keep value plus at least one other value may be
        #      selected; repeats and unknown ids are rejected.
        for selection in ([], [1], [2, 2], [99]):
            with self.subTest(selection=selection), self.assertRaises(ValueError):
                preview_merge("tags", self.values, 1, selection)

    def test_orphan_source(self):
        # What: A selected value without any book produces no changes
        #      and is still reported as a source of the merge.
        preview = preview_merge("tags", [*self.values, Value(5, "Old", ())], 1, [5])
        self.assertEqual(preview.changes, ())
        self.assertEqual(preview.sources[0].id, 5)

    def test_unsupported_field(self):
        # What: Only supported metadata fields can be merged; other
        #      fields are rejected.
        with self.assertRaises(ValueError):
            preview_merge("title", self.values, 1, [2])


if __name__ == "__main__":
    unittest.main()
