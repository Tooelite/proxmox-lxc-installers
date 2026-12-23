# SPDX-License-Identifier: GPL-3.0-or-later
"""Search visible books and prepare explicit series assignments."""

from dataclasses import dataclass
from math import isfinite

from ..shared.values import Value, field_name, fold, positive_id, search_values

MODES = ("contains", "exact", "like")
METADATA_MODES = (*MODES, "empty")


@dataclass(frozen=True)
class SearchGroup:
    name: str
    books: tuple[int, ...]


def validate_search(mode, query, title_mode, title_query, *, metadata_enabled, title_enabled):
    """Validate only enabled search criteria."""
    if mode not in METADATA_MODES or title_mode not in MODES:
        raise ValueError("Unsupported search mode")
    if metadata_enabled and mode != "empty" and not query.strip():
        raise ValueError("Enter metadata search values or select Is empty")
    if title_enabled and not title_query.strip():
        raise ValueError("Enter book titles")


def search(field, values, titles, mode, query, title_mode, title_query, *,
           metadata_enabled, title_enabled):
    """OR within each enabled search, AND between enabled filters."""
    field_name(field)
    validate_search(mode, query, title_mode, title_query,
                    metadata_enabled=metadata_enabled, title_enabled=title_enabled)
    if not metadata_enabled and not title_enabled:
        return ()
    matched = set(titles)
    if title_enabled:
        # Titles share the search semantics, without author comma conversion.
        matched = {v.id for v in search_values("tags", (
            Value(i, title, ()) for i, title in titles.items()), title_mode, title_query)}
    def ordered(ids):
        return tuple(sorted(ids, key=lambda i: (titles[i].casefold(), i)))
    if metadata_enabled and mode == "empty":
        # A book is missing metadata only when it has no linked value.
        matched.difference_update(bid for value in values for bid in value.books)
    if not metadata_enabled or mode == "empty":
        return (SearchGroup("", ordered(matched)),) if matched else ()
    groups = []
    for value in search_values(field, values, mode, query):
        ids = matched.intersection(value.books)
        if ids:
            name = value.name.replace("|", ",") if field == "authors" else value.name
            groups.append(SearchGroup(name, ordered(ids)))
    return tuple(groups)


@dataclass(frozen=True)
class BookRow:
    id: int
    title: str
    authors: tuple[str, ...]
    series: tuple[str, ...]
    series_index: float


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


def selection(groups, submitted):
    """Reject IDs not in the current result; count overlapping books once."""
    selected = {positive_id(value) for value in submitted}
    allowed = {i for group in groups for i in group.books}
    if not selected or not selected <= allowed:
        raise ValueError("Select books from the current search results")
    return selected


def target_name(target, names):
    """Reuse the exact existing spelling; reject ambiguous case variants."""
    if (not isinstance(target, str) or not target.strip() or target != target.strip()
            or any(ord(char) < 32 for char in target) or not fold(target)):
        raise ValueError("Enter one series without surrounding spaces")
    matches = {name for name in names if name.casefold() == target.casefold()}
    if matches and matches != {target}:
        raise ValueError("Series spelling is ambiguous or differs from an existing series")
    return target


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
