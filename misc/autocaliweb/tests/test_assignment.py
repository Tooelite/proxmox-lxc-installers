import copy
import re
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from metadata_tools.shared.values import Value
from metadata_tools.mass_assign_series.assignment import (book_rows, plan_assignment, search, selection, target_name)
from metadata_tools.mass_assign_series.journal import AssignmentJournal
from metadata_tools.mass_assign_series.native import execute


class AssignmentTest(unittest.TestCase):
    def setUp(self):
        self.values = (Value(1, "Giesa| Werner", (1, 2)), Value(2, "W. Giesa", (2, 3)),
                       Value(3, "Other", (4,)))
        self.titles = {1: "Perry Rhodan 1", 2: "Perry Rhodan 2", 3: "Other", 4: "Perry Rhodan", 5: "No author"}
        self.books = {1: {"uuid": "b1", "series": ["Adventure"], "series_index": 42.0},
                      2: {"uuid": "b2", "series": ["SF"], "series_index": 2.5},
                      3: {"uuid": "b3", "series": [], "series_index": 1.0}}

    def test_intersection_and_multiple_terms(self):
        groups = search("authors", self.values, self.titles, "contains", "Giesa\nOther",
                        "like", "Perry Rhodan _", metadata_enabled=True, title_enabled=True)
        self.assertEqual({g.name: g.books for g in groups}, {"Giesa, Werner": (1, 2), "W. Giesa": (2,)})
        self.assertEqual(selection(groups, ["1", "2", "2"]), {1, 2})
        for bad in ([], ["3"], ["4"], ["0"], ["1", "3"]):
            with self.assertRaises(ValueError):
                selection(groups, bad)

    def test_title_only_and_metadata_only(self):
        groups = search("authors", self.values, self.titles, "contains", "Giesa", "exact", "No author",
                        metadata_enabled=False, title_enabled=True)
        self.assertEqual(groups[0].books, (5,))
        groups = search("authors", self.values, self.titles, "exact", "Giesa, Werner", "contains", "No author",
                        metadata_enabled=True, title_enabled=False)
        self.assertEqual(groups[0].books, (1, 2))
        self.assertEqual(search("authors", self.values, self.titles, "contains", "Giesa", "contains", "Perry",
                                metadata_enabled=False, title_enabled=False), ())

    def test_enabled_search_requires_values(self):
        for mode in ("contains", "exact", "like"):
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, "metadata search values"):
                search("authors", self.values, self.titles, mode, "  ", "contains", "Perry",
                       metadata_enabled=True, title_enabled=True)
        with self.assertRaisesRegex(ValueError, "book titles"):
            search("authors", self.values, self.titles, "contains", "Giesa", "contains", "",
                   metadata_enabled=True, title_enabled=True)
        with self.assertRaisesRegex(ValueError, "Unsupported search mode"):
            search("authors", (), self.titles, "contains", "Giesa", "bad", "x",
                   metadata_enabled=True, title_enabled=True)

    def test_empty_metadata_search_intersects_title_matches(self):
        titles = {1: "Gespenster Geschichten 1", 2: "Gespenster Geschichten 2",
                  3: "Other", 4: "Gespenster Geschichten 4"}
        # An empty-looking linked value is still a metadata association.
        values = (Value(1, "Gespenster Geschichten", (1,)), Value(2, "", (4,)))
        for field in ("series", "authors", "tags", "publishers"):
            with self.subTest(field=field):
                groups = search(field, values, titles, "empty", "ignored", "contains", "Gespenster Geschichten",
                                metadata_enabled=True, title_enabled=True)
                self.assertEqual(groups[0].books, (2,))
                self.assertEqual(selection(groups, ["2"]), {2})
                with self.assertRaises(ValueError):
                    selection(groups, ["1", "2"])
                self.assertEqual(search(field, values, titles, "empty", "", "contains", "",
                                        metadata_enabled=True, title_enabled=False)[0].books, (2, 3))
                self.assertEqual(search(field, values, titles, "empty", "", "exact", titles[1],
                                        metadata_enabled=True, title_enabled=True), ())
        # Is empty has no effect when the metadata filter is disabled.
        self.assertEqual(search("series", values, titles, "empty", "", "contains", "Gespenster Geschichte",
                                metadata_enabled=False, title_enabled=True)[0].books, (1, 2, 4))
        with self.assertRaises(ValueError):
            search("series", values, titles, "contains", "", "empty", "",
                   metadata_enabled=False, title_enabled=True)

    def test_book_rows_show_title_matches_once_with_current_context(self):
        groups = search("authors", self.values, self.titles, "contains", "Giesa",
                        "contains", "", metadata_enabled=True, title_enabled=False)
        tags = (Value(1, "Adventure", (1, 2)), Value(2, "SF", (2, 4)))
        rows = book_rows(groups, self.titles, self.values, tags, {1: 42, 2: 2.5, 3: 1})
        self.assertEqual([row.id for row in rows], [3, 1, 2])
        self.assertEqual(rows[1].authors, ("Giesa, Werner",))
        self.assertEqual(rows[2].authors, ("Giesa, Werner", "W. Giesa"))
        self.assertEqual(rows[2].series, ("Adventure", "SF"))
        self.assertEqual(rows[0].series, ())

    def test_title_only_list_contains_all_139_matches(self):
        titles = {i: f"Gespenster Geschichten {i:03d}" for i in range(1, 140)}
        groups = search("authors", (), titles, "contains", "", "contains", "Gespenster Geschichten",
                        metadata_enabled=False, title_enabled=True)
        rows = book_rows(groups, titles, (), (), {i: 1 for i in titles})
        self.assertEqual(len(rows), 139)
        self.assertEqual([row.id for row in rows], list(range(1, 140)))
        self.assertEqual(rows[0].authors, ())
        self.assertEqual(rows[0].series, ())

    def test_add_and_replace_skip_unchanged(self):
        add = plan_assignment({1, 2, 3}, self.books, "SF", "add", ["SF", "Adventure"])
        self.assertEqual(set(add["books"]), {"3"})
        self.assertEqual(add["books"]["3"]["old_names"], [])
        self.assertEqual(add["books"]["3"]["series_index"], 1.0)
        replace = plan_assignment({1, 2}, self.books, "SF", "replace", ["SF", "Adventure"])
        self.assertEqual(replace["books"]["1"]["new_names"], ["SF"])
        self.assertEqual(replace["books"]["1"]["series_index"], 42.0)
        with self.assertRaisesRegex(ValueError, "No existing books"):
            plan_assignment({2}, self.books, "SF", "add", ["SF"])

    def test_target_validation(self):
        for invalid in ("", " SF", "A\nB", "sf"):
            with self.assertRaises(ValueError):
                target_name(invalid, ["SF"])
        with self.assertRaises(ValueError):
            target_name("SF", ["SF", "sf"])
        self.assertEqual(target_name("A, B [2]", []), "A, B [2]")


class Cache:
    """Small contract double for the native series setter."""
    library_id = "library"

    def __init__(self):
        self.series = {1: ["Adventure"], 2: ["SF"], 3: []}
        self.ids = {1: "Adventure", 2: "SF"}
        self.fields = {"series": SimpleNamespace(writer=SimpleNamespace(adapter=lambda values: values))}
        self.indices = {1: 42.0, 2: 2.5, 3: 1.0}
        self.notes = set()
        self.writes = []

    def field_for(self, field, bid):
        return self.indices[bid] if field == "series_index" else (f"b{bid}" if bid in self.series else None)

    def field_ids_for(self, field, bid):
        return tuple(self.get_item_id(field, name) for name in self.series[bid])

    def get_item_name(self, field, item):
        return self.ids[item]

    def get_id_map(self, field):
        return dict(self.ids)

    def get_item_id(self, field, name):
        return next((i for i, n in self.ids.items() if n.casefold() == name.casefold()), None)

    def get_item_ids(self, field, names):
        return {name: self.get_item_id(field, name) for name in names}

    def books_for_field(self, field, item):
        return {i for i, tags in self.series.items() if self.ids[item] in tags}

    def notes_for(self, field, item):
        return item in self.notes

    def link_for(self, field, item):
        return ""

    def reload_from_db(self):
        pass

    def set_field(self, field, values, allow_case_change=True):
        if field == "series_index":
            self.indices.update(values)
            return set(values)
        assert field == "series" and not allow_case_change
        self.writes.append(copy.deepcopy(values))
        for bid, name in values.items():
            # Simulate the series setter parsing a trailing number.
            match = re.fullmatch(r"(.*)\s+\[([.0-9]+)\]", name or "")
            if match:
                name, index = match.groups()
                self.indices[bid] = float(index)
            if name and self.get_item_id(field, name) is None:
                self.ids[max(self.ids) + 1] = name
            self.series[bid] = [name] if name else []
        return set(values)


class AssignmentNativeTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.journal = AssignmentJournal(Path(temp.name))
        self.cache = Cache()

    def propose(self, mode="replace", target="New"):
        books = {bid: {"uuid": f"b{bid}", "series": tags, "series_index": self.cache.indices[bid]} for bid, tags in self.cache.series.items()}
        plan = plan_assignment(set(books), books, target, mode, self.cache.ids.values())
        return self.journal.propose(dict(plan, library="library"), "admin")

    def test_add_undo_skips_books_with_series(self):
        record = self.propose("add")
        self.assertEqual(execute(self.cache, self.journal, record, "apply"), {3})
        self.assertEqual(self.cache.series, {1: ["Adventure"], 2: ["SF"], 3: ["New"]})
        self.assertEqual(self.journal.read(record["id"])["state"], "applied")
        execute(self.cache, self.journal, record, "undo")
        self.assertEqual(self.cache.series, {1: ["Adventure"], 2: ["SF"], 3: []})

    def test_replace_excludes_book_and_keeps_indices(self):
        record = self.propose()
        execute(self.cache, self.journal, record, "apply", ["2"])
        self.assertEqual(self.cache.series, {1: ["New"], 2: ["SF"], 3: ["New"]})
        self.assertEqual(self.cache.indices, {1: 42, 2: 2.5, 3: 1})
        execute(self.cache, self.journal, record, "undo")
        self.assertEqual(self.cache.series, {1: ["Adventure"], 2: ["SF"], 3: []})
        self.assertEqual(self.cache.indices, {1: 42, 2: 2.5, 3: 1})

    def test_replace_and_restore(self):
        record = self.propose("replace", "SF")
        execute(self.cache, self.journal, record, "apply")
        self.assertEqual(self.cache.series, {1: ["SF"], 2: ["SF"], 3: ["SF"]})
        self.assertEqual(self.cache.indices, {1: 42, 2: 2.5, 3: 1})
        execute(self.cache, self.journal, record, "undo")
        self.assertEqual(self.cache.series, {1: ["Adventure"], 2: ["SF"], 3: []})

    def test_literal_series_name_and_negative_index(self):
        self.cache.indices[1] = -2.5
        record = self.propose("replace", "New [7]")
        execute(self.cache, self.journal, record, "apply")
        self.assertEqual(self.cache.series[1], ["New [7]"])
        self.assertEqual(self.cache.indices[1], -2.5)
        execute(self.cache, self.journal, record, "undo")
        self.assertEqual(self.cache.series[1], ["Adventure"])
        self.assertEqual(self.cache.indices[1], -2.5)

    def test_preflight_rejects_stale_books_indices_and_notes(self):
        record = self.propose()
        self.cache.series[1] = ["SF"]
        with self.assertRaisesRegex(ValueError, "changed"):
            execute(self.cache, self.journal, record, "apply")
        self.cache.series[1] = ["Adventure"]
        self.cache.indices[1] = 43
        with self.assertRaisesRegex(ValueError, "changed"):
            execute(self.cache, self.journal, record, "apply")
        self.cache.indices[1] = 42
        self.cache.notes.add(1)
        with self.assertRaisesRegex(ValueError, "note"):
            execute(self.cache, self.journal, record, "apply")
        self.assertFalse(self.cache.writes)

    def test_conflict_after_apply_blocks_undo(self):
        record = self.propose()
        execute(self.cache, self.journal, record, "apply")
        self.cache.indices[1] = 43
        with self.assertRaisesRegex(ValueError, "changed"):
            execute(self.cache, self.journal, record, "undo")
        self.assertEqual(len(self.cache.writes), 1)

    def test_reject_case_collisions_and_normalization(self):
        record = self.propose()
        self.cache.ids[3] = "new"
        with self.assertRaises(ValueError):
            execute(self.cache, self.journal, record, "apply")
        del self.cache.ids[3]
        self.cache.fields["series"].writer.adapter = lambda values: ("different",)
        with self.assertRaisesRegex(ValueError, "preserve"):
            execute(self.cache, self.journal, record, "apply")
        self.assertFalse(self.cache.writes)

    def test_partial_failure_records_reloaded_series(self):
        record = self.propose()
        def fail(*args, **kwargs):
            self.cache.ids[3] = "New"
            # The cache says both books changed, but only one database write
            # was committed before Calibre failed.
            self.cache.series[1] = self.cache.series[2] = ["New"]
            raise OSError("simulated failure")

        def reload():
            self.cache.series[2] = ["SF"]

        with patch.object(self.cache, "set_field", side_effect=fail), \
                patch.object(self.cache, "reload_from_db", side_effect=reload) as reload_cache, \
                patch("metadata_tools.mass_assign_series.native.queue_metadata") as queue:
            with self.assertRaises(OSError):
                execute(self.cache, self.journal, record, "apply")
            reload_cache.assert_called_once_with()
            queue.assert_called_once_with(self.cache, {1})
        saved = self.journal.read(record["id"])
        self.assertEqual(saved["state"], "partial")
        self.assertEqual(saved["failure"], "simulated failure")
        self.assertEqual(saved["results"]["1"]["actual"], ["New"])
        self.assertEqual(saved["results"]["1"]["actual_index"], 42)
        self.assertEqual(saved["results"]["2"]["actual"], ["SF"])

    def test_failed_reload_does_not_report_unverified_series(self):
        record = self.propose()
        with patch.object(self.cache, "set_field", side_effect=OSError("write failed")), \
                patch.object(self.cache, "reload_from_db", side_effect=OSError("reload failed")), \
                patch("metadata_tools.mass_assign_series.native.queue_metadata") as queue:
            with self.assertRaisesRegex(OSError, "write failed"):
                execute(self.cache, self.journal, record, "apply", ["2"])
            queue.assert_not_called()
        saved = self.journal.read(record["id"])
        self.assertEqual(saved["state"], "partial")
        self.assertEqual(saved["failure"], "write failed")
        self.assertEqual(saved["results"]["2"]["reason"], "Excluded by administrator")
        for key in ("1", "3"):
            self.assertNotIn("actual", saved["results"][key])
            self.assertIn("verify", saved["results"][key]["reason"])

    def test_failed_undo_reloads_and_reports_verified_changes(self):
        record = self.propose("replace")
        execute(self.cache, self.journal, record, "apply")
        def fail(*args, **kwargs):
            self.cache.series[1] = ["Adventure"]
            raise OSError("undo failed")

        with patch.object(self.cache, "set_field", side_effect=fail), \
                patch.object(self.cache, "reload_from_db", wraps=self.cache.reload_from_db) as reload_cache, \
                patch("metadata_tools.mass_assign_series.native.queue_metadata") as queue:
            with self.assertRaisesRegex(OSError, "undo failed"):
                execute(self.cache, self.journal, record, "undo")
            reload_cache.assert_called_once_with()
            queue.assert_called_once_with(self.cache, {1})
        saved = self.journal.read(record["id"])
        self.assertEqual(saved["state"], "partial")
        self.assertEqual(saved["results"]["1"]["actual"], ["Adventure"])
        self.assertEqual(saved["results"]["2"]["actual"], ["New"])

    def test_separate_journal_and_shared_lock(self):
        record = self.propose()
        self.assertFalse((self.journal.shared.directory / (record["id"] + ".json")).exists())
        self.assertTrue((self.journal.shared.directory / ".lock").exists())
