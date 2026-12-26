# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared metadata and Calibre operations.

What: Building blocks shared by the three metadata tools: value
      matching, search, journal, native script calls and routes.
When: Used by the tools at runtime, never on its own.
How:  Each tool imports the pieces it needs from this subpackage.
Where: metadata_tools/shared, inside the addon package.
"""
