# SPDX-License-Identifier: GPL-3.0-or-later
"""Validate admin form selections and prepare read-only page data.

What: The page layer: scan results, pagination and the checks on
      whatever the admin selected in the form.
When: Runs on every visit of the cleanup page and on every preview.
How:  Validates ids and spellings against the current visible values
      and refuses stale or unknown selections.
Where: metadata_tools/metadata_cleanup/page.py; called by routes.py.
"""

from dataclasses import dataclass

from ..shared.values import field_name, positive_id, search_values
from .analysis import Candidate, candidates, preview_merge


# What: One scan page: groups, counts and search state.
@dataclass(frozen=True)
class Scan:
    field: str
    include_typos: bool
    groups: tuple
    value_count: int
    page: int
    pages: int
    total_groups: int
    mode: str = "auto"
    query: str = ""
    match_count: int = 0


PAGE_SIZE = 50


# What: The scan for one page: auto candidates or search.
def scan(field, values, include_typos=False, page=1, mode="auto", query=""):
    values = tuple(values)
    field = field_name(field)
    match_count = 0
    if mode == "auto":
        groups = candidates(field, values, include_typos=include_typos)
        query = ""
    else:
        matches = search_values(field, values, mode, query)
        match_count = len(matches)
        # Keep all matches together so a user can choose any existing target.
        groups = (Candidate(matches, ("manual search",)),) if matches else ()
    pages = max(1, (len(groups) + PAGE_SIZE - 1) // PAGE_SIZE)
    if not 1 <= page <= pages:
        raise ValueError("Invalid page")
    start = (page - 1) * PAGE_SIZE
    return Scan(field, include_typos, groups[start:start + PAGE_SIZE], len(values),
                page, pages, len(groups), mode, query, match_count)


# What: A preview built from submitted ids.
def merge_preview(field, values, target, sources):
    """Only supplied existing, visible IDs can enter a preview."""
    return preview_merge(field_name(field), values, positive_id(target),
                         [positive_id(source) for source in sources])


# What: One validated group with optional keep value.
def group_selection(field, values, target, sources, keep=None):
    """Validate the selected IDs and optional edited spelling."""
    target = positive_id(target)
    sources = [positive_id(source) for source in sources]
    names = {v.id: v.name.replace("|", ",") if field == "authors" else v.name for v in values}
    if target not in names or target in sources or len(set(sources)) != len(sources) or not set(sources) <= names.keys():
        raise ValueError("Invalid group selection. Analyze again.")
    if keep is not None and (not isinstance(keep, str) or not keep.strip()):
        raise ValueError("Enter a keep value")
    if keep is not None and field == "authors":
        keep = keep.replace("|", ",")
    if keep is not None and keep != names[target]:
        return target, sources, keep
    if not sources:
        raise ValueError("Select at least one replacement or edit the keep value")
    return target, sources


# What: Validated groups from the current page only.
def selected_groups(result, selections):
    """Accept only distinct candidate groups from the current scan page."""
    if not isinstance(selections, list) or not 2 <= len(selections) <= len(result.groups):
        raise ValueError("Select at least two candidate groups on this page")
    selected, seen = [], set()
    for entry in selections:
        if not isinstance(entry, dict):
            raise ValueError("Invalid group selection")
        group = entry.get("group")
        if type(group) is not int or not 0 <= group < len(result.groups) or group in seen:
            raise ValueError("Candidate groups changed. Analyze again.")
        sources = entry.get("sources")
        if not isinstance(sources, list):
            raise ValueError("Invalid group selection")
        seen.add(group)
        selected.append(group_selection(result.field, result.groups[group].values,
                                       entry.get("target"), sources, entry.get("keep")))
    return selected
