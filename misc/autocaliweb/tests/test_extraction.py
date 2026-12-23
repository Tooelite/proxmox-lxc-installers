import unittest

from metadata_tools.guess_series_numbers.extraction import (
    CONFIDENCE_HIGH,
    CONFIDENCE_MEDIUM,
    Book,
    Match,
    guess,
    get_rule,
    parse_band,
    rule_ids,
    trailing_number,
)

PREFIX = "Die_unheimlichsten_Gespenster_Geschichten_Spezial"
SERIES = "Die unheimlichsten Gespenster-Geschichten (Spezial)"


def gespenster(numbers, indexes=None):
    indexes = indexes or {}
    return tuple(
        Book(bid, f"{PREFIX}_-_{n:03d}", (SERIES,), float(indexes.get(bid, 1.0)))
        for bid, n in enumerate(numbers, start=1)
    )


class ExtractionTest(unittest.TestCase):
    def test_registry_and_unknown_rule(self):
        self.assertEqual(rule_ids(), ("trailing_number",))
        self.assertEqual(get_rule("trailing_number").id, "trailing_number")
        with self.assertRaises(ValueError):
            guess((), "band_marker")

    def test_parse_band(self):
        self.assertEqual(parse_band("001"), (1, 2))
        # Digits are parsed as decimal; "010" must never become octal 8.
        self.assertEqual(parse_band("010"), (10, 1))
        self.assertEqual(parse_band("1"), (1, 0))
        # Any length is a number at the end; nothing caps the digits.
        self.assertEqual(parse_band("10000"), (10000, 0))
        self.assertEqual(parse_band("000123456"), (123456, 3))
        for raw in ("000", "", "12a", "١٢٣"):
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    parse_band(raw)

    def test_trailing_number_matches(self):
        self.assertEqual(trailing_number(f"{PREFIX}_-_001"),
                         Match("trailing_number", PREFIX, 1, 2))
        self.assertEqual(trailing_number("Perry Rhodan 1"),
                         Match("trailing_number", "Perry Rhodan", 1, 0))
        self.assertEqual(trailing_number("Familie - 12"),
                         Match("trailing_number", "Familie", 12, 0))
        self.assertEqual(trailing_number("Die Serie #7"),
                         Match("trailing_number", "Die Serie", 7, 0))
        # Long numbers and wide zero padding are no special case.
        self.assertEqual(trailing_number(f"{PREFIX}_-_000001"),
                         Match("trailing_number", PREFIX, 1, 5))
        self.assertEqual(trailing_number("Katalog 123456"),
                         Match("trailing_number", "Katalog", 123456, 0))

    def test_trailing_number_rejects(self):
        for title in ("Perry Rhodan", "1984", "Band 3: Der Anfang",
                      "Welt 3.5", "Titel 0", "Titel 0000", ""):
            with self.subTest(title=title):
                self.assertIsNone(trailing_number(title))
        with self.assertRaises(ValueError):
            trailing_number(123)

    def test_ideal_series(self):
        result = guess(gespenster(range(1, 21)))
        self.assertEqual(result.without_series, ())
        self.assertEqual(result.review, ())
        self.assertEqual([c.book_id for c in result.correct], [1])
        self.assertEqual([p.book_id for p in result.proposals], list(range(2, 21)))
        for proposal in result.proposals:
            self.assertEqual((proposal.series, proposal.old_index, proposal.rule), (SERIES, 1.0, "trailing_number"))
            self.assertEqual(proposal.confidence, CONFIDENCE_HIGH)
            self.assertEqual(proposal.notes, ())
        self.assertEqual([p.new_index for p in result.proposals], [float(n) for n in range(2, 21)])

    def test_gap_downgrades_to_medium(self):
        numbers = [*range(1, 14), *range(15, 21)]
        result = guess(gespenster(numbers))
        self.assertEqual(result.review, ())
        self.assertTrue(result.proposals)
        for proposal in result.proposals:
            self.assertEqual(proposal.confidence, CONFIDENCE_MEDIUM)
            self.assertIn("numbering has gaps", proposal.notes)

    def test_duplicates_go_to_review(self):
        books = tuple(Book(bid, f"{PREFIX}_-_{n}", (SERIES,), 1.0)
                      for bid, n in enumerate(("01", "001", "002", "003", "004"), start=1))
        result = guess(books)
        self.assertEqual([r.book_id for r in result.review], [1, 2])
        self.assertEqual({r.reason for r in result.review}, {"Number appears more than once"})
        self.assertEqual([p.new_index for p in result.proposals], [2.0, 3.0, 4.0])
        for proposal in result.proposals:
            self.assertEqual(proposal.confidence, CONFIDENCE_MEDIUM)
            self.assertIn("not all titles follow the scheme", proposal.notes)

    def test_width_differs_note(self):
        # 1, 002 and 003 share a prefix, but the digit widths do not match.
        books = (Book(1, f"{PREFIX}_-_1", (SERIES,), 1.0),
                 Book(2, f"{PREFIX}_-_002", (SERIES,), 1.0),
                 Book(3, f"{PREFIX}_-_003", (SERIES,), 1.0))
        result = guess(books)
        self.assertEqual(result.review, ())
        self.assertEqual([p.book_id for p in result.proposals], [2, 3])
        for proposal in result.proposals:
            self.assertEqual(proposal.confidence, CONFIDENCE_MEDIUM)
            self.assertIn("number width differs", proposal.notes)

    def test_wide_numbers_keep_high_confidence(self):
        # 010 has one leading zero, but the three-digit width matches 008.
        books = tuple(Book(bid, f"{PREFIX}_-_{n}", (SERIES,), 1.0)
                      for bid, n in enumerate(("008", "009", "010", "011"), start=1))
        result = guess(books)
        self.assertEqual(result.review, ())
        self.assertEqual(result.correct, ())
        self.assertEqual([p.confidence for p in result.proposals], [CONFIDENCE_HIGH] * 4)

    def test_without_series_and_multiple_series(self):
        books = (Book(1, "Ohne Serie 1", (), 1.0),
                 Book(2, "Zwei Serien 2", ("A", "B"), 1.0))
        result = guess(books)
        self.assertEqual(result.without_series, (1,))
        self.assertEqual(result.proposals, ())
        self.assertEqual([(r.book_id, r.reason) for r in result.review],
                         [(2, "Book has multiple series")])

    def test_unstable_scheme(self):
        books = tuple(Book(bid, f"{name} {bid}", (SERIES,), 1.0)
                      for bid, name in enumerate(("Alpha", "Beta", "Gamma"), start=1))
        result = guess(books)
        self.assertEqual(result.proposals, ())
        self.assertEqual([r.book_id for r in result.review], [1, 2, 3])
        self.assertEqual({r.reason for r in result.review},
                         {"Titles share no common numbering scheme"})

    def test_single_match_is_not_a_scheme(self):
        books = (Book(1, "Perry Rhodan 1", (SERIES,), 1.0),
                 Book(2, "Perry Rhodan Fragezeichen", (SERIES,), 1.0))
        result = guess(books)
        self.assertEqual(result.proposals, ())
        self.assertEqual([(r.book_id, r.reason) for r in result.review], [
            (1, "Too few titles confirm the numbering scheme"),
            (2, "No series number recognized in the title"),
        ])

    def test_mixed_stored_indexes(self):
        # Book 3 already carries its correct index; the rest sit on 1.0.
        indexes = {3: 3.0}
        result = guess(gespenster(range(1, 6), indexes))
        self.assertEqual(result.review, ())
        self.assertEqual([c.book_id for c in result.correct], [1, 3])
        self.assertEqual([p.book_id for p in result.proposals], [2, 4, 5])
        for proposal in result.proposals:
            self.assertEqual(proposal.confidence, CONFIDENCE_MEDIUM)
            self.assertIn("stored indexes differ within the series", proposal.notes)

    def test_deviant_stored_index_goes_to_review(self):
        indexes = {2: 7.0}
        result = guess(gespenster(range(1, 4), indexes))
        self.assertEqual([(c.book_id) for c in result.correct], [1])
        self.assertEqual([(p.book_id, p.new_index) for p in result.proposals], [(3, 3.0)])
        self.assertEqual([(r.book_id, r.reason) for r in result.review],
                         [(2, "Stored index differs from the guessed number")])
        for proposal in result.proposals:
            self.assertEqual(proposal.confidence, CONFIDENCE_MEDIUM)
            self.assertIn("stored indexes differ within the series", proposal.notes)

    def test_off_scheme_title_goes_to_review(self):
        books = (*gespenster(range(1, 4)),
                 Book(4, f"{PREFIX}_Sonderausgabe", (SERIES,), 1.0))
        result = guess(books)
        self.assertEqual([(r.book_id, r.reason) for r in result.review],
                        [(4, "No series number recognized in the title")])
        self.assertEqual([p.book_id for p in result.proposals], [2, 3])
        for proposal in result.proposals:
            self.assertEqual(proposal.confidence, CONFIDENCE_MEDIUM)
            self.assertIn("not all titles follow the scheme", proposal.notes)


if __name__ == "__main__":
    unittest.main()
