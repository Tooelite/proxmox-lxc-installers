# SPDX-License-Identifier: GPL-3.0-or-later
"""Stable import for the AutoCaliWeb patch.

What: Re-exports apply_ingest_rules, the ingest rule engine of the
      cleanup tool.
When: The ACW patch imports from here while books are ingested.
How:  One import from the cleanup subpackage; the code itself lives
      in metadata_cleanup/merge.py.
Where: The pinned patch in ACW main.py imports this module by name.
"""

from .metadata_cleanup.merge import apply_ingest_rules

__all__ = ["apply_ingest_rules"]
