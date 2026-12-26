# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure title analysis that proposes series numbers for reviewed correction.

What: The guessing engine: extract numbers from titles, group them
      into a numbering scheme and sort books into proposals, reviews
      and already-correct cases.
When: Runs on every search of the tool's page.
How:  Pure functions on plain Book data; no database or Calibre
      access, so the logic stays testable.
Where: metadata_tools/guess_series_numbers/extraction.py.
"""

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

CONFIDENCE_HIGH = "high"
CONFIDENCE_MEDIUM = "medium"

MAJORITY_RATIO = 0.6
MIN_SCHEMA_MATCHES = 2


# What: One registered extraction rule with label and priority.
@dataclass(frozen=True)
class Rule:
    """One selectable extraction rule from the registry."""
    id: str
    label: str
    priority: int
    base_confidence: str


# What: Library facts for one guess.
@dataclass(frozen=True)
class Book:
    """Library facts for one guess; the Calibre API stays the only writer."""
    id: int
    title: str
    series: tuple[str, ...]
    series_index: float


# What: What one rule extracted from one title.
@dataclass(frozen=True)
class Match:
    """What one rule extracted from one title."""
    rule: str
    prefix: str
    value: int
    padding: int


# What: One proposed index change for review.
@dataclass(frozen=True)
class Proposal:
    """One reviewed change set entry; both indexes are Calibre floats."""
    book_id: int
    series: str
    old_index: float
    new_index: float
    rule: str
    confidence: str
    notes: tuple[str, ...]


# What: A book the pipeline refuses to guess unattended.
@dataclass(frozen=True)
class Review:
    """A book the pipeline refuses to guess without a human decision."""
    book_id: int
    series: str
    reason: str


# What: A book whose stored index already matches.
@dataclass(frozen=True)
class Correct:
    """The guess already equals the stored index; nothing to change."""
    book_id: int
    series: str
    index: float


# What: Everything one rule run produced.
@dataclass(frozen=True)
class GuessResult:
    """Everything one rule run produced for the preview."""
    proposals: tuple[Proposal, ...]
    review: tuple[Review, ...]
    correct: tuple[Correct, ...]
    without_series: tuple[int, ...]


# What: Unicode-normalized title, trimmed.
def normalize_title(title):
    """Normalize Unicode and surrounding spaces before any rule runs."""
    return unicodedata.normalize("NFC", str(title)).strip()


# What: One digit group as value and leading-zero padding.
def parse_band(raw):
    """Parse one trailing digit group as decimal; leading zeros are padding.

    Returns (value, leading_zero_count). Raises ValueError for anything that
    is not plain ASCII decimal digits with a nonzero value, so Unicode digit
    look-alikes never slip into a series number.
    """
    if not isinstance(raw, str) or not raw:
        raise ValueError("band must be a non-empty string")
    if not all("0" <= char <= "9" for char in raw):
        raise ValueError("band must be ASCII decimal digits")
    value = int(raw, 10)
    if value == 0:
        raise ValueError("band value must be nonzero")
    padding = len(raw) - len(raw.lstrip("0"))
    return value, padding


SEPARATOR = re.compile(r"^(?P<prefix>.+?)[_\-# ]{1,3}(?P<digits>\d+)$")


# What: The trailing_number rule match for one title.
def trailing_number(title):
    """Rule: the title ends in a decimal number behind a short separator."""
    if not isinstance(title, str):
        raise ValueError("title must be a string")
    match = SEPARATOR.match(normalize_title(title))
    if match is None:
        return None
    try:
        value, padding = parse_band(match.group("digits"))
    except ValueError:
        return None
    return Match("trailing_number", match.group("prefix"), value, padding)


RULES = (
    Rule("trailing_number", "Number at the end of the title", 10, CONFIDENCE_HIGH),
)
_EXTRACTORS = {rule.id: trailing_number for rule in RULES}

NOTE_OFF_SCHEME = "not all titles follow the scheme"
NOTE_GAPS = "numbering has gaps"
NOTE_WIDTH = "number width differs"
NOTE_STORED_DIFFER = "stored indexes differ within the series"


# What: Ordered rule ids for the form dropdown.
def rule_ids():
    """Ordered ids of every registered rule, for the form dropdown."""
    return tuple(rule.id for rule in sorted(RULES, key=lambda r: r.priority))


# What: The registry entry for one rule id.
def get_rule(rule_id):
    """Return the registry entry for one rule id."""
    for rule in RULES:
        if rule.id == rule_id:
            return rule
    raise ValueError(f"unknown rule: {rule_id}")


# What: The most common stored index in the scheme.
def _dominant(indexes):
    """Return the most common stored index among the scheme books."""
    return Counter(indexes).most_common(1)[0][0]


# What: Every reason the scheme is less than ideal.
def _scheme_notes(scheme, off_scheme):
    """Collect every reason the scheme itself is less than ideal."""
    notes = []
    if off_scheme:
        notes.append(NOTE_OFF_SCHEME)
    values = sorted(match.value for _, match in scheme)
    if len(values) > 1 and values != list(range(values[0], values[0] + len(values))):
        notes.append(NOTE_GAPS)
    widths = {match.padding + len(str(match.value)) for _, match in scheme}
    if len(widths) > 1:
        notes.append(NOTE_WIDTH)
    if len({book.series_index for book, _ in scheme}) > 1:
        notes.append(NOTE_STORED_DIFFER)
    return tuple(notes)


# What: One rule over all books, sorted for the preview.
def guess(books, rule_id="trailing_number"):
    """Run one rule over all books and sort the outcome for the preview."""
    rule = get_rule(rule_id)
    extractor = _EXTRACTORS[rule.id]

    without_series = []
    review = []
    matched = []
    series_books = 0
    for book in books:
        if not book.series:
            without_series.append(book.id)
            continue
        if len(book.series) > 1:
            review.append(Review(book.id, ", ".join(book.series),
                                 "Book has multiple series"))
            continue
        series_books += 1
        match = extractor(book.title)
        if match is None:
            review.append(Review(book.id, book.series[0],
                                 "No series number recognized in the title"))
        else:
            matched.append((book, match))

    scheme = []
    if matched:
        counter = Counter(match.prefix for _, match in matched)
        winner, votes = counter.most_common(1)[0]
        if votes / len(matched) < MAJORITY_RATIO:
            for book, _ in matched:
                review.append(Review(book.id, book.series[0],
                                     "Titles share no common numbering scheme"))
        else:
            scheme = [(book, match) for book, match in matched
                      if match.prefix == winner]
            for book, match in matched:
                if match.prefix != winner:
                    review.append(Review(book.id, book.series[0],
                                         "Title does not follow the dominant "
                                         "numbering scheme"))
            counts = Counter(match.value for _, match in scheme)
            for book, match in scheme:
                if counts[match.value] > 1:
                    review.append(Review(book.id, book.series[0],
                                         "Number appears more than once"))
            scheme = [(book, match) for book, match in scheme
                      if counts[match.value] == 1]
            if len(scheme) < MIN_SCHEMA_MATCHES:
                for book, _ in scheme:
                    review.append(Review(book.id, book.series[0],
                                         "Too few titles confirm the numbering "
                                         "scheme"))
                scheme = []

    proposals = []
    correct = []
    if scheme:
        off_scheme = len(scheme) < series_books
        notes = _scheme_notes(scheme, off_scheme)
        confidence = CONFIDENCE_MEDIUM if notes else rule.base_confidence
        dominant = _dominant(book.series_index for book, _ in scheme)
        for book, match in scheme:
            guessed = float(match.value)
            if book.series_index == guessed:
                correct.append(Correct(book.id, book.series[0], guessed))
            elif (len({b.series_index for b, _ in scheme}) == 1
                    or book.series_index == dominant):
                proposals.append(Proposal(
                    book_id=book.id,
                    series=book.series[0],
                    old_index=book.series_index,
                    new_index=guessed,
                    rule=rule.id,
                    confidence=confidence,
                    notes=notes,
                ))
            else:
                review.append(Review(book.id, book.series[0],
                                     "Stored index differs from the guessed "
                                     "number"))

    proposals.sort(key=lambda p: p.book_id)
    correct.sort(key=lambda c: c.book_id)
    review.sort(key=lambda r: r.book_id)
    return GuessResult(
        proposals=tuple(proposals),
        review=tuple(review),
        correct=tuple(correct),
        without_series=tuple(without_series),
    )
