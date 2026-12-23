# SPDX-License-Identifier: GPL-3.0-or-later
"""Separate assignment history, with the same lock as metadata cleanup."""

from ..shared.journal import Journal


class AssignmentJournal(Journal):
    def __init__(self, directory):
        super().__init__(directory / "mass_assign_series_history")
        self.shared = Journal(directory / "metadata_cleanup_history")

    def locked(self):
        return self.shared.locked()
