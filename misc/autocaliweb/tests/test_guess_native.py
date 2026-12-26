"""Tests for the native apply and undo step of Guess Series Numbers.

What: Checks how a confirmed guess is written through the Calibre
      cache: the roundtrip with exclusions, every preflight rejection
      of stale data, and how partial failures are recorded.
When: Runs with the local regression suite, after every change to the
      guess native module or to this suite.
How:  A small fake cache stands in for the real Calibre one; it
      records every write, and each test applies or undoes a record
      and checks the cache, the journal, or the expected error.
Where: Part of the metadata tools test suite in misc/autocaliweb/tests;
       runs without a live Calibre installation.
"""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from metadata_tools.guess_series_numbers.journal import GuessJournal
from metadata_tools.guess_series_numbers.native import execute


class Cache:
    """Small contract double for the native series index setter."""

    # What: Minimal Calibre cache double: three books, two series,
    #      stored indices, and a list that records every write.
    # Where: Only this suite uses it; it follows the call surface the
    #        native module expects from the real cache.

    library_id = "library"

    def __init__(self):
        self.series = {1: ["Saga"], 2: ["Saga"], 3: ["Other"]}
        self.names = {1: "Saga", 2: "Other"}
        self.indices = {1: 0.5, 2: 1.5, 3: 42.0}
        self.writes = []

    def field_for(self, field, bid):
        # What: Return the stored uuid or series index of one book.
        if field == "uuid":
            return f"u{bid}"
        assert field == "series_index"
        return self.indices[bid]

    def field_ids_for(self, field, bid):
        # What: Return the item ids of a book's series names.
        return tuple(self.get_item_id(field, name) for name in self.series[bid])

    def get_item_name(self, field, item):
        return self.names[item]

    def get_id_map(self, field):
        return dict(self.names)

    def get_item_id(self, field, name):
        return next((i for i, n in self.names.items()
                     if n.casefold() == name.casefold()), None)

    def formats(self, bid):
        return ()

    def reload_from_db(self):
        # What: No-op; the real cache reloads from the database here.
        pass

    def set_field(self, field, values, allow_case_change=True):
        # What: Record and apply one series index write.
        assert field == "series_index"
        self.writes.append(dict(values))
        self.indices.update(values)
        return set(values)


class GuessNativeTest(unittest.TestCase):
    # What: Suite for execute(), the only entry point the routes use
    #      for apply and undo.

    def setUp(self):
        # How: A fresh journal directory and cache per test, so no
        #      state leaks between tests.
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.journal = GuessJournal(Path(temp.name))
        self.cache = Cache()

    def propose(self, changes):
        # What: Helper that builds and records a guess plan from the
        #      current cache state (uuid, series, old and new index).
        plan = {"field": "series_index", "rule": "trailing_number",
                "library": "library",
                "books": {str(bid): {"uuid": f"u{bid}",
                                     "series": self.cache.series[bid][0],
                                     "old_index": self.cache.indices[bid],
                                     "new_index": new}
                          for bid, new in changes.items()}}
        return self.journal.propose(plan, "admin")

    def test_apply_undo_roundtrip(self):
        # What: Apply writes the new indices and marks the record
        #      applied with its book list; undo restores the old
        #      indices and marks it undone.
        record = self.propose({1: 1.0, 2: 2.0})
        self.assertEqual(execute(self.cache, self.journal, record, "apply"), {1, 2})
        self.assertEqual(self.cache.indices, {1: 1.0, 2: 2.0, 3: 42.0})
        self.assertEqual(self.journal.read(record["id"])["state"], "applied")
        self.assertEqual(self.journal.read(record["id"])["applied_books"], ["1", "2"])
        execute(self.cache, self.journal, record, "undo")
        self.assertEqual(self.cache.indices, {1: 0.5, 2: 1.5, 3: 42.0})
        self.assertEqual(self.journal.read(record["id"])["state"], "undone")

    def test_apply_with_exclude_and_undo_only_applied(self):
        # What: Excluded books stay untouched, undo only reverses what
        #      was applied, and undo-time exclusions or a fully
        #      excluded plan are rejected.
        record = self.propose({1: 1.0, 2: 2.0})
        execute(self.cache, self.journal, record, "apply", ["2"])
        self.assertEqual(self.cache.indices, {1: 1.0, 2: 1.5, 3: 42.0})
        self.assertEqual(self.journal.read(record["id"])["applied_books"], ["1"])
        with self.assertRaisesRegex(ValueError, "Invalid excluded books"):
            execute(self.cache, self.journal, record, "undo", ["1"])
        execute(self.cache, self.journal, record, "undo")
        self.assertEqual(self.cache.indices, {1: 0.5, 2: 1.5, 3: 42.0})
        with self.assertRaisesRegex(ValueError, "No selected books"):
            execute(self.cache, self.journal, self.propose({3: 1.0}), "apply", ["3"])

    def test_preflight_rejects_identity_series_and_index_changes(self):
        # What: Before any write, the stored uuid, series and index
        #      are compared with the plan; any difference aborts the
        #      apply with a preview-again error and writes nothing.
        record = self.propose({1: 1.0, 2: 2.0})
        with patch.object(self.cache, "field_for",
                          side_effect=lambda f, b: "x" if f == "uuid" else self.cache.indices[b]):
            with self.assertRaisesRegex(ValueError, "identity"):
                execute(self.cache, self.journal, record, "apply")
        self.cache.series[1] = ["Other"]
        with self.assertRaisesRegex(ValueError, "changed; preview again"):
            execute(self.cache, self.journal, record, "apply")
        self.cache.series[1] = []
        with self.assertRaisesRegex(ValueError, "series changed; preview again"):
            execute(self.cache, self.journal, record, "apply")
        self.cache.series[1] = ["Saga"]
        self.cache.indices[1] = 0.75
        with self.assertRaisesRegex(ValueError, "changed; preview again"):
            execute(self.cache, self.journal, record, "apply")
        self.cache.indices[1] = 0.5
        self.assertFalse(self.cache.writes)

    def test_conflict_after_apply_blocks_undo(self):
        # What: If an index changed after the apply, the undo is
        #      refused instead of overwriting the newer value.
        record = self.propose({1: 1.0})
        execute(self.cache, self.journal, record, "apply")
        self.cache.indices[1] = 5.0
        with self.assertRaisesRegex(ValueError, "changed; preview again"):
            execute(self.cache, self.journal, record, "undo")
        self.assertEqual(len(self.cache.writes), 1)

    def test_rejects_foreign_plans(self):
        # What: A plan for another field or another library, and an
        #      undo of a record that was never applied, are all
        #      rejected without any write.
        record = self.propose({1: 1.0})
        record["plan"]["field"] = "series"
        with self.assertRaisesRegex(ValueError, "Library identity changed"):
            execute(self.cache, self.journal, record, "apply")
        record["plan"]["field"] = "series_index"
        record["plan"]["library"] = "other"
        with self.assertRaisesRegex(ValueError, "Library identity changed"):
            execute(self.cache, self.journal, record, "apply")
        record["plan"]["library"] = "library"
        with self.assertRaisesRegex(ValueError, "not ready"):
            execute(self.cache, self.journal, record, "undo")
        self.assertFalse(self.cache.writes)

    def test_partial_failure_records_reloaded_indexes(self):
        # What: If Calibre fails mid-apply, the cache is reloaded, the
        #      metadata queue gets the touched books, and the record
        #      stores the actual state of every book as "partial".
        record = self.propose({1: 1.0, 2: 2.0})

        def fail(*args, **kwargs):
            # The cache says both books changed, but only one database write
            # was committed before Calibre failed.
            self.cache.indices[1] = 1.0
            raise OSError("simulated failure")

        with patch.object(self.cache, "set_field", side_effect=fail), \
                patch.object(self.cache, "reload_from_db") as reload_cache, \
                patch("metadata_tools.guess_series_numbers.native.queue_metadata") as queue:
            with self.assertRaises(OSError):
                execute(self.cache, self.journal, record, "apply")
            reload_cache.assert_called_once_with()
            queue.assert_called_once_with(self.cache, {1})
        saved = self.journal.read(record["id"])
        self.assertEqual(saved["state"], "partial")
        self.assertEqual(saved["failure"], "simulated failure")
        self.assertEqual(saved["results"]["1"]["actual_index"], 1.0)
        self.assertEqual(saved["results"]["2"]["actual_index"], 1.5)

    def test_failed_reload_does_not_report_unverified_indexes(self):
        # What: If the reload after a failure also fails, the record
        #      reports no actual indexes for the unverified books and
        #      queues nothing; only the exclusion is recorded as known.
        record = self.propose({1: 1.0, 2: 2.0})
        with patch.object(self.cache, "set_field", side_effect=OSError("write failed")), \
                patch.object(self.cache, "reload_from_db", side_effect=OSError("reload failed")), \
                patch("metadata_tools.guess_series_numbers.native.queue_metadata") as queue:
            with self.assertRaisesRegex(OSError, "write failed"):
                execute(self.cache, self.journal, record, "apply", ["2"])
            queue.assert_not_called()
        saved = self.journal.read(record["id"])
        self.assertEqual(saved["state"], "partial")
        self.assertEqual(saved["failure"], "write failed")
        self.assertEqual(saved["results"]["2"]["reason"], "Excluded by administrator")
        for key in ("1",):
            self.assertNotIn("actual_index", saved["results"][key])
            self.assertIn("verify", saved["results"][key]["reason"])

    def test_failed_undo_reloads_and_reports_verified_changes(self):
        # What: A failed undo also reloads and queues, and the partial
        #      record stores the verified actual index of the book.
        record = self.propose({1: 1.0})
        execute(self.cache, self.journal, record, "apply")

        def fail(*args, **kwargs):
            self.cache.indices[1] = 0.5
            raise OSError("undo failed")

        with patch.object(self.cache, "set_field", side_effect=fail), \
                patch.object(self.cache, "reload_from_db") as reload_cache, \
                patch("metadata_tools.guess_series_numbers.native.queue_metadata") as queue:
            with self.assertRaisesRegex(OSError, "undo failed"):
                execute(self.cache, self.journal, record, "undo")
            reload_cache.assert_called_once_with()
            queue.assert_called_once_with(self.cache, {1})
        saved = self.journal.read(record["id"])
        self.assertEqual(saved["state"], "partial")
        self.assertEqual(saved["results"]["1"]["actual_index"], 0.5)

    def test_separate_journal_and_shared_lock(self):
        # What: Guess keeps its own journal directory; only the lock
        #      file is shared with the other tools.
        record = self.propose({1: 1.0})
        self.assertFalse((self.journal.shared.directory / (record["id"] + ".json")).exists())
        self.assertTrue((self.journal.shared.directory / ".lock").exists())


if __name__ == "__main__":
    unittest.main()
