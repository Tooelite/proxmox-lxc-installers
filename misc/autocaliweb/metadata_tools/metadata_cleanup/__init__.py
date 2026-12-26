# SPDX-License-Identifier: GPL-3.0-or-later
"""Metadata analysis, cleanup and saved mappings.

What: The cleanup tool: find overlapping metadata values, preview
      merges and store saved mappings for incoming books.
When: Used by admins on /admin/metadata-cleanup and by ACW whenever
      a book is edited or imported.
How:  Candidate search in analysis.py, planning in merge.py and
      page.py, the web layer in routes.py, native writes in native.py.
Where: metadata_tools/metadata_cleanup, inside the addon package.
"""
