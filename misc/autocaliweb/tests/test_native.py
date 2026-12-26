"""Integration against the Calibre binary installed in the native LXC.

What: Runs the real Metadata Cleanup merge, undo and ingest cycle
      against a real Calibre library, verified directly in the
      library database.
When: Runs only when calibre-debug is installed; otherwise the whole
      suite is skipped (accepted permanent skip baseline).
How:  The fixture script builds a real library with a few books; this
      suite plans merges with the same code the admin page uses, runs
      the native script through calibre-debug, and checks rows and
      file bytes with SQLite after every step.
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

from metadata_tools.metadata_cleanup.journal import Journal


DEBUG = shutil.which("calibre-debug")
FIXTURE = Path(__file__).with_name("calibre_fixture.py").resolve()


@unittest.skipUnless(DEBUG, "calibre-debug is not installed")
class NativeIntegrationTest(unittest.TestCase):
    # What: One long walk through the cleanup contract on a real
    #      library: merge and undo in every field, case-only
    #      duplicates, remembered rules on import, batch change sets,
    #      exclusions, literal series brackets and protected legacy
    #      values.

    def test_real_library_merge_and_undo(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = root / "library"
            library.mkdir()
            env = dict(os.environ, HOME=tmp, CALIBRE_CONFIG_DIRECTORY=str(root / "config"))
            env.pop("CALIBRE_OVERRIDE_DATABASE_PATH", None)
            env["ACW_INSTALL_DIR"] = tmp
            logs = root / "metadata_change_logs"
            logs.mkdir()

            def run(*args):
                # What: Run one script through the real calibre-debug
                #      binary and return its output.
                return subprocess.run([DEBUG, *map(str, args)], check=True,
                                      text=True, stdout=subprocess.PIPE, env=env).stdout

            def populate(*rows):
                # What: Create or update books in the real library
                #      through the fixture script.
                return run("-e", FIXTURE, "--", library, json.dumps(rows)).strip()

            books = []
            for i, author, tag, series in [
                (1, "A. Writer", "Science-Fiction", "Series-One"),
                (2, "A Writer", "Science Fiction", "Series One"),
            ]:
                book = root / f"book{i}.txt"
                book.write_text(f"Test book {i}")
                books.append(dict(file=str(book), title=f"Book {i}", author=author,
                                  tags=[tag], series=series, publisher=f"Publisher {i}"))

            version = populate(*books)
            journal = Journal(root / "history")
            module = Path(__file__).resolve().parents[1] / "metadata_tools"
            if os.environ.get("ACW_TEST_SOURCE"):
                module = Path(os.environ["ACW_TEST_SOURCE"]).resolve() / "cps/metadata_cleanup"
            script = module / "metadata_cleanup/native.py"

            def query(sql, *args):
                # What: Read-only lookups directly in the library
                #      database, so the checks do not depend on the
                #      tool's own code.
                with sqlite3.connect(f"file:{library / 'metadata.db'}?mode=ro", uri=True) as db:
                    return db.execute(sql, args).fetchall()

            def native(action, record_id, *extra):
                # What: Run the cleanup tool's native script for one
                #      record, with extra arguments like exclusions or
                #      "remember".
                run("-e", script, "--", action, library, journal.directory, record_id, version, *extra)

            def propose_batch(field, column, rules):
                # What: Plan and record a batch merge exactly like the
                #      admin page does: read values from the database,
                #      run the same planning code, attach the book
                #      uuids, and propose the record.
                from metadata_tools.shared.values import Value
                from metadata_tools.metadata_cleanup.rules import plan_changes

                library_id = query("SELECT uuid FROM library_id")[0][0]
                journal.write_rules(library_id, field, rules)
                values = [Value(i, name, tuple(b for b, in query(
                    f"SELECT book FROM books_{field}_link WHERE {column}=?", i)))
                          for i, name in query(f"SELECT id,name FROM {field}")]
                plan = plan_changes(field, values, rules)
                for key, change in plan["books"].items():
                    change["uuid"] = query("SELECT uuid FROM books WHERE id=?", int(key))[0][0]
                return journal.propose(dict(plan, library=library_id, field=field, rules=rules), "admin")

            def book_file(book_id):
                # What: The format file path of one book, to prove the
                #      merge never touches the file bytes.
                path, name, extension = query(
                    "SELECT books.path, data.name, data.format FROM books JOIN data ON books.id=data.book WHERE books.id=?",
                    book_id)[0]
                return library / path / (name + "." + extension.lower())

            # What: For every supported field, merge the two spelling
            #      variants into the target and undo it again; the
            #      database rows must match after each step, the
            #      format file bytes must stay unchanged, and no
            #      change-log event may appear for the merged book
            #      (the merge path enforces only explicit metadata
            #      updates, not file rewrites).
            for field, column in [("tags", "tag"), ("series", "series"),
                                  ("publishers", "publisher"), ("authors", "author")]:
                with self.subTest(field=field):
                    link = f"books_{field}_link"
                    rows = query(f"SELECT v.id, v.name, l.book FROM {field} v JOIN {link} l ON l.{column}=v.id ORDER BY l.book")
                    (target, target_name, _), (source, source_name, _) = rows
                    original_file = book_file(2)
                    original_content = original_file.read_bytes()
                    record = journal.propose({
                        "field": field, "target": target, "sources": [source],
                        "library": query("SELECT uuid FROM library_id")[0][0],
                        "entities": {str(target): {"name": target_name}, str(source): {"name": source_name}},
                        "books": {"2": {"uuid": query("SELECT uuid FROM books WHERE id=2")[0][0],
                                        "before": [source], "after": [target]}},
                        "target_books": [1]}, "admin")
                    native("apply", record["id"])
                    self.assertFalse(list(logs.glob("*-2.json")))
                    for path in logs.glob("*.json"):
                        path.unlink()
                    self.assertEqual(query(f"SELECT v.name FROM {field} v JOIN {link} l ON l.{column}=v.id ORDER BY l.book"),
                                     [(target_name,), (target_name,)])
                    self.assertEqual(book_file(2).read_bytes(), original_content)
                    native("undo", record["id"])
                    self.assertFalse(list(logs.glob("*-2.json")))
                    for path in logs.glob("*.json"):
                        path.unlink()
                    self.assertEqual(query(f"SELECT v.name FROM {field} v JOIN {link} l ON l.{column}=v.id ORDER BY l.book"),
                                     [(target_name,), (source_name,)])
                    self.assertEqual(book_file(2).read_bytes(), original_content)

            # Calibre's normal setter does not create case-only duplicate
            # categories. Reproduce a legacy duplicate in the test library.
            with sqlite3.connect(library / "metadata.db") as db:
                db.execute("UPDATE tags SET name='Ärger' WHERE name='Science-Fiction'")
                db.execute("UPDATE tags SET name='ärger' WHERE name='Science Fiction'")
            rows = query("SELECT t.id,t.name,l.book FROM tags t JOIN books_tags_link l ON l.tag=t.id ORDER BY l.book")
            (source, source_name, _), (target, target_name, _) = rows
            record = journal.propose({
                "field": "tags", "target": target, "sources": [source], "undoable": False,
                "library": query("SELECT uuid FROM library_id")[0][0],
                "entities": {str(target): {"name": target_name}, str(source): {"name": source_name}},
                "books": {"1": {"uuid": query("SELECT uuid FROM books WHERE id=1")[0][0],
                                "before": [source], "after": [target]}},
                "target_books": [2]}, "admin")
            native("apply", record["id"])
            self.assertEqual(query("SELECT t.name FROM tags t JOIN books_tags_link l ON l.tag=t.id ORDER BY l.book"),
                             [(target_name,), (target_name,)])


            # An approved rule is reused on the next import, not on unrelated books.
            populate({"id": 1, "tags": ["Crime Fiction"]},
                     {"id": 2, "tags": ["Crime-Fiction"]})
            (source, source_name), (target, target_name) = query(
                "SELECT t.id,t.name FROM tags t JOIN books_tags_link l ON t.id=l.tag ORDER BY l.book")
            record = journal.propose({
                "field": "tags", "target": target, "sources": [source],
                "library": query("SELECT uuid FROM library_id")[0][0],
                "entities": {str(target): {"name": target_name}, str(source): {"name": source_name}},
                "books": {"1": {"uuid": query("SELECT uuid FROM books WHERE id=1")[0][0],
                                "before": [source], "after": [target]}},
                "target_books": [2]}, "admin")
            native("apply", record["id"], "remember")
            book = root / "book3.epub"
            from zipfile import ZipFile
            with ZipFile(book, "w") as archive:
                archive.writestr("mimetype", "application/epub+zip")
                archive.writestr("META-INF/container.xml", '''<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>''')
                archive.writestr("content.opf", '''<?xml version="1.0"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="id">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="id">book3</dc:identifier>
<dc:title>Book 3</dc:title><dc:language>en</dc:language></metadata>
<manifest><item id="chapter" href="chapter.xhtml" media-type="application/xhtml+xml"/></manifest>
<spine><itemref idref="chapter"/></spine></package>''')
                archive.writestr("chapter.xhtml", '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Book 3</title></head><body><p>Test book 3</p></body></html>')
            populate(dict(file=str(book), title="Book 3", author="A Writer",
                          tags=["Crime Fiction", "Unrelated"]))
            native("ingest", "3", "[]")
            self.assertCountEqual(query("SELECT t.name FROM tags t JOIN books_tags_link l ON t.id=l.tag WHERE l.book=3"),
                                  [("Crime-Fiction",), ("Unrelated",)])
            self.assertTrue(list(logs.glob("*-3.json")))

            # Preview and apply several mappings in one change set, with both
            # an already existing and a new canonical category.
            from metadata_tools.shared.values import Value
            from metadata_tools.metadata_cleanup.rules import plan_changes
            populate({"id": 2, "tags": ["Crime-Fiction", "Crime"]})
            rules = [["Crime-Fiction", "Crime"], ["Unrelated", "Other"]]
            journal.write_rules(record["plan"]["library"], "tags", rules)
            values = []
            for i, name in query("SELECT id,name FROM tags ORDER BY id"):
                ids = tuple(b for b, in query("SELECT book FROM books_tags_link WHERE tag=? ORDER BY book", i))
                if ids:
                    values.append(Value(i, name, ids))
            plan = plan_changes("tags", values, rules)
            self.assertEqual(len(plan["groups"]), 2)
            for key, change in plan["books"].items():
                change["uuid"] = query("SELECT uuid FROM books WHERE id=?", int(key))[0][0]
            before = query("SELECT book,name FROM tags JOIN books_tags_link ON tags.id=tag ORDER BY book,name")
            batch = journal.propose(dict(plan, library=record["plan"]["library"], field="tags", rules=rules), "admin")
            native("apply", batch["id"])
            self.assertEqual(query("SELECT book,name FROM tags JOIN books_tags_link ON tags.id=tag ORDER BY book,name"),
                             [(1, "Crime"), (2, "Crime"), (3, "Crime"), (3, "Other")])
            native("undo", batch["id"])
            self.assertEqual(query("SELECT book,name FROM tags JOIN books_tags_link ON tags.id=tag ORDER BY book,name"), before)

            # Restrict a normal merge to selected books; keep a shared source
            # on excluded books. A simple case rename is reversible.
            values = [Value(i, name, tuple(b for b, in query("SELECT book FROM books_tags_link WHERE tag=?", i)))
                      for i, name in query("SELECT id,name FROM tags")]
            plan = plan_changes("tags", values, rules)
            for key, change in plan["books"].items():
                change["uuid"] = query("SELECT uuid FROM books WHERE id=?", int(key))[0][0]
            batch = journal.propose(dict(plan, library=record["plan"]["library"], field="tags", rules=rules), "admin")
            native("apply", batch["id"], "exclude", "[1]")
            self.assertEqual(query("SELECT book,name FROM tags JOIN books_tags_link ON tags.id=tag ORDER BY book,name"),
                             [(1, "Crime-Fiction"), (2, "Crime"), (3, "Crime"), (3, "Other")])
            native("undo", batch["id"])
            self.assertEqual(query("SELECT book,name FROM tags JOIN books_tags_link ON tags.id=tag ORDER BY book,name"), before)

            # What: A pure case rename of an existing value is planned
            #      as reversible and survives an apply-undo roundtrip
            #      without touching anything else.
            recase = [["Unrelated", "unrelated"]]
            journal.write_rules(record["plan"]["library"], "tags", recase)
            values = [Value(i, name, tuple(b for b, in query("SELECT book FROM books_tags_link WHERE tag=?", i)))
                      for i, name in query("SELECT id,name FROM tags")]
            plan = plan_changes("tags", values, recase)
            self.assertTrue(plan["undoable"])
            for key, change in plan["books"].items():
                change["uuid"] = query("SELECT uuid FROM books WHERE id=?", int(key))[0][0]
            batch = journal.propose(dict(plan, library=record["plan"]["library"], field="tags", rules=recase), "admin")
            native("apply", batch["id"])
            self.assertIn((3, "unrelated"), query("SELECT book,name FROM tags JOIN books_tags_link ON tags.id=tag"))
            native("undo", batch["id"])
            self.assertEqual(query("SELECT book,name FROM tags JOIN books_tags_link ON tags.id=tag ORDER BY book,name"), before)


            # Calibre parses the last bracket as the index. The preceding
            # bracket must remain part of the literal series name.
            populate({"id": 1, "series": "Cycle [2] [4.5]"},
                     {"id": 2, "series": "Cycle [2] [7]"},
                     {"id": 3, "series": "Cycle [3] [2]"})
            series_query = ("SELECT l.book,s.name,b.series_index FROM series s JOIN books_series_link l ON s.id=l.series "
                            "JOIN books b ON b.id=l.book ORDER BY l.book")
            before = query(series_query)
            self.assertEqual(before, [(1, "Cycle [2]", 4.5), (2, "Cycle [2]", 7.0), (3, "Cycle [3]", 2.0)])
            batch = propose_batch("series", "series", [["Cycle [2]", "Cycle [3]"]])
            native("apply", batch["id"], "exclude", "[2]")
            self.assertEqual(query(series_query),
                             [(1, "Cycle [3]", 4.5), (2, "Cycle [2]", 7.0), (3, "Cycle [3]", 2.0)])
            native("undo", batch["id"])
            self.assertEqual(query(series_query), before)

            # A restricted rename uses Calibre's setter. It must not also
            # rewrite an unrelated legacy tag with unusual whitespace.
            populate({"id": 1, "tags": ["Legacy Source", "Other Value"]},
                     {"id": 2, "tags": ["Legacy Source"]},
                     {"id": 3, "tags": ["Canonical"]})
            with sqlite3.connect(library / "metadata.db") as db:
                db.execute("UPDATE tags SET name='Other  Value' WHERE name='Other Value'")
            tag_query = "SELECT book,name FROM tags JOIN books_tags_link ON tags.id=tag ORDER BY book,name"
            before = query(tag_query)
            batch = propose_batch("tags", "tag", [["Legacy Source", "Canonical"]])
            native("apply", batch["id"], "exclude", "[2]")
            self.assertEqual(journal.read(batch["id"])["results"]["1"]["state"], "skipped")
            self.assertEqual(query(tag_query), before)
            native("ingest", "1", "[]")
            self.assertEqual(query(tag_query), before)
