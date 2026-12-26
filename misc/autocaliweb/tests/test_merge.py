"""Contract tests for the Calibre API adapter (no database writes by addon).

What: Checks the native merge engine of Metadata Cleanup: single and
      batch merges, exclusions, remember, undo and every failure mode,
      all against a simulated Calibre cache.
When: Runs with the local regression suite, after every change to the
      cleanup native module or to this suite.
How:  A mocked cache imitates the Calibre rename and setter API and
      records every write; each test proposes a record, runs execute,
      and checks values, record states and results.
Where: Part of the metadata tools test suite in misc/autocaliweb/tests;
       runs without a live Calibre installation.
"""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from metadata_tools.metadata_cleanup.journal import Journal
from metadata_tools.metadata_cleanup.native import execute, FIELDS


class NativeTest(unittest.TestCase):
    # What: Suite for execute(), the native merge engine used by the
    #      cleanup routes.

    def setUp(self):
        # How: A journal plus a mocked Calibre cache with two values
    #      ("Sci-Fi" and "Sci Fi") and two books; the side effects
    #      below imitate the real rename and setter behavior and
    #      keep a live view of names and memberships.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.journal = Journal(Path(tmp.name) / "history")
        self.before = {"1": [2], "2": [1]}
        self.members = deepcopy(self.before)
        self.names = {1: "Sci-Fi", 2: "Sci Fi"}
        self.cache = Mock()
        self.cache.fields = {field: Mock(writer=Mock(adapter=lambda value: value)) for field in FIELDS.values()}
        self.cache.library_id = "library"
        self.cache.field_ids_for.side_effect = lambda field, book: tuple(self.members[str(book)])
        self.cache.field_for.side_effect = lambda field, book: (
            f"uuid-{book}" if field == "uuid" else "Custom sort" if field == "author_sort" else 4.0)
        self.cache.get_item_name.side_effect = lambda field, i: self.names[i]
        self.cache.get_id_map.side_effect = lambda field: self.names.copy()
        self.cache.get_item_id.side_effect = lambda field, name: next(
            (i for i, n in self.names.items() if n == name), None)
        self.cache.get_item_ids.side_effect = lambda field, names: {name: self.cache.get_item_id(field, name) for name in names}
        self.cache.books_for_field.side_effect = lambda field, i: {
            int(k) for k, ids in self.members.items() if i in ids}
        self.cache.notes_for.return_value = ""
        self.cache.link_for.return_value = ""
        self.cache.author_data.return_value = {2: {"sort": "Custom sort"}}
        self.cache.rename_items.side_effect = self.rename
        self.cache.set_field.side_effect = self.restore

    def rename(self, field, mapping, change_index):
    # What: Simulated Calibre rename: the source value disappears,
    #      its books move to the target.
        self.assertEqual(mapping, {2: "Sci-Fi"})
        self.assertFalse(change_index)
        self.members["1"] = [1]
        del self.names[2]

    def restore(self, field, values, allow_case_change=True):
    # What: Simulated Calibre setter used by undo: re-creates the
    #      removed value under a new id and relinks the book.
        if field in FIELDS.values():
            self.assertFalse(allow_case_change)
            self.names[3] = "Sci Fi"
            self.members["1"] = [3]

    def propose(self, field="tags"):
    # What: Helper that proposes the standard single merge record
    #      (target "Sci-Fi", source "Sci Fi", book 1).
        return self.journal.propose(
            {"field": field, "library": "library", "target": 1, "sources": [2],
             "entities": {"1": {"name": "Sci-Fi"}, "2": {"name": "Sci Fi"}},
             "books": {"1": {"uuid": "uuid-1", "before": [2], "after": [1]}},
             "target_books": [2]}, "admin")

    # What: A new preview replaces the old, unconfirmed one; the old
    #      record is removed instead of stacking up.
    def test_new_preview_replaces_old_unconfirmed_preview(self):
        old = self.propose()
        new = self.propose()
        with self.assertRaises(FileNotFoundError):
            self.journal.read(old["id"])
        self.assertEqual(self.journal.read(new["id"])["state"], "proposed")

    # What: While a native operation holds the journal lock, a new
    #      preview waits and is saved only after the worker finished.
    def test_preview_waits_for_inflight_native_operation(self):
        from concurrent.futures import ThreadPoolExecutor, TimeoutError
        from threading import Event
        old = self.propose()
        started = Event()
        def propose():
            started.set()
            return self.propose()
        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.journal.locked():
                future = pool.submit(propose)
                self.assertTrue(started.wait(2))
                with self.assertRaises(TimeoutError):
                    future.result(timeout=0.1)
                # The native worker completes before a new preview is saved.
                old["state"] = "applied"
                self.journal.write(old)
            new = future.result(timeout=2)
        self.assertEqual(self.journal.read(old["id"])["state"], "applied")
        self.assertEqual(self.journal.read(new["id"])["state"], "proposed")

    # What: Merge and undo work for every supported field through
    #      the Calibre rename API; the record moves applied and
    #      undone, and no rules are saved implicitly.
    def test_native_merge_and_undo_all_fields(self):
        for field in FIELDS:
            with self.subTest(field=field):
                self.members = deepcopy(self.before)
                self.names = {1: "Sci-Fi", 2: "Sci Fi"}
                record = self.propose(field)
                execute(self.cache, self.journal, record, "apply", [9, 0, 0])
                self.cache.rename_items.assert_called_with(FIELDS[field], {2: "Sci-Fi"}, change_index=False)
                self.assertEqual(self.journal.read(record["id"])["state"], "applied")
                self.assertEqual(self.journal.read_rules("library"), {})
                execute(self.cache, self.journal, record, "undo", [9, 0, 0])
                self.assertEqual(self.members["1"], [3])
                self.assertEqual(self.journal.read(record["id"])["state"], "undone")

    # What: Only the explicit remember flag saves rules, and the
    #      undo leaves the saved rules in place.
    def test_remember_is_explicit_and_independent_of_undo(self):
        record = self.propose()
        execute(self.cache, self.journal, record, "apply", [9, 0, 0], remember=True)
        self.assertEqual(self.journal.read_rules("library"), {"tags": [["Sci Fi", "Sci-Fi"]]})
        execute(self.cache, self.journal, record, "undo", [9, 0, 0])
        self.assertEqual(self.journal.read_rules("library"), {"tags": [["Sci Fi", "Sci-Fi"]]})

    # What: Merging case-only duplicates keeps the selected
    #      spelling and is marked not undoable; the undo refuses
    #      and writes nothing.
    def test_case_only_merge_preserves_selected_spelling_without_undo(self):
        record = self.propose()
        record["plan"]["undoable"] = False
        record["plan"]["entities"] = {"1": {"name": "Ärger"}, "2": {"name": "ärger"}}
        self.names = {2: "ärger", 1: "Ärger"}
        self.cache.get_item_id.side_effect = lambda field, name: next(
            (i for i, n in self.names.items() if n.lower() == name.lower()), None)
        def rename(field, mapping, change_index):
            for i, name in mapping.items():
                winner = self.cache.get_item_id(field, name)
                if winner == i:
                    self.names[i] = name
                else:
                    for key, ids in self.members.items():
                        self.members[key] = sorted({winner if j == i else j for j in ids})
                    del self.names[i]
        self.cache.rename_items.side_effect = rename
        execute(self.cache, self.journal, record, "apply", [9, 0, 0])
        self.assertEqual(self.names, {2: "Ärger"})
        self.assertEqual(self.members, {"1": [2], "2": [2]})
        with self.assertRaisesRegex(ValueError, "not undoable"):
            execute(self.cache, self.journal, record, "undo", [9, 0, 0])
        self.cache.set_field.assert_not_called()

    # What: A stale preview (changed associations) or a value
    #      carrying a link or note is rejected before any write.
    def test_reject_stale_preview_and_notes(self):
        record = self.propose()
        self.members["2"] = [2]
        with self.assertRaisesRegex(ValueError, "Target associations"):
            execute(self.cache, self.journal, record, "apply", [9, 0, 0])
        self.members = deepcopy(self.before)
        self.cache.notes_for.return_value = "note"
        with self.assertRaisesRegex(ValueError, "link or note"):
            execute(self.cache, self.journal, record, "apply", [9, 0, 0])
        self.cache.rename_items.assert_not_called()

    # What: If the before state cannot be saved to the journal,
    #      nothing is written at all.
    def test_no_write_without_saved_before_state(self):
        record = self.propose()
        with patch.object(self.journal, "write", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                execute(self.cache, self.journal, record, "apply", [9, 0, 0])
        self.cache.rename_items.assert_not_called()

    # What: The undo validates the metadata, not the Calibre
    #      version: changed metadata refuses the undo, a newer
    #      version alone does not.
    def test_undo_checks_metadata_not_version(self):
        record = self.propose()
        execute(self.cache, self.journal, record, "apply", [9, 0, 0])
        self.members["1"] = []
        with self.assertRaisesRegex(ValueError, "metadata changed"):
            execute(self.cache, self.journal, record, "undo", [9, 1, 0])
        self.cache.set_field.assert_not_called()
        self.members["1"] = [1]
        execute(self.cache, self.journal, record, "undo", [9, 1, 0])
        self.assertEqual(self.journal.read(record["id"])["state"], "undone")

    # What: A batch over saved rules: preview, apply, undo. A rule
    #      set changed between preview and apply refuses the
    #      apply; the undo restores every original value and
    #      keeps the rules.
    def test_batch_saved_rules_preview_apply_undo(self):
        from metadata_tools.shared.values import Value
        from metadata_tools.metadata_cleanup.rules import plan_changes

        self.names = {1: "Science Fiction", 2: "Sci-Fi", 3: "Thrillers",
                      4: "Thriller Fiction", 5: "Unrelated"}
        self.members = {"1": [2, 4, 5], "2": [1], "3": [3, 4]}
        original_names = {k: sorted(self.names[i] for i in ids) for k, ids in self.members.items()}
        rules = [["Sci-Fi", "Science Fiction"], ["Thrillers", "Thriller"],
                 ["Thriller Fiction", "Thriller"]]
        self.journal.write_rules("library", "tags", rules)

        def rename(field, mapping, change_index):
            self.assertFalse(change_index)
            for i, name in mapping.items():
                target = self.cache.get_item_id(field, name)
                if target is None or target == i:
                    self.names[i] = name
                else:
                    for key, ids in self.members.items():
                        self.members[key] = sorted({target if j == i else j for j in ids})
                    del self.names[i]

        def restore(field, values, allow_case_change=True):
            self.assertFalse(allow_case_change)
            for book, names in values.items():
                ids = []
                for name in names:
                    i = self.cache.get_item_id(field, name)
                    if i is None:
                        i = max(self.names) + 1
                        self.names[i] = name
                    ids.append(i)
                self.members[str(book)] = ids
            used = {i for ids in self.members.values() for i in ids}
            self.names = {i: name for i, name in self.names.items() if i in used}

        self.cache.rename_items.side_effect = rename
        self.cache.set_field.side_effect = restore
        values = [Value(i, name, tuple(self.cache.books_for_field("tags", i)))
                  for i, name in self.names.items()]
        plan = plan_changes("tags", values, rules)
        self.assertEqual(len(plan["groups"]), 2)
        self.assertEqual(plan["books"]["1"]["new_names"], ["Science Fiction", "Thriller", "Unrelated"])
        self.assertEqual(plan["books"]["3"]["new_names"], ["Thriller"])
        for key, book in plan["books"].items():
            book["uuid"] = f"uuid-{key}"
        record = self.journal.propose(dict(plan, library="library", field="tags", rules=rules), "admin")
        self.journal.write_rules("library", "tags", rules[:-1])
        with self.assertRaisesRegex(ValueError, "preview again"):
            execute(self.cache, self.journal, record, "apply", [9, 0, 0])
        self.cache.rename_items.assert_not_called()
        self.journal.write_rules("library", "tags", rules)
        self.assertEqual(execute(self.cache, self.journal, record, "apply", [9, 0, 0]), {1, 3})
        self.assertEqual(sorted(self.names[i] for i in self.members["1"]),
                         ["Science Fiction", "Thriller", "Unrelated"])
        self.assertEqual(execute(self.cache, self.journal, record, "undo", [9, 0, 0]), {1, 3})
        self.assertEqual({k: sorted(self.names[i] for i in ids) for k, ids in self.members.items()}, original_names)
        self.assertEqual(self.journal.read_rules("library")["tags"], rules)
        self.assertEqual(self.journal.read(record["id"])["state"], "undone")

    def batch_fixture(self, names, members, rules, field="tags"):
    # What: Helper that builds a batch record from names, book
    #      memberships and rules, with simulated Calibre rename
    #      and restore behavior (including restriction to
    #      selected books and case-insensitive lookups).
        from metadata_tools.shared.values import Value
        from metadata_tools.metadata_cleanup.rules import plan_changes
        self.names = dict(names)
        self.members = deepcopy(members)
        self.cache.get_item_id.side_effect = lambda field, name: next(
            (i for i, n in self.names.items() if n.casefold() == name.casefold()), None)
        def rename(field, mapping, change_index, restrict_to_book_ids=None):
            for i, name in mapping.items():
                target = self.cache.get_item_id(field, name)
                owners = self.cache.books_for_field(field, i)
                selected = owners if restrict_to_book_ids is None else owners & restrict_to_book_ids
                if target == i or (target is None and selected == owners):
                    self.names[i] = name
                    continue
                if target is None:
                    target = max(self.names) + 1
                    self.names[target] = name
                for book in selected:
                    self.members[str(book)] = sorted({target if j == i else j for j in self.members[str(book)]})
                if owners == selected:
                    del self.names[i]
        def restore(field, values, allow_case_change=True):
            if field not in FIELDS.values():
                return
            for book, names in values.items():
                ids = []
                for name in names if isinstance(names, list) else [names]:
                    i = self.cache.get_item_id(field, name)
                    if i is None:
                        i = max(self.names) + 1
                        self.names[i] = name
                    ids.append(i)
                self.members[str(book)] = ids
            used = {i for ids in self.members.values() for i in ids}
            self.names = {i: n for i, n in self.names.items() if i in used}
        self.cache.rename_items.side_effect = rename
        self.cache.set_field.side_effect = restore
        self.journal.write_rules("library", field, rules)
        values = [Value(i, name, tuple(self.cache.books_for_field(field, i))) for i, name in self.names.items()]
        plan = plan_changes(field, values, rules)
        for key, book in plan["books"].items():
            book["uuid"] = f"uuid-{key}"
        return self.journal.propose(dict(plan, library="library", field=field, rules=rules), "admin")

    # What: A selected batch: excluded books are skipped and stay
    #      untouched, the undo restores the state, and no rules
    #      are saved.
    def test_selected_batch_apply_exclude_undo_without_mappings(self):
        from metadata_tools.shared.values import Value
        from metadata_tools.metadata_cleanup.rules import plan_selected_changes
        rules = [["Sci Fi", "Other"]]
        self.batch_fixture({1: "Sci Fi", 2: "Sci-Fi", 3: "Crime Fiction", 4: "Crime-Fiction"},
                           {"1": [1, 3], "2": [1], "3": [2], "4": [4]}, rules)
        values = [Value(i, name, tuple(self.cache.books_for_field("tags", i)))
                  for i, name in self.names.items()]
        plan = plan_selected_changes("tags", values, [(2, [1]), (4, [3])])
        for key, book in plan["books"].items():
            book["uuid"] = f"uuid-{key}"
        record = self.journal.propose(dict(plan, library="library", field="tags"), "admin")
        self.assertEqual(execute(self.cache, self.journal, record, "apply", [9, 0, 0], exclude=[2]), {1})
        self.assertEqual(sorted(self.names[i] for i in self.members["1"]), ["Crime-Fiction", "Sci-Fi"])
        self.assertEqual(self.names[self.members["2"][0]], "Sci Fi")
        self.assertEqual(record["results"]["2"]["state"], "skipped")
        self.assertEqual(execute(self.cache, self.journal, record, "undo", [9, 1, 0]), {1})
        self.assertEqual(sorted(self.names[i] for i in self.members["1"]), ["Crime Fiction", "Sci Fi"])
        self.assertEqual(self.journal.read_rules("library")["tags"], rules)

    # What: A custom keep name (new or already existing) merges
    #      and undoes cleanly, with and without saving rules.
    def test_custom_keep_merge_and_undo(self):
        from metadata_tools.shared.values import Value
        from metadata_tools.metadata_cleanup.rules import plan_selected_changes
        for keep in ("New", "Canonical"):
            for remember in (False, True):
                with self.subTest(keep=keep, remember=remember):
                    self.batch_fixture({1: "Old", 2: "Older", 3: "Canonical"},
                                       {"1": [1], "2": [2], "3": [3]}, [])
                    values = [Value(i, name, tuple(self.cache.books_for_field("tags", i)))
                              for i, name in self.names.items()]
                    plan = plan_selected_changes("tags", values, [(1, [2], keep)])
                    for key, book in plan["books"].items():
                        book["uuid"] = f"uuid-{key}"
                    record = self.journal.propose(dict(plan, library="library", field="tags", single_merge=True), "admin")
                    self.assertEqual(execute(self.cache, self.journal, record, "apply", [9, 0, 0], remember=remember), {1, 2})
                    self.assertEqual([self.names[self.members[k][0]] for k in ("1", "2", "3")],
                                     [keep, keep, "Canonical"])
                    self.assertEqual(execute(self.cache, self.journal, record, "undo", [9, 0, 0]), {1, 2})
                    self.assertEqual([self.names[self.members[k][0]] for k in ("1", "2", "3")],
                                     ["Old", "Older", "Canonical"])
                    self.assertCountEqual(self.journal.read_rules("library")["tags"],
                                          [["Old", keep], ["Older", keep]] if remember else [])

    # What: A category that appeared after the preview blocks the
    #      apply; nothing is merged without a new review.
    def test_custom_keep_rechecks_collision_at_apply(self):
        from metadata_tools.shared.values import Value
        from metadata_tools.metadata_cleanup.rules import plan_selected_changes
        self.batch_fixture({1: "Old"}, {"1": [1]}, [])
        plan = plan_selected_changes("tags", [Value(1, "Old", (1,))], [(1, [], "New")])
        plan["books"]["1"]["uuid"] = "uuid-1"
        record = self.journal.propose(dict(plan, library="library", field="tags", single_merge=True), "admin")
        # A category created after preview must not be merged without review.
        self.names[2] = "New"
        self.members["2"] = [2]
        self.assertEqual(execute(self.cache, self.journal, record, "apply", [9, 0, 0]), set())
        self.cache.rename_items.assert_not_called()
        self.assertEqual(record["results"]["1"]["state"], "skipped")
        self.assertEqual(self.names, {1: "Old", 2: "New"})

    # What: A batch with an exclusion and a pure case rename is
    #      reversible; the excluded book keeps its value.
    def test_partial_batch_exclusion_and_reversible_recase(self):
        record = self.batch_fixture({1: "Sci-Fi", 2: "Science Fiction", 3: "thriller"},
                                    {"1": [1], "2": [1], "3": [2], "4": [3]},
                                    [["Sci-Fi", "Science Fiction"], ["thriller", "Thriller"]])
        self.assertTrue(record["plan"]["undoable"])
        self.assertEqual(execute(self.cache, self.journal, record, "apply", [9, 0, 0], exclude=[2]), {1, 4})
        self.assertEqual(record["results"]["2"]["state"], "skipped")
        self.assertEqual(self.names[self.members["2"][0]], "Sci-Fi")
        self.assertEqual(self.names[self.members["4"][0]], "Thriller")
        self.assertEqual(execute(self.cache, self.journal, record, "undo", [9, 1, 0]), {1, 4})
        self.assertEqual(self.names[self.members["1"][0]], "Sci-Fi")
        self.assertEqual(self.names[self.members["4"][0]], "thriller")

    # What: One failed group does not block the others: the
    #      failed group reports the error, the applied groups
    #      stay applied and undoable.
    def test_failed_group_does_not_block_independent_group(self):
        record = self.batch_fixture({1: "A", 2: "B", 3: "C"}, {"1": [1], "2": [2], "3": [3]},
                                    [["A", "A new"], ["B", "B new"], ["C", "C new"]])
        rename = self.cache.rename_items.side_effect
        def fail(field, mapping, change_index, **kwargs):
            if 2 in mapping:
                raise OSError("native write failed")
            rename(field, mapping, change_index, **kwargs)
        self.cache.rename_items.side_effect = fail
        self.assertEqual(execute(self.cache, self.journal, record, "apply", [9, 0, 0]), {1, 3})
        self.assertEqual(record["results"]["2"]["state"], "failed")
        self.assertIn("native write failed", record["results"]["2"]["reason"])
        self.assertEqual(record["results"]["1"]["state"], "applied")
        self.assertEqual(record["results"]["3"]["state"], "applied")
        self.assertEqual(self.names[self.members["3"][0]], "C new")
        self.assertEqual(execute(self.cache, self.journal, record, "undo", [9, 0, 0]), {1, 3})

    # What: A book shared unchanged between two groups does not
    #      let one group's failure block the other.
    def test_unchanged_shared_book_does_not_connect_independent_groups(self):
        record = self.batch_fixture({1: "A", 2: "A new", 3: "B", 4: "B new"},
                                    {"1": [1], "2": [3], "3": [2, 4]},
                                    [["A", "A new"], ["B", "B new"]])
        rename = self.cache.rename_items.side_effect
        def fail(field, mapping, change_index, **kwargs):
            if 1 in mapping:
                raise OSError("native write failed")
            rename(field, mapping, change_index, **kwargs)
        self.cache.rename_items.side_effect = fail
        self.assertEqual(execute(self.cache, self.journal, record, "apply", [9, 0, 0]), {2})
        self.assertEqual(record["results"]["1"]["state"], "failed")
        self.assertEqual(record["results"]["2"]["state"], "applied")
        self.assertEqual(self.members["3"], [2, 4])

    # What: A deleted book is skipped, the rest is applied, and
    #      the deleted book disappears from the visible history.
    def test_deleted_book_does_not_block_independent_group(self):
        record = self.batch_fixture({1: "A", 2: "B"}, {"1": [1], "2": [2]},
                                    [["A", "A new"], ["B", "B new"]])
        del self.members["1"]
        self.cache.field_for.side_effect = lambda field, book: (
            f"uuid-{book}" if str(book) in self.members else None)
        self.assertEqual(execute(self.cache, self.journal, record, "apply", [9, 0, 0]), {2})
        self.assertEqual(record["results"]["1"]["state"], "skipped")
        self.assertEqual(record["results"]["2"]["state"], "applied")
        self.assertEqual(len(self.journal.list("library", "admin", {2}, {2})), 1)
        self.assertEqual(self.journal.list("library", "admin", {1, 2}, {2}), [])

    # What: A failed native write reports the actual values of
    #      books that changed before the failure, and continues
    #      with the remaining groups.
    def test_partial_native_failure_reports_actual_and_continues(self):
        record = self.batch_fixture({1: "Old A", 2: "Old B", 3: "Independent"},
                                    {"1": [1], "2": [2], "3": [3]},
                                    [["Old A", "A new"], ["Old B", "A new"], ["Independent", "Z new"]])
        rename = self.cache.rename_items.side_effect
        def fail(field, mapping, change_index, **kwargs):
            if 2 in mapping:
                raise OSError("native write failed")
            rename(field, mapping, change_index, **kwargs)
        self.cache.rename_items.side_effect = fail
        self.assertEqual(execute(self.cache, self.journal, record, "apply", [9, 0, 0]), {1, 3})
        self.assertEqual(record["results"]["1"]["state"], "changed before failure")
        self.assertEqual(record["results"]["1"]["actual"], ["A new"])
        self.assertEqual(record["results"]["2"]["state"], "failed")
        self.assertEqual(record["results"]["3"]["state"], "applied")

    # What: A failed undo reports per book what was restored, what
    #      failed, and what was already undone.
    def test_partial_undo_failure_reports_actual_and_continues(self):
        record = self.batch_fixture({1: "Old A", 2: "Old B", 3: "Independent"},
                                    {"1": [1], "2": [2], "3": [3]},
                                    [["Old A", "A new"], ["Old B", "A new"], ["Independent", "Z new"]])
        self.assertEqual(execute(self.cache, self.journal, record, "apply", [9, 0, 0]), {1, 2, 3})
        restore = self.cache.set_field.side_effect
        def fail(field, values, **kwargs):
            if 1 in values and 2 in values:
                restore(field, {1: values[1]}, **kwargs)
                raise OSError("native undo failed")
            restore(field, values, **kwargs)
        self.cache.set_field.side_effect = fail
        self.assertEqual(execute(self.cache, self.journal, record, "undo", [9, 0, 0]), {1, 3})
        self.assertEqual(record["results"]["1"]["state"], "changed before undo failure")
        self.assertEqual(record["results"]["1"]["actual"], ["Old A"])
        self.assertEqual(record["results"]["2"]["state"], "undo failed")
        self.assertEqual(record["results"]["2"]["actual"], ["A new"])
        self.assertEqual(record["results"]["3"]["state"], "undone")

    # What: A later import that shares a re-cased category blocks
    #      exactly that group's undo; the independent group still
    #      undoes.
    def test_new_ingest_blocks_shared_recase_undo_but_not_other_group(self):
        record = self.batch_fixture({1: "thriller", 2: "Sci Fi", 3: "Science Fiction"},
                                    {"1": [1], "2": [2], "3": [3]},
                                    [["thriller", "Thriller"], ["Sci Fi", "Science Fiction"]])
        self.assertEqual(execute(self.cache, self.journal, record, "apply", [9, 21, 0]), {1, 2})
        # A later import now shares the canonical category. Re-casing it
        # would alter that book, which was not part of this change set.
        self.members["4"] = [1]
        updated = [["thriller", "Thriller"], ["Sci Fi", "SF"]]
        self.journal.write_rules("library", "tags", updated)
        self.assertEqual(execute(self.cache, self.journal, record, "undo", [9, 21, 0]), {2})
        self.assertEqual(record["results"]["1"]["state"], "undo failed")
        self.assertEqual(record["results"]["2"]["state"], "undone")
        self.assertEqual(self.names[self.members["4"][0]], "Thriller")
        self.assertEqual(self.journal.read_rules("library")["tags"], updated)

    # What: When a book keeps an unrelated legacy value (here
    #      unusual whitespace), the merge is skipped instead of
    #      normalizing that value away.
    def test_partial_merge_does_not_normalize_unrelated_legacy_values(self):
        record = self.batch_fixture({1: "A", 2: "A new", 3: "Other  Value"},
                                    {"1": [1, 3], "2": [1], "3": [2]},
                                    [["A", "A new"]])
        self.cache.fields["tags"].writer.adapter = lambda values: tuple(" ".join(v.split()) for v in values)
        self.assertEqual(execute(self.cache, self.journal, record, "apply", [9, 21, 0], exclude=[2]), set())
        self.assertEqual(record["results"]["1"]["state"], "skipped")
        self.assertIn("cannot preserve", record["results"]["1"]["reason"])
        self.cache.rename_items.assert_not_called()
        self.assertEqual(self.members["1"], [1, 3])

    # What: A lossy native adapter (it would rewrite values)
    #      blocks the undo before any write; the record stays
    #      applied.
    def test_undo_rejects_lossy_native_setter_before_writing(self):
        record = self.propose()
        execute(self.cache, self.journal, record, "apply", [9, 21, 0])
        self.cache.fields["tags"].writer.adapter = lambda values: ("Different spelling",)
        with self.assertRaisesRegex(ValueError, "cannot preserve"):
            execute(self.cache, self.journal, record, "undo", [9, 21, 0])
        self.cache.set_field.assert_not_called()
        self.assertEqual(self.journal.read(record["id"])["state"], "applied")

    # What: Series merges keep literal bracket names and every
    #      index, through apply, exclusion and undo.
    def test_partial_series_merge_and_undo_keep_literal_names_and_index(self):
        import re
        record = self.batch_fixture({1: "Cycle [2]", 2: "Cycle [3]"},
                                    {"1": [1], "2": [1], "3": [2]},
                                    [["Cycle [2]", "Cycle [3]"]], "series")
        indices = {1: 4.5, 2: 7.0, 3: 2.0}
        self.cache.field_for.side_effect = lambda field, book: (
            f"uuid-{book}" if field == "uuid" else indices[book])
        restore = self.cache.set_field.side_effect
        def native_set(field, values, **kwargs):
            if field == "series":
                parsed = {}
                for book, value in values.items():
                    match = re.match(r"(.*)\s+\[([.0-9]+)\]$", value)
                    if match:
                        parsed[book] = match[1]
                        indices[book] = float(match[2])
                    else:
                        parsed[book] = value
                restore(field, parsed, **kwargs)
            elif field == "series_index":
                indices.update(values)
        self.cache.set_field.side_effect = native_set
        self.assertEqual(execute(self.cache, self.journal, record, "apply", [9, 21, 0], exclude=[2]), {1})
        self.assertEqual(self.names[self.members["1"][0]], "Cycle [3]")
        self.assertEqual(self.names[self.members["2"][0]], "Cycle [2]")
        self.assertEqual(indices, {1: 4.5, 2: 7.0, 3: 2.0})
        self.assertEqual(execute(self.cache, self.journal, record, "undo", [9, 21, 0]), {1})
        self.assertEqual(self.names[self.members["1"][0]], "Cycle [2]")
        self.assertEqual(indices, {1: 4.5, 2: 7.0, 3: 2.0})

    # What: A case change whose category is shared with an
    #      excluded book is skipped entirely.
    def test_shared_case_change_skipped_if_owner_excluded(self):
        record = self.batch_fixture({1: "thriller"}, {"1": [1], "2": [1]}, [["thriller", "Thriller"]])
        self.assertEqual(execute(self.cache, self.journal, record, "apply", [9, 0, 0], exclude=[2]), set())
        self.assertEqual(record["results"]["1"]["state"], "skipped")
        self.assertEqual(self.names[1], "thriller")


class LauncherTest(unittest.TestCase):
    # What: Suite for run_operation(), the web-layer entry point that
    #      rechecks visibility and ownership before the native
    #      launcher runs.

    # What: The launcher applies a batch that contains deleted
    #      books (they are skipped), but refuses when a touched
    #      book is restricted.
    def test_batch_launcher_distinguishes_deleted_and_restricted_books(self):
        try:
            from metadata_tools.metadata_cleanup.merge import run_operation
        except ImportError:
            self.skipTest("SQLAlchemy not installed")
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(tmp)
            record = journal.propose({"field": "tags", "library": "lib",
                                      "groups": {"Target": [1]},
                                      "entities": {"1": {"name": "Source", "books": [1, 2]}},
                                      "books": {"1": {}, "2": {}}}, "admin")
            calibre = SimpleNamespace(session=Mock())
            config = SimpleNamespace(config_use_google_drive=False)
            with patch("metadata_tools.metadata_cleanup.merge.library_id", return_value="lib"), \
                    patch("metadata_tools.metadata_cleanup.merge.book_visibility", return_value=({2}, {2})) as visibility, \
                    patch("metadata_tools.metadata_cleanup.merge._run_native", return_value=Mock(stdout="")) as run:
                run_operation("apply", record["id"], "admin", calibre, None, config, journal)
                run.assert_called_once()
                visibility.return_value = ({1, 2}, {2})
                with self.assertRaisesRegex(ValueError, "not accessible"):
                    run_operation("apply", record["id"], "admin", calibre, None, config, journal)
                run.assert_called_once()

    # What: Direct merges recheck the target books against the
    #      current visibility at apply and undo time; a refusal
    #      touches no record.
    def test_direct_merge_rechecks_target_books_and_history(self):
        from metadata_tools.metadata_cleanup.merge import run_operation
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(tmp)
            record = journal.propose({"field": "tags", "library": "lib", "entities": {},
                                      "target_books": [2], "books": {"1": {}}}, "admin")
            calibre = SimpleNamespace(session=Mock())
            config = SimpleNamespace(config_use_google_drive=False)
            with patch("metadata_tools.metadata_cleanup.merge.library_id", return_value="lib"), \
                    patch("metadata_tools.metadata_cleanup.merge.book_visibility", return_value=({1, 2}, {1})), \
                    patch("metadata_tools.metadata_cleanup.merge._run_native") as run:
                with self.assertRaisesRegex(ValueError, "not accessible"):
                    run_operation("apply", record["id"], "admin", calibre, None, config, journal)
                record["state"] = "applied"
                journal.write(record)
                with self.assertRaisesRegex(ValueError, "not accessible"):
                    run_operation("undo", record["id"], "admin", calibre, None, config, journal)
                run.assert_not_called()
            self.assertEqual(journal.list("lib", "admin", {1, 2}, {1}), [])
            self.assertEqual(len(journal.list("lib", "admin", {1, 2}, {1, 2})), 1)

    # What: Only the change-set owner may run the operation; the
    #      launcher uses the installed paths, rolls back the
    #      session, and reports a native rejection.
    def test_native_paths_and_change_set_owner(self):
        try:
            from metadata_tools.metadata_cleanup.merge import run_operation
        except ImportError:
            self.skipTest("SQLAlchemy not installed")
        import os
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "metadata.db").touch()
            (root / "CALIBRE_RELEASE").write_text("9.21.0\n")
            books = root / "sshfs-library"
            books.mkdir()
            binary = root / "calibre-debug"
            binary.touch()
            binary.chmod(0o755)
            journal = Journal(root / "history")
            record = journal.propose({"field": "tags", "library": "lib", "entities": {},
                                      "books": {"1": {}}}, "admin")
            calibre = SimpleNamespace(session=Mock())
            config = SimpleNamespace(config_use_google_drive=False, config_binariesdir=str(root),
                                     config_calibre_dir=str(root), get_book_path=lambda: str(books))
            with patch.dict(os.environ, {"ACW_INSTALL_DIR": str(root)}), \
                    patch("metadata_tools.metadata_cleanup.merge.library_id", return_value="lib"), \
                    patch("metadata_tools.metadata_cleanup.merge.book_visibility", return_value=({1}, {1})), \
                    patch("metadata_tools.shared.calibre_runner.subprocess.run", return_value=Mock(stdout="")) as run:
                with self.assertRaisesRegex(ValueError, "another user"):
                    run_operation("apply", record["id"], "other", calibre, None, config, journal)
                run.assert_not_called()
                run_operation("apply", record["id"], "admin", calibre, None, config, journal)
                args = run.call_args.args[0]
                self.assertEqual(args[0], str(binary))
                self.assertEqual(args[-4:], [str(books), str(journal.directory), record["id"], "9.21.0"])
                self.assertEqual(run.call_args.kwargs["env"]["CALIBRE_OVERRIDE_DATABASE_PATH"],
                                 str(root / "metadata.db"))
                calibre.session.rollback.assert_called_once()
                from subprocess import CalledProcessError
                run.side_effect = CalledProcessError(1, args, stderr="metadata-cleanup: rejected: Source category contains a link or note")
                with self.assertRaisesRegex(ValueError, "Source category contains a link or note"):
                    run_operation("apply", record["id"], "admin", calibre, None, config, journal)

