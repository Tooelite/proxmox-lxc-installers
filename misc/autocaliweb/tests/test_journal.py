"""History housekeeping must not affect metadata, mappings or other users.

What: Checks the history housekeeping of both tools: clearing completed
      entries deletes exactly the entries of the current library and
      actor, and the clear buttons on the pages reuse the shared
      confirmation dialog.
When: Runs with the local regression suite, after every change to the
      journal modules, the templates or this suite.
How:  Each test fills a temporary history directory with records and
      rules, runs delete_all or reads the template script, and compares
      what remains.
Where: Part of the metadata tools test suite in misc/autocaliweb/tests;
       runs without a live Calibre installation (the dialog test needs
       Node.js and skips without it).
"""
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from metadata_tools.metadata_cleanup.journal import Journal
from metadata_tools.shared.journal import DELETABLE_STATES
from metadata_tools.mass_assign_series.journal import AssignmentJournal


class HistoryClearTest(unittest.TestCase):
    # What: Suite for delete_all() in both journals.

    def setUp(self):
        # How: A fresh temporary directory with both journals.
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.merge = Journal(self.root / "metadata_cleanup_history")
        self.assignment = AssignmentJournal(self.root)

    def record(self, journal, state="applied", actor="admin", library="lib", books=(1,), **plan):
        # What: Small helper that writes one history record with
        #      overridable state, actor, library and plan parts.
        record = {"id": str(uuid4()), "state": state, "actor": actor,
                  "created": "2026-01-01", "plan": {"library": library,
                  "books": {str(bid): {} for bid in books}, **plan}}
        journal.write(record)
        return record

    def test_clear_completed_entries_beyond_display_limit(self):
        # What: delete_all removes every completed entry, including the
        #      ones beyond the 30-entry display limit, and reports the
        #      removed count; a second call finds nothing left.
        for journal in (self.merge, self.assignment):
            with self.subTest(journal=journal.directory.name):
                for i in range(35):
                    self.record(journal, state=DELETABLE_STATES[i % len(DELETABLE_STATES)])
                self.assertEqual(len(journal.list("lib", "admin", {1}, {1})), 30)
                with journal.locked():
                    self.assertEqual(journal.delete_all("lib", "admin", {1}, {1}), 35)
                    self.assertEqual(journal.delete_all("lib", "admin", {1}, {1}), 0)
                self.assertEqual(journal.list("lib", "admin", {1}, {1}), [])

    def test_clear_preserves_rules_other_history_and_inaccessible_records(self):
        # What: Clearing touches only completed entries of the current
        #      library and actor: in-flight records, other actors or
        #      libraries, unaffected books, saved mappings and the
        #      other tool's history stay untouched.
        for journal, other in ((self.merge, self.assignment), (self.assignment, self.merge)):
            with self.subTest(journal=journal.directory.name):
                self.merge.write_rules("lib", "tags", [["A", "B"]])
                keep = [self.record(journal, state=state) for state in
                        ("proposed", "applying", "undoing", "incomplete")]
                keep += [self.record(journal, actor="someone"),
                         self.record(journal, library="other"),
                         self.record(journal, books=(2,)),
                         self.record(journal, target_books=[2]),
                         self.record(journal, groups={}, entities={"1": {"books": [2]}})]
                deleted = self.record(journal, books=(99,))
                other_record = self.record(other)
                with journal.locked():
                    self.assertEqual(journal.delete_all("lib", "admin", {1, 2}, {1}), 1)
                for record in keep:
                    self.assertEqual(journal.read(record["id"]), record)
                self.assertEqual(other.read(other_record["id"]), other_record)
                with self.assertRaises(FileNotFoundError):
                    journal.read(deleted["id"])
                self.assertEqual(self.merge.read_rules("lib"), {"tags": [["A", "B"]]})
                # Isolate the next subtest.
                for directory in (self.merge.directory, self.assignment.directory):
                    for path in directory.glob("*.json"):
                        if path.name != "value-map.json":
                            path.unlink()


class HistoryDialogTest(unittest.TestCase):
    # What: Suite for the clear buttons on the cleanup and assignment
    #      pages; both must go through the shared confirmation dialog
    #      with the "Undo will no longer be available" warning.

    def test_clear_buttons_reuse_existing_modal(self):
        # What: The page scripts wire single-entry deletion and Clear
        #      History to the shared dialog and submit only after the
        #      admin confirms.
        # How: The template's inline script is extracted, template
        #      expressions are replaced with plain JSON strings, and a
        #      small Node.js harness runs the script against fake
        #      forms and records what the dialog receives.
        import json
        import re
        import shutil
        import subprocess
        if not shutil.which("node"):
            self.skipTest("Node.js is not installed")
        root = Path(__file__).resolve().parents[1] / "metadata_tools"
        for path, kind in ((root / "metadata_cleanup/templates/metadata_cleanup.html", "cleanup"),
                           (root / "mass_assign_series/templates/mass_assign_series.html", "assign")):
            with self.subTest(template=path.name):
                template = path.read_text()
                self.assertIn(f'data-{kind}-delete="all"', template)
                self.assertIn("{{ delete_confirm_modal() }}", template)
                script = template.split(f"document.querySelectorAll('form[data-{kind}-delete]')", 1)[1]
                script = "document.querySelectorAll('form[data-" + kind + "-delete]')" + script.split("  })();", 1)[0]
                script = re.sub(r"{{ _\('([^']*)'\)\|tojson }}",
                                lambda match: json.dumps(match.group(1)), script)
                setup = """
const assert = require('node:assert/strict');
const calls = [];
function form(dataset) {
  const button = {addEventListener(event, fn) { this[event] = fn; }};
  return {dataset, button, querySelector() { return button; },
          submit() { calls.push('submit'); }};
}
const single = form({});
const bulk = form({""" + kind + """Delete: 'all'});
const modal = {querySelector() { return {classList: {remove() {}, add() {}}}; }};
const document = {querySelectorAll() { return [single, bulk]; }, getElementById() { return modal; }};
function confirmDialog(id, modal, data, yes, no, content) {
  calls.push({modal, data, yes, content});
}
"""
                checks = """
single.button.click();
bulk.button.click();
assert.equal(calls.length, 2);
assert.equal(calls[0].content.header, 'Delete history entry');
assert.equal(calls[1].content.header, 'Clear History');
assert.equal(calls[1].modal, 'GeneralDeleteModal');
assert.match(calls[1].content.main, /Undo will no longer be available/);
assert.match(calls[1].content.main, /Books/);
calls[1].yes(calls[1].data);
assert.equal(calls[2], 'submit');
"""
                subprocess.run(["node", "-e", setup + script + checks], check=True)
