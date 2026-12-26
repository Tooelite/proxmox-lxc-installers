# SPDX-License-Identifier: GPL-3.0-or-later
"""Separate guess history, with the same lock as metadata cleanup.

What: The tool's own history records, stored apart from cleanup
      records but locked together with them.
When: Used for every preview, apply, undo and history view.
How:  Subclass of the shared Journal with its own directory; locked()
      forwards to the cleanup lock so all tools never write at the
      same time.
Where: metadata_tools/guess_series_numbers/journal.py.
"""

from ..shared.journal import Journal


class GuessJournal(Journal):
    # What: Cleanup journal plus a separate guess store.
    # What: Guess records in their own directory.
    def __init__(self, directory):
        super().__init__(directory / "guess_series_numbers_history")
        self.shared = Journal(directory / "metadata_cleanup_history")

    # What: Borrows the cleanup lock so all tools stay serial.
    def locked(self):
        return self.shared.locked()
