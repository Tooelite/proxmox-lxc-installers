# SPDX-License-Identifier: GPL-3.0-or-later
"""Candidate detection and explicit merge previews for ACW metadata entities.

What: The pure search side: which values look like duplicates, and
      what a merge would change, without touching the library.
When: Runs on every page view, preview and batch planning.
How:  Folded keys and one-edit typo detection group values; the
      preview computes before/after memberships per book. Pure data,
      no database or Calibre access.
Where: metadata_tools/metadata_cleanup; used by page.py and merge.py.
"""

from collections import defaultdict
from dataclasses import dataclass
import unicodedata

from ..shared.values import Value, fold, index_values


# What: A group of values with the reasons they matched.
@dataclass(frozen=True)
class Candidate:
    values: tuple[Value, ...]
    reasons: tuple[str, ...]


# What: One book's memberships before and after a merge.
@dataclass(frozen=True)
class BookChange:
    book_id: int
    before: tuple[int, ...]
    after: tuple[int, ...]


# What: The complete preview of one merge.
@dataclass(frozen=True)
class MergePreview:
    field: str
    target: Value
    sources: tuple[Value, ...]
    changes: tuple[BookChange, ...]


# What: Case and whitespace folded key.
def _fold(name):
    return " ".join(unicodedata.normalize("NFC", name).casefold().split())


# What: Folded key that also ignores separator characters.
def _separator_fold(name):
    return " ".join("".join(
        " " if c in "-‐‑–—_" else c for c in _fold(name)
    ).split())


# What: True for names one small edit apart.
def _one_edit(a, b):
    """One insertion, deletion, substitution or adjacent transposition."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    if len(a) < len(b):
        i = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), len(a))
        return a[i:] == b[i + 1:]
    differences = [i for i, (x, y) in enumerate(zip(a, b)) if x != y]
    return len(differences) == 1 or (
        len(differences) == 2 and differences[1] == differences[0] + 1
        and a[differences[0]] == b[differences[1]]
        and a[differences[1]] == b[differences[0]]
    )


# What: Value id pairs that differ by one typo.
def _typo_pairs(values):
    # Deletion signatures avoid comparing every name against every other name.
    # Limit to moderately sized names; short strings are too ambiguous.
    signatures = defaultdict(set)
    names = defaultdict(set)
    for value in values:
        name = _fold(value.name)
        if 5 <= len(name) <= 128:
            names[name].add(value.id)
    seen = set()
    for name in sorted(names):
        keys = {name, *(name[:i] + name[i + 1:] for i in range(len(name)))}
        nearby = set().union(*(signatures[key] for key in keys))
        for other in nearby:
            if _one_edit(name, other):
                for left in names[name]:
                    for right in names[other]:
                        seen.add(tuple(sorted((left, right))))
        for key in keys:
            signatures[key].add(name)
    return seen


# What: Author name with swapped first and last name.
def _author_order(name):
    # Calibre stores a literal comma in an author name as a pipe.
    parts = _fold(name).replace("|", ",").split(",")
    if len(parts) == 2 and all(part.strip() for part in parts):
        return " ".join((parts[1].strip(), parts[0].strip()))
    return _fold(name)


# What: All duplicate candidates with their match reasons.
def candidates(field, values, *, include_typos=False):
    """Return overlapping suggestions, never a canonical name or automatic merge."""
    values = tuple(index_values(field, values).values())
    rules = [("case/whitespace", _fold), ("diacritics", fold),
             ("separators", _separator_fold)]
    if field == "authors":
        rules.append(("author order", _author_order))
    rules.append(("combined variants", lambda name: _separator_fold(fold(
        _author_order(name) if field == "authors" else name))))
    groups = defaultdict(list)
    for reason, key in rules:
        buckets = defaultdict(list)
        for value in values:
            folded = key(value.name)
            if folded:
                buckets[folded].append(value)
        for bucket in buckets.values():
            if len(bucket) < 2:
                continue
            ids = tuple(sorted(v.id for v in bucket))
            if reason != "combined variants" or ids not in groups:
                groups[ids].append(reason)
    if include_typos:
        for ids in _typo_pairs(values):
            groups[ids].append("possible typo")
    by_id = {v.id: v for v in values}
    return tuple(
        Candidate(tuple(sorted((by_id[i] for i in ids),
                               key=lambda v: (-len(v.books), v.name, v.id))),
                  tuple(reasons))
        for ids, reasons in sorted(groups.items())
    )



# What: The before/after book memberships for one merge.
def preview_merge(field, values, target_id, source_ids):
    """Preview merging existing IDs; preserve unrelated metadata memberships.

    No persistence or filesystem operations are performed. Memberships are
    sets, not author ordering; applying an author merge requires ACW's own
    author/path handling.
    """
    by_id = index_values(field, values)
    source_ids = tuple(source_ids)
    sources = set(source_ids)
    if not sources or len(sources) != len(source_ids) or target_id in sources:
        raise ValueError("Select distinct source IDs and a different target ID")
    if not (sources | {target_id}) <= by_id.keys():
        raise ValueError("Unknown metadata ID")
    affected = {book for i in sources for book in by_id[i].books}
    memberships = defaultdict(set)
    for value in by_id.values():
        for book in affected.intersection(value.books):
            memberships[book].add(value.id)
    changes = []
    for book in sorted(affected):
        before = memberships[book]
        after = (before - sources) | {target_id}
        changes.append(BookChange(book, tuple(sorted(before)), tuple(sorted(after))))
    return MergePreview(field, by_id[target_id],
                        tuple(by_id[i] for i in sorted(sources)), tuple(changes))

