"""History housekeeping must not affect metadata, mappings or other users."""
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from metadata_tools.metadata_cleanup.journal import Journal
from metadata_tools.shared.journal import DELETABLE_STATES
from metadata_tools.mass_assign_series.journal import AssignmentJournal


class HistoryClearTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.merge = Journal(self.root / "metadata_cleanup_history")
        self.assignment = AssignmentJournal(self.root)

    def record(self, journal, state="applied", actor="admin", library="lib", books=(1,), **plan):
        record = {"id": str(uuid4()), "state": state, "actor": actor,
                  "created": "2026-01-01", "plan": {"library": library,
                  "books": {str(bid): {} for bid in books}, **plan}}
        journal.write(record)
        return record

    def test_clear_completed_entries_beyond_display_limit(self):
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
    def test_clear_buttons_reuse_existing_modal(self):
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
