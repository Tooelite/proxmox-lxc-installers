"""Opt-in test of assignment and undo against a real Calibre library.

What: Runs a full Mass Assign Series cycle on a real Calibre
      installation: create books, plan an assignment, apply it natively
      with exclusions, and undo it.
When: Runs only when calibre-debug is installed; otherwise the whole
      suite is skipped (accepted permanent skip baseline).
How:  The fixture script builds a real library with three books; the
      test plans assignments, runs the native script through
      calibre-debug, and checks the library database directly with
      SQLite after every step.
Where: Part of the metadata tools test suite in misc/autocaliweb/tests;
       with ACW_TEST_SOURCE set it tests the patched addon copy
       instead of the checkout.
"""
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import unittest

from metadata_tools.mass_assign_series.assignment import plan_assignment
from metadata_tools.mass_assign_series.journal import AssignmentJournal

DEBUG = shutil.which("calibre-debug")
FIXTURE = Path(__file__).with_name("calibre_fixture.py").resolve()


@unittest.skipUnless(DEBUG, "calibre-debug is not installed")
class AssignmentNativeIntegrationTest(unittest.TestCase):
    # What: One full cycle per assignment mode (add and replace),
    #      including exclusion and undo, verified in the database.

    def test_add_replace_undo_and_exclusion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = root / "library"
            library.mkdir()
            (root / "metadata_change_logs").mkdir()
            # How: An isolated HOME and Calibre config keep the test
            #      away from any real Calibre configuration.
            env = dict(os.environ, HOME=tmp, ACW_INSTALL_DIR=tmp,
                       CALIBRE_CONFIG_DIRECTORY=str(root / "config"))
            env.pop("CALIBRE_OVERRIDE_DATABASE_PATH", None)

            def run(*args):
                # What: Run a script through the real calibre-debug
                #      binary and return its output.
                return subprocess.run([DEBUG, *map(str, args)], check=True,
                                      text=True, stdout=subprocess.PIPE, env=env).stdout

            def query(sql, *args):
                # What: Read-only lookups directly in the library
                #      database, so the test does not depend on the
                #      tool's own code for verification.
                with sqlite3.connect(f"file:{library / 'metadata.db'}?mode=ro", uri=True) as db:
                    return db.execute(sql, args).fetchall()

            def series(bid):
                # What: The series names of one book.
                return [name for name, in query(
                    "SELECT s.name FROM series s JOIN books_series_link l ON l.series=s.id WHERE l.book=?", bid)]

            def indices():
                # What: The series indices of all books.
                return dict(query("SELECT id, series_index FROM books"))

            # How: Create three books: one with an existing series,
            #      one with a fractional index, one without a series.
            books = []
            for i, series_name, index in [(1, "Adventure", 42), (2, "SF", 2.5), (3, None, 1)]:
                book = root / f"book{i}.txt"
                book.write_text(f"Test book {i}")
                books.append(dict(file=str(book), title=f"Book {i}", author="Author",
                                  tags=["Keep tag"], series=series_name, series_index=index))
            version = run("-e", FIXTURE, "--", library, json.dumps(books)).strip()
            journal = AssignmentJournal(root)
            module = Path(__file__).resolve().parents[1] / "metadata_tools"
            if os.environ.get("ACW_TEST_SOURCE"):
                module = Path(os.environ["ACW_TEST_SOURCE"]).resolve() / "cps/metadata_cleanup"
            script = module / "mass_assign_series/native.py"

            def native(action, record, exclude="[]"):
                # What: Run the assignment tool's native script for
                #      one record, with an optional exclusion list.
                run("-e", script, "--", action, library, root, record["id"], version, exclude)

            original_indices = indices()
            original_tags = query("SELECT * FROM books_tags_link ORDER BY id")
            for mode in ("add", "replace"):
                # How: Plan an assignment of a new series to all books,
                #      record it, apply it natively (book 2 excluded in
                #      replace mode), verify the database, then undo
                #      and verify the original state again.
                books = {bid: {"uuid": uuid, "series": series(bid), "series_index": index}
                         for bid, uuid, index in query("SELECT id, uuid, series_index FROM books")}
                plan = plan_assignment(set(books), books, "New [7]", mode,
                                       [name for name, in query("SELECT name FROM series")])
                record = journal.propose(dict(plan, library=query("SELECT uuid FROM library_id")[0][0]), "admin")
                native("apply", record, '["2"]' if mode == "replace" else "[]")
                # What: add keeps existing series, replace overwrites
                #      them; the excluded book keeps its series; tags
                #      and indices are never touched.
                self.assertEqual(series(1), ["Adventure"] if mode == "add" else ["New [7]"])
                self.assertEqual(series(2), ["SF"])
                self.assertEqual(series(3), ["New [7]"])
                self.assertEqual(indices(), original_indices)
                self.assertEqual(query("SELECT * FROM books_tags_link ORDER BY id"), original_tags)
                # What: Undo restores exactly the recorded state.
                native("undo", record)
                self.assertEqual(series(1), ["Adventure"])
                self.assertEqual(series(2), ["SF"])
                self.assertEqual(series(3), [])
                self.assertEqual(indices(), original_indices)
