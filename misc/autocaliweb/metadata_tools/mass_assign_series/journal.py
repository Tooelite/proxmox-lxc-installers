# SPDX-License-Identifier: GPL-3.0-or-later
"""Separate assignment history, with the same lock as metadata cleanup.

What: The tool's own history records, stored apart from cleanup
      records but locked together with them.
When: Used for every preview, apply, undo and history view.
How:  Subclass of the shared Journal with its own directory; locked()
      forwards to the cleanup lock so both tools never write at the
      same time.
Where: metadata_tools/mass_assign_series/journal.py.
"""

from ..shared.journal import Journal


class AssignmentJournal(Journal):
    # What: Cleanup journal plus a separate assignment store.
    # What: Assignment records in their own directory.
    def __init__(self, directory):
        super().__init__(directory / "mass_assign_series_history")
        self.shared = Journal(directory / "metadata_cleanup_history")

    # What: Borrows the cleanup lock so both tools stay serial.
    def locked(self):
        return self.shared.locked()
