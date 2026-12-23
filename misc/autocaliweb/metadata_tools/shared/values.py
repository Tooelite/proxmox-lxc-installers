# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared metadata values, matching and input validation."""

from dataclasses import dataclass
from fnmatch import translate
import re
import unicodedata

FIELDS = ("tags", "authors", "series", "publishers")


@dataclass(frozen=True)
class Value:
    id: int
    name: str
    books: tuple[int, ...]


def field_name(value):
    if value not in FIELDS:
        raise ValueError("Unsupported metadata field")
    return value


def positive_id(value):
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal():
        raise ValueError("Invalid identifier")
    if len(value) > 19 or not 0 < int(value) <= 2**63 - 1:
        raise ValueError("Invalid identifier")
    return int(value)


def fold(name):
    # Adapted from NextGen cps/services/value_map.py: fold().
    text = unicodedata.normalize("NFKD", name or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(text.casefold().split())


def index_values(field, values):
    if field not in FIELDS:
        raise ValueError("Unsupported metadata field")
    result = {}
    for value in values:
        if value.id in result:
            raise ValueError("Duplicate metadata ID")
        result[value.id] = value
    return result


def search_values(field, values, mode, query):
    """Match visible category names; each nonempty line is an alternative."""
    if mode not in ("contains", "exact", "like"):
        raise ValueError("Unsupported search mode")
    terms = [line for line in query.splitlines() if line.strip()]
    if field == "authors":
        terms = [term.replace("|", ",") for term in terms]
    if mode == "contains":
        terms = [term.casefold() for term in terms]
    if mode == "like":
        # SQL LIKE wildcards, not shell glob syntax. Match Unicode case-insensitively.
        wildcards = {"%": "*", "_": "?", "*": "[*]", "?": "[?]", "[": "[[]"}
        patterns = [re.compile(translate("".join(wildcards.get(char, char) for char in term)),
                               re.IGNORECASE) for term in terms]
    matches = []
    for value in index_values(field, values).values():
        name = value.name.replace("|", ",") if field == "authors" else value.name
        if mode == "exact":
            matched = name in terms
        elif mode == "contains":
            matched = any(term in name.casefold() for term in terms)
        else:
            matched = any(pattern.match(name) for pattern in patterns)
        if matched:
            matches.append(value)
    return tuple(sorted(matches, key=lambda v: (-len(v.books), v.name, v.id)))
