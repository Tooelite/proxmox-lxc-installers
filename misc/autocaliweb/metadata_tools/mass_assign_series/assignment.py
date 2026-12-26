# SPDX-License-Identifier: GPL-3.0-or-later
"""Search visible books and prepare explicit series assignments.

What: The planning side of the tool: build the book rows for review
      and turn a confirmed selection into a concrete plan.
When: Runs when the admin searches, previews or confirms.
How:  Works on plain data from the shared search; no database or
      Calibre access here, so the logic stays testable.
Where: metadata_tools/mass_assign_series; called by routes.py and
       the native script.
"""

from dataclasses import dataclass
from math import isfinite

from ..shared.search import SearchGroup, search, selection
from ..shared.values import fold


# What: One matching book with its current series and index.
@dataclass(frozen=True)
class BookRow:
    id: int
    title: str
    authors: tuple[str, ...]
    series: tuple[str, ...]
    series_index: float


# What: One row per matching book, with current metadata.
def book_rows(groups, titles, authors, series, indices):
    """Show every matching book once, with its current metadata for review."""
    ids = {bid for group in groups for bid in group.books}
    names = {bid: [] for bid in ids}
    series_names = {bid: [] for bid in ids}
    for values, target, is_author in ((authors, names, True), (series, series_names, False)):
        for value in values:
            name = value.name.replace("|", ",") if is_author else value.name
            for bid in ids.intersection(value.books):
                target[bid].append(name)
    return tuple(BookRow(bid, titles[bid], tuple(sorted(names[bid], key=str.casefold)),
                         tuple(sorted(series_names[bid], key=str.casefold)), indices[bid])
                 for bid in sorted(ids, key=lambda bid: (titles[bid].casefold(), bid)))


# What: One clean series name, matching an existing spelling.
def target_name(target, names):
    """Reuse the exact existing spelling; reject ambiguous case variants."""
    if (not isinstance(target, str) or not target.strip() or target != target.strip()
            or any(ord(char) < 32 for char in target) or not fold(target)):
        raise ValueError("Enter one series without surrounding spaces")
    matches = {name for name in names if name.casefold() == target.casefold()}
    if matches and matches != {target}:
        raise ValueError("Series spelling is ambiguous or differs from an existing series")
    return target


# What: The change set: which books get which series and index.
def plan_assignment(selected, books, target, mode, names):
    """Assign one series per book without changing its series index."""
    if mode not in ("add", "replace"):
        raise ValueError("Invalid assignment mode")
    target = target_name(target, names)
    changes = {}
    if not selected or not selected <= books.keys():
        raise ValueError("Selected books changed or are not accessible")
    for bid in sorted(selected):
        book = books[bid]
        if not book["uuid"]:
            raise ValueError("Book identity unavailable")
        before = list(book["series"])
        if len(before) > 1:
            raise ValueError("Book has multiple existing series")
        if before == [target] or (mode == "add" and before):
            continue
        try:
            index = float(book["series_index"])
        except (ValueError, TypeError) as exc:
            raise ValueError("Invalid series index") from exc
        if not isfinite(index):
            raise ValueError("Invalid series index")
        changes[str(bid)] = {"uuid": book["uuid"], "old_names": before,
                             "new_names": [target], "series_index": index}
    if not changes:
        raise ValueError("No existing books would change")
    return {"field": "series", "target": target, "mode": mode, "books": changes}
