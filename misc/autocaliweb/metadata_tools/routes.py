# SPDX-License-Identifier: GPL-3.0-or-later
"""Stable import for the AutoCaliWeb patch.

What: Re-exports the Flask blueprints of all three metadata tools.
When: The ACW patch registers these blueprints at server startup.
How:  Three imports from the tool subpackages; the routes themselves
      live in each tool's routes.py.
Where: The pinned patch in ACW main.py imports this module by name.
"""

from .guess_series_numbers.routes import guess_series_numbers
from .mass_assign_series.routes import mass_assign_series
from .metadata_cleanup.routes import metadata_cleanup

__all__ = ["guess_series_numbers", "mass_assign_series", "metadata_cleanup"]
