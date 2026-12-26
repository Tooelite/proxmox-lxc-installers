# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure validation of guessed series numbers against fresh library facts.

What: The planning side: turn guessed numbers and fresh database
      facts into a checked change set.
When: Runs when the admin previews or confirms a guess.
How:  Pure functions on plain data; every proposal is re-validated
      against the current library state before journaling.
Where: metadata_tools/guess_series_numbers; called by routes.py and
       the native script.
"""

from math import isfinite

from .extraction import Book, get_rule


# What: Accepts only registered numbering rules.
def rule_choice(rule_id):
    """Accept only registered rules; anything else is a bad request."""
    try:
        get_rule(rule_id)
    except (ValueError, TypeError) as exc:
        raise ValueError("Unknown series numbering rule") from exc
    return rule_id


# What: One stored index as float; unusable becomes nan.
def _as_index(value):
    """Coerce one stored index to float; anything unusable becomes nan."""
    try:
        index = float(value)
    except (ValueError, TypeError):
        return float("nan")
    return index if isfinite(index) else float("nan")


# What: Extraction books from visible rows, ignoring unknown ids.
def visible_books(rows, series_values):
    """Build extraction books from visible rows; ignore unknown linked ids."""
    titles = {bid: title for bid, title, _ in rows}
    names = {bid: [] for bid in titles}
    for value in series_values:
        for bid in value.books:
            if bid in names:
                names[bid].append(value.name)
    return tuple(Book(bid, titles[bid],
                      tuple(sorted(names[bid], key=str.casefold)), _as_index(index))
                 for bid, title, index in sorted(rows))


# What: The checked change set for the chosen proposals.
def plan_guess(result, books, rule_id, library):
    """Validate every proposal against fresh database facts before journaling."""
    rule_choice(rule_id)
    if not result.proposals:
        raise ValueError("No proposed series numbers to apply")
    changes = {}
    for proposal in result.proposals:
        book = books.get(proposal.book_id)
        if not book or not book.get("uuid"):
            raise ValueError("Book identity unavailable")
        names = list(book["series"])
        if len(names) > 1:
            raise ValueError("Book has multiple series")
        if not names or proposal.series != names[0]:
            raise ValueError("Book series changed; preview again")
        old_index = _as_index(book["series_index"])
        if not isfinite(old_index):
            raise ValueError("Stored series index is invalid; preview again")
        if old_index != proposal.old_index:
            raise ValueError("Stored series index changed; preview again")
        new_index = float(proposal.new_index)
        if not isfinite(new_index):
            raise ValueError("Guessed series number is invalid")
        changes[str(proposal.book_id)] = {"uuid": book["uuid"], "series": names[0],
                                          "old_index": old_index, "new_index": new_index}
    return {"field": "series_index", "rule": rule_id, "library": library,
            "books": changes}


# What: Whole numbers without a trailing .0.
def format_index(value):
    """Render whole series numbers without a trailing .0."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return value
    return int(number) if number.is_integer() else number
