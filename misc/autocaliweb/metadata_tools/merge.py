# SPDX-License-Identifier: GPL-3.0-or-later
"""Stable import for the AutoCaliWeb patch."""

from .metadata_cleanup.merge import apply_ingest_rules

__all__ = ["apply_ingest_rules"]
