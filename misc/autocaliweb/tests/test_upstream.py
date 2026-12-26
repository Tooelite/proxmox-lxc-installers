"""Opt-in contract test against the patched pinned ACW release.

What: Checks the addon against the real, patched AutoCaliWeb source:
      blueprint registration, the visibility filter, and the exact
      edit/upload functions that apply saved mappings before writing.
When: Runs only when ACW_TEST_SOURCE points to a patched ACW checkout
      of the pinned release; otherwise the suite is skipped (accepted
      permanent skip baseline). Most valuable right after an ACW
      version jump.
How:  The test imports the patched source, builds an in-memory
      database with books, values and a restricted tag, and exercises
      the addon code paths against it with a restricted user.
Where: Part of the metadata tools test suite in misc/autocaliweb/tests;
       needs no running ACW service, only the patched source tree.
"""
import os
import tempfile
from pathlib import Path
import unittest
from types import SimpleNamespace
from unittest.mock import patch


@unittest.skipUnless(os.environ.get("ACW_TEST_SOURCE"),
                     "Set ACW_TEST_SOURCE and PYTHONPATH to patched ACW source")
class UpstreamTest(unittest.TestCase):
    # What: One large contract pass: models, filters, all three
    #      blueprints, and the mapped edit functions.

    def test_actual_models_filters_and_blueprint(self):
        # How: Point the import at the patched source, then work
        #      through the addon contract section by section.
        source = Path(os.environ["ACW_TEST_SOURCE"]).resolve()
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(temporary.name)
        import sqlalchemy as sa
        from sqlalchemy.orm import Session
        from flask import g
        import cps
        from cps import db, calibre_db
        from cps.metadata_cleanup.routes import metadata_cleanup
        from cps.metadata_cleanup.shared.acw import book_visibility, read_visible_session
        from cps.metadata_cleanup.metadata_cleanup.analysis import candidates, preview_merge

        # What: The patched source is the pinned release, and all
        #      three tool blueprints register with their admin URLs,
        #      the cleanup one exactly once.
        self.assertEqual(Path(cps.__file__).resolve().parents[1], source)
        self.assertEqual(cps.constants.STABLE_VERSION, "v0.12.13")
        cps.app.register_blueprint(metadata_cleanup)
        from cps.metadata_cleanup.mass_assign_series import routes as assignments
        cps.app.register_blueprint(assignments.mass_assign_series)
        self.assertIn("/admin/mass-assign-series", {r.rule for r in cps.app.url_map.iter_rules()})
        self.assertIn("/admin/mass-assign-series/preview", {r.rule for r in cps.app.url_map.iter_rules()})
        from cps.metadata_cleanup.guess_series_numbers import routes as guessing
        cps.app.register_blueprint(guessing.guess_series_numbers)
        self.assertIn("/admin/guess-series-numbers", {r.rule for r in cps.app.url_map.iter_rules()})
        self.assertIn("/admin/guess-series-numbers/preview", {r.rule for r in cps.app.url_map.iter_rules()})
        rules = [r for r in cps.app.url_map.iter_rules()
                 if r.endpoint == "metadata_cleanup.index"]
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0].rule, "/admin/metadata-cleanup")

        # How: Build an in-memory database with three books and four
        #      value fields; the tag "Restricted" hides book 2 from
        #      the restricted user.
        engine = sa.create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        with engine.connect() as conn:
            conn.exec_driver_sql("ATTACH DATABASE ':memory:' AS calibre")
            conn.exec_driver_sql("ATTACH DATABASE ':memory:' AS app_settings")
            conn.commit()
            db.Base.metadata.create_all(conn)
            conn.commit()
            with Session(conn, autoflush=False) as session:
                session.execute(db.Books.__table__.insert(), [
                    {"id": 1, "title": "Visible", "uuid": "book-1"}, {"id": 2, "title": "Restricted", "uuid": "book-2"},
                    {"id": 3, "title": "Visible without series", "uuid": "book-3"}])
                for model, link, key in [
                    (db.Tags, db.books_tags_link, "tag"),
                    (db.Authors, db.books_authors_link, "author"),
                    (db.Series, db.books_series_link, "series"),
                    (db.Publishers, db.books_publishers_link, "publisher"),
                ]:
                    rows = [{"id": 1, "name": "Science-Fiction"},
                            {"id": 2, "name": "Science Fiction"},
                            {"id": 3, "name": "Restricted"}]
                    if "sort" in model.__table__.c:
                        for row in rows:
                            row["sort"] = row["name"]
                    session.execute(model.__table__.insert(), rows)
                    session.execute(link.insert(), [
                        {"book": 1, key: 1}, {"book": 1, key: 2},
                        {"book": 2, key: 2}, {"book": 2, key: 3}])
                session.execute(db.Library_Id.__table__.insert(), {"id": 1, "uuid": "library-1"})
                session.commit()
                session.execute(sa.text("PRAGMA query_only=ON"))

                user = SimpleNamespace(
                    filter_language=lambda: "all",
                    list_denied_tags=lambda: ["Restricted"],
                    list_allowed_tags=lambda: [""],
                )
                with cps.app.test_request_context(), patch.object(db, "current_user", user), \
                        patch.object(calibre_db, "config", SimpleNamespace(config_restricted_column=0)):
                    # What: The visibility filter splits visible from
                    #      all books, and every field search and the
                    #      candidate grouping see only visible
                    #      values of visible books.
                    g.lib_sql = session
                    self.assertEqual(book_visibility(calibre_db, db), ({1, 2, 3}, {1, 3}))
                    for field in ("tags", "authors", "series", "publishers"):
                        with self.subTest(field=field):
                            values, books = read_visible_session(field, calibre_db, db)
                            self.assertEqual(books, {1: "Visible"})
                            self.assertEqual({v.id for v in values}, {1, 2})
                            self.assertEqual(len(candidates(field, values)), 1)
                            self.assertEqual(len(preview_merge(field, values, 1, [2]).changes), 1)

                    # What: Mass Assign filters respect the
                    #      visibility: the restricted book is never
                    #      in the results, its title never matches.
                    filters = assignments._args(dict(field="authors", mode="contains", query="Science",
                                                     title_mode="contains", title_query="Visible", metadata_filter="1", title_filter="1"))
                    groups, titles, series_names, rows = assignments._read(filters)
                    self.assertEqual(titles, {1: "Visible", 3: "Visible without series"})
                    self.assertEqual(len(rows), 1)
                    self.assertEqual(rows[0].id, 1)
                    self.assertCountEqual(rows[0].authors, ["Science-Fiction", "Science Fiction"])
                    self.assertCountEqual(rows[0].series, ["Science-Fiction", "Science Fiction"])
                    self.assertEqual({group.name: group.books for group in groups},
                                     {"Science-Fiction": (1,), "Science Fiction": (1,)})
                    filters["title_query"] = "Restricted"
                    self.assertEqual(assignments._read(filters)[0], ())

                    # What: Guess reads only visible books; the
                    #      series-less book lands in without_series,
                    #      the multi-series book in review.
                    from cps.metadata_cleanup.guess_series_numbers.extraction import guess
                    books = guessing._read()
                    self.assertEqual({book.id for book in books}, {1, 3})
                    guessed = guess(books, "trailing_number")
                    self.assertEqual(guessed.proposals, ())
                    self.assertEqual(guessed.without_series, (3,))
                    self.assertEqual([item.reason for item in guessed.review],
                                     ["Book has multiple series"])

                    # What: The empty mode finds series-less books
                    #      and ignores the query field.
                    filters = assignments._args(dict(field="series", mode="empty", query="ignored",
                                                     title_mode="contains", title_query="Visible", metadata_filter="1", title_filter="1"))
                    self.assertEqual(filters["query"], "ignored")
                    groups, _, series_names, rows = assignments._read(filters)
                    self.assertEqual(groups[0].books, (3,))
                    self.assertEqual([row.id for row in rows], [3])
                    self.assertEqual(rows[0].series, ())
                    self.assertCountEqual(series_names, ["Science-Fiction", "Science Fiction"])
                    # What: A merge plan that touches books outside
                    #      the visibility is rejected at plan time.
                    from cps.metadata_cleanup.metadata_cleanup.merge import plan_merge
                    visible, _ = read_visible_session("tags", calibre_db, db)
                    preview = preview_merge("tags", visible, 1, [2])
                    with self.assertRaisesRegex(ValueError, "not accessible"):
                        plan_merge(preview, calibre_db, db)
                    user.list_denied_tags = lambda: [""]
                    values, _ = read_visible_session("tags", calibre_db, db)
                    plan = plan_merge(preview_merge("tags", values, 1, [2]), calibre_db, db)
                    self.assertEqual(set(plan["books"]), {"1", "2"})

                    # The exact pinned ACW edit/upload functions use saved
                    # mappings before writing values or constructing paths.
                    # What: The pinned ACW edit and upload functions apply
                    #      the saved mappings through the addon hook before
                    #      any value is written.
                    from cps.metadata_cleanup.acw import map_incoming
                    from cps.metadata_cleanup.metadata_cleanup.journal import Journal
                    from cps import editbooks
                    settings = Path(temporary.name) / "app.db"
                    journal = Journal(settings.parent / "metadata_cleanup_history")
                    for field in ("tags", "authors", "series", "publishers"):
                        journal.write_rules("library-1", field, [["Science-Fiction", "Science Fiction"]])
                    with patch.object(cps.cli_param, "settings_path", str(settings)), \
                            patch.object(cps, "config", SimpleNamespace(config_use_google_drive=False, get_book_path=lambda: temporary.name)), \
                            patch("cps.metadata_cleanup.metadata_cleanup.acw.protected_tags", return_value=set()):
                        for field in ("tags", "authors", "series", "publishers"):
                            self.assertEqual(map_incoming(field, ["Science-Fiction", "Unrelated"]),
                                             ["Science Fiction", "Unrelated"])
                            self.assertEqual(map_incoming(field, ["Science-Fiction"], ["Science-Fiction"]),
                                             ["Science-Fiction"])
                        book = SimpleNamespace(tags=[], series=[], publishers=[])
                        with patch.object(editbooks, "modify_database_object", return_value=False) as modify:
                            editbooks.edit_book_tags("Science-Fiction", book)
                            self.assertEqual(modify.call_args.args[0], ["Science Fiction"])
                            editbooks.edit_book_series("Science-Fiction", book)
                            self.assertEqual(modify.call_args.args[0], ["Science Fiction"])
                            editbooks.edit_book_publisher("Science-Fiction", book)
                            self.assertEqual(modify.call_args.args[0], ["Science Fiction"])
                        self.assertEqual(editbooks.prepare_authors("Science-Fiction", temporary.name),
                                         ["Science Fiction"])
