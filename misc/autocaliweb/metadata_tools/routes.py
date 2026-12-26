# SPDX-License-Identifier: GPL-3.0-or-later
"""Stable import for the AutoCaliWeb patch."""

from .guess_series_numbers.routes import guess_series_numbers
from .mass_assign_series.routes import mass_assign_series
from .metadata_cleanup.routes import metadata_cleanup

__all__ = ["guess_series_numbers", "mass_assign_series", "metadata_cleanup"]
