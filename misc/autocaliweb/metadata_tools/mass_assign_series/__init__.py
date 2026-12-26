# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent admin workflow for assigning series to selected books.

What: The mass assign tool: search visible books, review their series
      and assign one series to many books at once.
When: Used by admins on the /admin/mass-assign-series page.
How:  Search and planning live in assignment.py, the web layer in
      routes.py, and the actual writes run through native.py.
Where: metadata_tools/mass_assign_series, inside the addon package.
"""
