# SPDX-License-Identifier: GPL-3.0-or-later
"""Combinable search over visible books, shared by the metadata tools.

What: The combined metadata and title search used by the two newer
      tools, with validation, grouping and selection of results.
When: Runs on every visit of the search forms of those tools.
How:  Search semantics follow the established mass_assign_series
      addon: OR within each enabled search, AND between enabled
      filters, and no results at all until the admin enables at
      least one filter.
Where: metadata_tools/shared; used by mass assign series and guess
       series numbers.
"""

from dataclasses import dataclass

from .values import Value, field_name, positive_id, search_values

MODES = ("contains", "exact", "like")
METADATA_MODES = (*MODES, "empty")


# What: One result group: a value name and its books.
@dataclass(frozen=True)
class SearchGroup:
    name: str
    books: tuple[int, ...]


# What: Rejects enabled searches with empty queries.
def validate_search(mode, query, title_mode, title_query, *, metadata_enabled, title_enabled):
    """Validate only enabled search criteria."""
    if mode not in METADATA_MODES or title_mode not in MODES:
        raise ValueError("Unsupported search mode")
    if metadata_enabled and mode != "empty" and not query.strip():
        raise ValueError("Enter metadata search values or select Is empty")
    if title_enabled and not title_query.strip():
        raise ValueError("Enter book titles")


# What: The grouped results for the enabled filters.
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


# What: Submitted ids, allowed only from current results.
def selection(groups, submitted):
    """Reject IDs not in the current result; count overlapping books once."""
    selected = {positive_id(value) for value in submitted}
    allowed = {i for group in groups for i in group.books}
    if not selected or not selected <= allowed:
        raise ValueError("Select books from the current search results")
    return selected
