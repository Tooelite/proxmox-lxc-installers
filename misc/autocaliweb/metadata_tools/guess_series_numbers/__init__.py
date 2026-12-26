# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent admin workflow for guessing series numbers from titles.

What: The guess tool: read series numbers from book titles and review
      the proposals before anything is written.
When: Used by admins on the /admin/guess-series-numbers page.
How:  Title analysis in extraction.py, planning in planning.py, the
      web layer in routes.py, writes through native.py.
Where: metadata_tools/guess_series_numbers, inside the addon package.
"""
