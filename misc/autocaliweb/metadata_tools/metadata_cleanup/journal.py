# SPDX-License-Identifier: GPL-3.0-or-later
"""Cleanup history and saved rules.

What: The cleanup journal plus the saved ingest mappings, stored in
      value-map.json next to the history records.
When: Used for every preview, apply, undo and rule edit.
How:  Extends the shared Journal with rule reading and writing; the
      rules are validated by rules.clean_rules before storage.
Where: metadata_tools/metadata_cleanup/journal.py.
"""

import json

from ..shared.journal import Journal as BaseJournal
from .rules import clean_rules


class Journal(BaseJournal):
    # What: History journal plus the value-map store.
    # What: The parsed value-map store, checked for shape.
    def _rule_store(self):
        try:
            with (self.directory / "value-map.json").open(encoding="utf-8") as file:
                store = json.load(file)
        except FileNotFoundError:
            return {}
        if not isinstance(store, dict) or any(not isinstance(value, dict) for value in store.values()):
            raise ValueError("Invalid metadata rule store")
        return store

    # What: The cleaned rules of one library.
    def read_rules(self, library):
        return {field: clean_rules(field, entries)
                for field, entries in self._rule_store().get(library, {}).items()}

    # What: Stores one field's rules, keeping the rest.
    def write_rules(self, library, field, entries):
        """Caller holds locked(); keep other libraries and fields unchanged."""
        entries = clean_rules(field, entries)
        store = self._rule_store()
        store.setdefault(library, {})[field] = entries
        self._write(self.directory / "value-map.json", store)
