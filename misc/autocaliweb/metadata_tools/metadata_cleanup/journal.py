# SPDX-License-Identifier: GPL-3.0-or-later
"""Cleanup history and saved rules."""

import json

from ..shared.journal import Journal as BaseJournal
from .rules import clean_rules


class Journal(BaseJournal):
    def _rule_store(self):
        try:
            with (self.directory / "value-map.json").open(encoding="utf-8") as file:
                store = json.load(file)
        except FileNotFoundError:
            return {}
        if not isinstance(store, dict) or any(not isinstance(value, dict) for value in store.values()):
            raise ValueError("Invalid metadata rule store")
        return store

    def read_rules(self, library):
        return {field: clean_rules(field, entries)
                for field, entries in self._rule_store().get(library, {}).items()}

    def write_rules(self, library, field, entries):
        """Caller holds locked(); keep other libraries and fields unchanged."""
        entries = clean_rules(field, entries)
        store = self._rule_store()
        store.setdefault(library, {})[field] = entries
        self._write(self.directory / "value-map.json", store)
