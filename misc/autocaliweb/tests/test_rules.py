"""Approved value mappings and the ACW metadata change-log contract.

What: Checks the saved mapping rules of Metadata Cleanup: how batch
      selections become change plans, how new and existing targets and
      collisions are validated, how rules are matched and merged, and
      how the native ingest and metadata queue talk to Calibre.
When: Runs with the local regression suite, after every change to the
      rules module, the native module or this suite.
How:  Each test builds values, rules or a mocked Calibre cache, runs
      the function under test, and compares the plan, the mapping
      result or the recorded cache calls.
Where: Part of the metadata tools test suite in misc/autocaliweb/tests;
       runs without a live Calibre installation.
"""
import json
import os
from pathlib import Path
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from metadata_tools.metadata_cleanup.journal import Journal
from metadata_tools.metadata_cleanup.native import apply_ingest, queue_metadata
from metadata_tools.metadata_cleanup.rules import clean_rules, map_values, merge_rules, plan_selected_changes
from metadata_tools.shared.values import Value


class RulesTest(unittest.TestCase):
    # What: Suite for the mapping rules and the batch planning of the
    #      cleanup workflow.

    def test_selected_batch_uses_exact_ids(self):
        # What: A batch selection merges exactly the selected groups
        #      and values; a value selected twice is fine, a book in
        #      two different groups is rejected.
        values = [Value(1, "Sci Fi", (1,)), Value(2, "Sci-Fi", (2,)),
                  Value(3, "Crime Fiction", (1,)), Value(4, "Crime-Fiction", (4,)),
                  Value(5, "Sci  Fi", (5,))]
        plan = plan_selected_changes("tags", values, [(2, [1]), (4, [3])])
        self.assertEqual(plan["groups"], {"Sci-Fi": [1, 2], "Crime-Fiction": [3, 4]})
        self.assertEqual(plan["books"]["1"]["new_names"], ["Crime-Fiction", "Sci-Fi"])
        self.assertEqual(set(plan["books"]), {"1"})
        self.assertNotIn("5", plan["entities"])
        self.assertEqual(plan_selected_changes("tags", values, [(2, [1]), (2, [5])])
                         ["groups"], {"Sci-Fi": [1, 2, 5]})
        for selections in [[(2, [1]), (4, [1])], [(2, [1]), (4, [2])]]:
            with self.subTest(selections=selections), self.assertRaises(ValueError):
                plan_selected_changes("tags", values, selections)

    def test_custom_keep_new_existing_and_collision(self):
        # What: A custom keep name may be new or an existing value,
        #      but never a case variant of an existing one, empty or
        #      dirty; two groups may not claim the same book or the
        #      same target name.
        for field in ("tags", "authors", "series", "publishers"):
            values = [Value(1, "Old", (1,)), Value(2, "Older", (2,)), Value(3, "Canonical", (3,))]
            with self.subTest(field=field):
                plan = plan_selected_changes(field, values, [(1, [2], "New")])
                self.assertEqual(plan["groups"], {"New": [1, 2]})
                self.assertEqual(plan["books"]["1"]["new_names"], ["New"])
                plan = plan_selected_changes(field, values, [(1, [], "Canonical")])
                self.assertEqual(plan["groups"], {"Canonical": [1, 3]})
                self.assertEqual(set(plan["books"]), {"1"})
                for selection in [(1, [], "CANONICAL"), (1, [], ""), (1, [], "New ")]:
                    with self.assertRaises(ValueError):
                        plan_selected_changes(field, values, [selection])
                with self.assertRaises(ValueError):
                    plan_selected_changes(field, values, [(1, [], "Canonical"), (3, [], "New")])
        # Field-specific separators are rejected in keep names.
        for field, value in (("authors", "One & Two"), ("tags", "One, Two")):
            with self.assertRaises(ValueError):
                plan_selected_changes(field, values, [(1, [], value)])

    def test_nextgen_matching_and_unrelated_values(self):
        # What: map_values applies saved rules to case, accent and
        #      whitespace variants, and leaves unrelated values alone;
        #      protected values (third argument) are never rewritten.
        rules = [["Sci Fi", "Science Fiction"], ["Sci-Fi", "Science Fiction"]]
        self.assertEqual(map_values([" SCI  FI ", "sci-fi", "Montreal", "Montréal"], rules),
                         ["Science Fiction", "Montreal", "Montréal"])
        self.assertEqual(map_values(["SCIENCE FICTION", "Other"], rules, ["Science Fiction"]),
                         ["SCIENCE FICTION", "Other"])
        self.assertEqual(map_values(["élan", "ÉLAN"], [["élan", "Élan"]]), ["Élan"])

    def test_conflicts_and_replacement(self):
        # What: Rules that would chain, collide or contradict each
        #      other are rejected; saving a rule that replaces an old
        #      one rewrites or chains the existing entries cleanly.
        for rules in [
            [["A", "B"], ["a", "C"]],
            [["A", "B"], ["C", "b"]],
            [["A", "B"], ["B", "C"]],
            [["A", "B"], ["B", "A"]],
        ]:
            with self.subTest(rules=rules), self.assertRaises(ValueError):
                clean_rules("tags", rules)
        first = [["A. Writer", "A Writer"]]
        changed = merge_rules("authors", first, ["A. Writer"], "Alice Writer")
        self.assertEqual(map_values(["A. Writer"], changed), ["Alice Writer"])
        chained = merge_rules("authors", first, ["A Writer"], "Alice Writer")
        self.assertEqual(map_values(["A. Writer", "A Writer"], chained), ["Alice Writer"])
        self.assertEqual(map_values(["Alice Writer"], chained), ["Alice Writer"])
        recased = merge_rules("tags", [["A", "Book"]], ["B", "b"], "BOOK")
        self.assertEqual(map_values(["A", "b", "book"], recased), ["BOOK"])

    def test_independent_rules_only_for_current_library(self):
        # What: Saved mappings are stored per library and per field,
        #      writing one field replaces only that field, and history
        #      records are not touched by rule changes.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(tmp)
            record = journal.propose({"library": "lib"}, "admin")
            record["state"] = "applied"
            journal.write(record)
            self.assertEqual(journal.read_rules("lib"), {})
            with journal.locked():
                journal.write_rules("lib", "tags", [["A", "B"]])
                journal.write_rules("other", "tags", [["C", "D"]])
                journal.write_rules("lib", "authors", [["X", "Y"]])
                journal.write_rules("lib", "tags", [])
            self.assertEqual(journal.read_rules("lib"), {"tags": [], "authors": [["X", "Y"]]})
            self.assertEqual(journal.read_rules("other"), {"tags": [["C", "D"]]})
            self.assertEqual(journal.read(record["id"])["state"], "applied")

    def test_delete_history_keeps_other_records_and_mappings(self):
        # What: Deleting one history record requires the right
        #      library, actor and visibility, only deletable states,
        #      and never touches other records or the saved mappings.
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(tmp)
            plan = {"library": "lib", "books": {"1": {}}, "target_books": [2]}
            record = journal.propose(plan, "admin")
            record["state"] = "applied"
            journal.write(record)
            other = journal.propose(plan, "admin")
            other["state"] = "undone"
            journal.write(other)
            journal.write_rules("lib", "tags", [["A", "B"]])
            with journal.locked():
                for library, actor, visible in (("other", "admin", {1, 2}), ("lib", "other", {1, 2}),
                                                ("lib", "admin", {1})):
                    with self.assertRaises(ValueError):
                        journal.delete(record["id"], library, actor, {1, 2}, visible)
                for state in ("proposed", "incomplete"):
                    record["state"] = state
                    journal.write(record)
                    with self.assertRaises(ValueError):
                        journal.delete(record["id"], "lib", "admin", {1, 2}, {1, 2})
                record["state"] = "applied"
                journal.write(record)
                with self.assertRaises(ValueError):
                    journal.delete("value-map", "lib", "admin", {1, 2}, {1, 2})
                journal.delete(record["id"], "lib", "admin", {1, 2}, {1, 2})
            with self.assertRaises(FileNotFoundError):
                journal.read(record["id"])
            self.assertEqual(journal.read(other["id"]), other)
            self.assertEqual(journal.read_rules("lib"), {"tags": [["A", "B"]]})

    def test_native_ingest_only_updates_imported_book(self):
        # What: The native ingest applies the saved mapping only to
        #      the imported book, keeps its other values, and skips
        #      when the book already matches the target spelling.
        cache = Mock(library_id="lib")
        cache.fields = {field: Mock(writer=Mock(adapter=lambda value: value)) for field in ("tags", "authors", "series", "publisher")}
        cache.field_ids_for.return_value = (1, 2)
        cache.get_item_name.side_effect = lambda field, i: {1: "Sci Fi", 2: "Other", 3: "Science Fiction"}[i]
        cache.get_id_map.return_value = {1: "Sci Fi", 2: "Other", 3: "Science Fiction"}
        cache.get_item_id.side_effect = lambda field, name: {"Sci Fi": 1, "Other": 2, "Science Fiction": 3}[name]
        cache.get_item_ids.side_effect = lambda field, names: {name: cache.get_item_id(field, name) for name in names}
        cache.books_for_field.return_value = {1, 42}
        cache.set_field.return_value = {42}
        journal = Mock()
        journal.read_rules.return_value = {"tags": [["Sci Fi", "Science Fiction"]]}
        self.assertEqual(apply_ingest(cache, journal, 42, []), {42})
        cache.set_field.assert_called_once_with("tags", {42: ["Science Fiction", "Other"]}, allow_case_change=True)
        cache.set_field.reset_mock()
        self.assertEqual(apply_ingest(cache, journal, 42, ["SCI FI"]), set())
        cache.set_field.assert_not_called()

    def test_ingest_preserves_unrelated_legacy_whitespace(self):
        # What: Whitespace variants of an unrelated value are left
        #      exactly as they are; only mapped values are rewritten.
        cache = Mock(library_id="lib")
        cache.fields = {"tags": Mock(writer=Mock(adapter=lambda values: tuple(" ".join(v.split()) for v in values)))}
        names = {1: "Sci Fi", 2: "Other  Value", 3: "Science Fiction"}
        cache.field_ids_for.return_value = (1, 2)
        cache.get_item_name.side_effect = lambda field, i: names[i]
        cache.get_id_map.return_value = names
        cache.get_item_id.side_effect = lambda field, name: next((i for i, v in names.items() if v == name), None)
        cache.get_item_ids.side_effect = lambda field, values: {name: cache.get_item_id(field, name) for name in values}
        cache.books_for_field.return_value = {1, 42}
        journal = Mock()
        journal.read_rules.return_value = {"tags": [["Sci Fi", "Science Fiction"]]}
        self.assertEqual(apply_ingest(cache, journal, 42, []), set())
        cache.set_field.assert_not_called()

    def test_ingest_preserves_literal_series_name_and_index(self):
        # What: A mapped series name keeps the book's series index:
        #      positive indices move into the name suffix, other
        #      indices are written to a separate series_index change.
        cache = Mock(library_id="lib")
        cache.fields = {field: Mock(writer=Mock(adapter=lambda value: value)) for field in ("tags", "authors", "series", "publisher")}
        cache.field_ids_for.return_value = (1,)
        cache.get_item_name.return_value = "Cycle Two"
        cache.get_id_map.return_value = {1: "Cycle Two"}
        cache.get_item_id.side_effect = lambda field, name: 1 if name == "Cycle Two" else None
        cache.get_item_ids.return_value = {"Cycle Two": 1}
        cache.field_for.return_value = 7.25
        cache.set_field.return_value = {42}
        journal = Mock()
        journal.read_rules.return_value = {"series": [["Cycle Two", "Cycle [2]"]]}
        self.assertEqual(apply_ingest(cache, journal, 42, []), {42})
        cache.set_field.assert_called_once_with("series", {42: "Cycle [2] [7.25]"}, allow_case_change=True)
        cache.get_item_ids.assert_called_once()
        cache.set_field.reset_mock()
        cache.field_for.return_value = -2.0
        self.assertEqual(apply_ingest(cache, journal, 42, []), {42})
        from unittest.mock import call
        self.assertEqual(cache.set_field.call_args_list, [
            call("series", {42: "Cycle [2] [0]"}, allow_case_change=True),
            call("series_index", {42: -2.0}),
        ])

    def test_enforcer_event_format_and_supported_formats(self):
        # What: The metadata queue writes one change-log JSON per
        #      book, only for books with enforceable formats (EPUB
        #      or AZW3), in the exact layout ACW's enforcer expects.
        cache = Mock()
        cache.formats.side_effect = lambda bid: {42: ("EPUB", "PDF"), 43: ("PDF",), 44: ("AZW3",), 45: ()}[bid]
        cache.field_for.side_effect = lambda field, bid: "Book" if field == "title" else ("A Writer", "B Writer")
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"ACW_INSTALL_DIR": tmp}):
            directory = Path(tmp) / "metadata_change_logs"
            directory.mkdir()
            queue_metadata(cache, {42, 43, 44, 45})
            paths = list(directory.iterdir())
            self.assertEqual(len(paths), 2)
            self.assertEqual({name.name.split("-")[-1] for name in paths}, {"42.json", "44.json"})
            for path in paths:
                self.assertRegex(path.name, r"^\d{14}-\d+\.json$")
                self.assertEqual(json.loads(path.read_text()), {"title": "Book", "authors": "A Writer & B Writer"})

    def test_calibre_debug_exec_context(self):
        # What: The native script runs under calibre-debug with
        #      Calibre's own import context (__package__ and module
        #      globals), and still opens and closes the cache.
        # Calibre's run_script() retains __package__='calibre' when
        # executing the script as __main__, unlike ordinary module imports.
        script = Path(__file__).resolve().parents[1] / "metadata_tools/metadata_cleanup/native.py"
        cache = Mock(library_id="lib")
        cache.fields = {field: Mock(writer=Mock(adapter=lambda value: value)) for field in ("tags", "authors", "series", "publisher")}
        modules = {"calibre": ModuleType("calibre"),
                   "calibre.constants": SimpleNamespace(numeric_version=(9, 21, 0)),
                   "calibre.db.backend": SimpleNamespace(DB=Mock()),
                   "calibre.db.cache": SimpleNamespace(Cache=Mock(return_value=cache))}
        modules["calibre"].__path__ = []
        with tempfile.TemporaryDirectory() as tmp, patch.dict(sys.modules, modules), \
                patch.object(sys, "path", [str(script.parent), *sys.path]), \
                patch.object(sys, "argv", [str(script), "ingest", tmp, tmp, "42", "9.21.0", "[]"]):
            exec(compile(script.read_bytes(), str(script), "exec"),
                 {"__name__": "__main__", "__package__": "calibre", "__file__": str(script)})
        cache.init.assert_called_once()
        cache.close.assert_called_once()
