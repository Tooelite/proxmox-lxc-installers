# SPDX-License-Identifier: GPL-3.0-or-later
"""Separate guess history, with the same lock as metadata cleanup."""

from ..shared.journal import Journal


class GuessJournal(Journal):
    def __init__(self, directory):
        super().__init__(directory / "guess_series_numbers_history")
        self.shared = Journal(directory / "metadata_cleanup_history")

    def locked(self):
        return self.shared.locked()
