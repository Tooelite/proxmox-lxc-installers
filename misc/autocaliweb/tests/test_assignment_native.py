"""Opt-in test of assignment and undo against a real Calibre library."""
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
    def test_add_replace_undo_and_exclusion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = root / "library"
            library.mkdir()
            (root / "metadata_change_logs").mkdir()
            env = dict(os.environ, HOME=tmp, ACW_INSTALL_DIR=tmp,
                       CALIBRE_CONFIG_DIRECTORY=str(root / "config"))
            env.pop("CALIBRE_OVERRIDE_DATABASE_PATH", None)

            def run(*args):
                return subprocess.run([DEBUG, *map(str, args)], check=True,
                                      text=True, stdout=subprocess.PIPE, env=env).stdout

            def query(sql, *args):
                with sqlite3.connect(f"file:{library / 'metadata.db'}?mode=ro", uri=True) as db:
                    return db.execute(sql, args).fetchall()

            def series(bid):
                return [name for name, in query(
                    "SELECT s.name FROM series s JOIN books_series_link l ON l.series=s.id WHERE l.book=?", bid)]

            def indices():
                return dict(query("SELECT id, series_index FROM books"))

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
                run("-e", script, "--", action, library, root, record["id"], version, exclude)

            original_indices = indices()
            original_tags = query("SELECT * FROM books_tags_link ORDER BY id")
            for mode in ("add", "replace"):
                books = {bid: {"uuid": uuid, "series": series(bid), "series_index": index}
                         for bid, uuid, index in query("SELECT id, uuid, series_index FROM books")}
                plan = plan_assignment(set(books), books, "New [7]", mode,
                                       [name for name, in query("SELECT name FROM series")])
                record = journal.propose(dict(plan, library=query("SELECT uuid FROM library_id")[0][0]), "admin")
                native("apply", record, '["2"]' if mode == "replace" else "[]")
                self.assertEqual(series(1), ["Adventure"] if mode == "add" else ["New [7]"])
                self.assertEqual(series(2), ["SF"])
                self.assertEqual(series(3), ["New [7]"])
                self.assertEqual(indices(), original_indices)
                self.assertEqual(query("SELECT * FROM books_tags_link ORDER BY id"), original_tags)
                native("undo", record)
                self.assertEqual(series(1), ["Adventure"])
                self.assertEqual(series(2), ["SF"])
                self.assertEqual(series(3), [])
                self.assertEqual(indices(), original_indices)
