# SPDX-License-Identifier: GPL-3.0-or-later
"""Compatibility re-export of the shared search helpers.

What: Re-exports the shared search helpers for this tool.
When: Imported by this tool's routes and tests.
How:  One import from ..shared.search; no code of its own.
Where: metadata_tools/guess_series_numbers/search.py.
"""

from ..shared.search import MODES, METADATA_MODES, SearchGroup, search, selection, validate_search

__all__ = ["MODES", "METADATA_MODES", "SearchGroup", "search", "selection", "validate_search"]
