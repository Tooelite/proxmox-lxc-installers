# SPDX-License-Identifier: GPL-3.0-or-later
"""Stable import for the AutoCaliWeb patch.

What: Re-exports map_incoming, the ingest hook of metadata cleanup.
When: The ACW patch imports from here while books are ingested.
How:  One import from the cleanup subpackage; the code itself lives
      in metadata_cleanup/acw.py.
Where: The pinned patch in ACW main.py imports this module by name.
"""

from .metadata_cleanup.acw import map_incoming

__all__ = ["map_incoming"]
