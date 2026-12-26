"""Runtime contract tests for the metadata cleanup web pages.

What: Checks the cleanup feature the way it runs in ACW: the database
      query for visible metadata and the admin pages (auth, CSRF,
      previews, merge history, mass assignment).
When: Runs inside an ACW virtual environment with SQLAlchemy, Flask,
      Babel and WTF-Forms installed; without them the affected tests
      are skipped. One test also needs Node.js.
How:  SessionTest builds a small SQLite database and checks the query
      for visible metadata. RouteTest builds a real Flask app, loads
      the actual routes and templates, and replaces only the Calibre
      database and the permission checks with fakes.
Where: The code under test lives in misc/autocaliweb/metadata_tools;
       the pages are served under /admin/metadata-cleanup and
       /admin/mass-assign-series.
"""
import importlib.util
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from metadata_tools.shared.acw import book_visibility, read_visible_session
from metadata_tools.shared.values import Value

try:
    import sqlalchemy as sa
    from sqlalchemy.orm import declarative_base, sessionmaker
except ImportError:
    sa = None

try:
    from flask import Flask, Blueprint, abort, render_template, request
    from flask_babel import Babel
    from flask_wtf.csrf import CSRFProtect
    from jinja2 import DictLoader, ChoiceLoader, FileSystemLoader
    from functools import wraps
except ImportError:
    Flask = None


@unittest.skipIf(sa is None, "SQLAlchemy not installed (run in ACW venv)")
class SessionTest(unittest.TestCase):
    # What: Checks the SQL query that reads the visible metadata
    #      values from the Calibre database.
    def test_visible_library_query_all_fields(self):
    # What: read_visible_session returns only values that belong to
    #      at least one visible book, for all four metadata fields.
        base = declarative_base()
        class Books(base):
            __tablename__ = "books"
            id = sa.Column(sa.Integer, primary_key=True)
            title = sa.Column(sa.String)
        models = SimpleNamespace(Books=Books)
        for field, key in [("tags", "tag"), ("authors", "author"),
                           ("series", "series"), ("publishers", "publisher")]:
            model = type(field.capitalize(), (base,), {
                "__tablename__": field,
                "id": sa.Column(sa.Integer, primary_key=True),
                "name": sa.Column(sa.String),
            })
            setattr(models, field.capitalize(), model)
            link = sa.Table("books_" + field + "_link", base.metadata,
                            sa.Column("book", sa.Integer, sa.ForeignKey("books.id"), primary_key=True),
                            sa.Column(key, sa.Integer, sa.ForeignKey(field + ".id"), primary_key=True))
            setattr(models, link.name, link)
        engine = sa.create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        base.metadata.create_all(engine)
        session = sessionmaker(bind=engine)()
        self.addCleanup(session.close)
        session.add_all([Books(id=1, title="Visible"), Books(id=2, title="Restricted")])
        for field in ("tags", "authors", "series", "publishers"):
            model = getattr(models, field.capitalize())
            session.add_all([model(id=1, name="Both"), model(id=2, name="Private"),
                             model(id=3, name="Orphan")])
            session.flush()
            link = getattr(models, "books_" + field + "_link")
            key = list(link.c.keys())[1]
            session.execute(link.insert(), [{"book": 1, key: 1}, {"book": 2, key: 1},
                                            {"book": 2, key: 2}])
        session.commit()
        session.execute(sa.text("PRAGMA query_only=ON"))

        def filters(*, allow_show_archived):
            self.assertTrue(allow_show_archived)
            return Books.id == 1

        calibre = SimpleNamespace(session=session, common_filters=filters)
        self.assertEqual(book_visibility(calibre, models), ({1, 2}, {1}))
        for field in ("tags", "authors", "series", "publishers"):
            with self.subTest(field=field):
                self.assertEqual(read_visible_session(field, calibre, models),
                                 ((Value(1, "Both", (1,)),), {1: "Visible"}))


@unittest.skipIf(Flask is None, "Flask/Babel/WTF not installed (run in ACW venv)")
class RouteTest(unittest.TestCase):
    # What: Suite for the admin web pages: it builds a real Flask
    #      app around the actual cleanup routes and checks what a
    #      browser would see (status codes, HTML, redirects).
    def setUp(self):
        # How: Build a real Flask app with Babel and CSRF
        #      protection, isolated templates, a fake "test_cps"
        #      package in place of Calibre-Web, then load the
        #      actual cleanup routes from metadata_tools and patch
        #      only the data access (session, proposals, history,
        #      rules).
        app = Flask(__name__)
        app.config["SECRET_KEY"] = "unit-test-secret"
        app.config["TESTING"] = True
        Babel(app)
        CSRFProtect(app)
        import os
        base = DictLoader({
            "layout.html": ('{% from "modal_dialogs.html" import delete_confirm_modal %}'
                            '<body class="{{ page }} {{ bodyClass }}">{% block body %}{% endblock %}'
                            '{% block modal %}{% endblock %}{% block js %}{% endblock %}</body>'),
            "modal_dialogs.html": '{% macro delete_confirm_modal() %}<div id="GeneralDeleteModal"></div>{% endmacro %}',
        })
        loaders = [base]
        if os.environ.get("ACW_TEST_SOURCE"):
            # Keep the isolated layout but use the actual ACW confirmation macro.
            base.mapping.pop("modal_dialogs.html")
            loaders.append(FileSystemLoader(Path(os.environ["ACW_TEST_SOURCE"]) / "cps/templates"))
        app.jinja_loader = ChoiceLoader([*loaders, app.jinja_loader])
        web = Blueprint("web", __name__)
        web.add_url_rule("/book/<int:book_id>", "show_book", lambda book_id: str(book_id))
        app.register_blueprint(web)
        self.app = app

        def require(role, status):
            def decorator(fn):
                @wraps(fn)
                def view(*a, **kw):
                    if request.headers.get("X-Test-Role") not in role:
                        abort(status)
                    return fn(*a, **kw)
                return view
            return decorator

        # Substitute only ACW-specific dependencies; real Flask routes,
        # template rendering, form parsing and CSRF protection are exercised.
        root = Path(__file__).resolve().parents[1] / "metadata_tools"
        parent = ModuleType("test_cps")
        parent.__path__ = []
        parent.calibre_db = SimpleNamespace(session=Mock())
        parent.db = object()
        parent.config = object()
        modules = {
            "test_cps": parent,
            "test_cps.admin": SimpleNamespace(admin_required=require(("admin",), 403)),
            "test_cps.usermanagement": SimpleNamespace(user_login_required=require(("admin", "user"), 401)),
            "test_cps.render_template": SimpleNamespace(render_title_template=render_template),
        }
        ctx = patch.dict(sys.modules, modules)
        ctx.start()
        self.addCleanup(ctx.stop)
        spec = importlib.util.spec_from_file_location(
            "test_cps.metadata_cleanup", root / "__init__.py",
            submodule_search_locations=[str(root)])
        package = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = package
        spec.loader.exec_module(package)
        from test_cps.metadata_cleanup.metadata_cleanup import routes
        self.routes = routes
        values = (Value(1, "Sci-Fi", (1,)), Value(2, "Sci Fi", (2,)))
        ctx = patch.object(routes, "read_visible_session",
                           return_value=(values, {1: "First", 2: "<Second>"}))
        ctx.start()
        self.addCleanup(ctx.stop)
        for name, result in [("_proposal", None), ("_history", []), ("_rules", [])]:
            ctx = patch.object(routes, name, return_value=result)
            ctx.start()
            self.addCleanup(ctx.stop)
        # ACW imports the original entry points from its pinned patch.
        from test_cps.metadata_cleanup.routes import metadata_cleanup
        from test_cps.metadata_cleanup.merge import apply_ingest_rules
        from test_cps.metadata_cleanup.acw import map_incoming
        self.assertIs(metadata_cleanup, routes.metadata_cleanup)
        self.assertTrue(callable(apply_ingest_rules))
        self.assertTrue(callable(map_incoming))
        app.register_blueprint(metadata_cleanup)
        self.client = app.test_client()
        self.url = "/admin/metadata-cleanup"
        self.admin = {"X-Test-Role": "admin"}

    # What: The cleanup page is closed: no role gives 401, a normal user 403.
    def test_role_checks(self):
        self.assertEqual(self.client.get(self.url).status_code, 401)
        self.assertEqual(self.client.get(self.url, headers={"X-Test-Role": "user"}).status_code, 403)

    # What: The admin page keeps the native Calibre-Web look: theme classes,
    #      headings, buttons, and the disabled state of the batch
    #      buttons when nothing is saved.
    def test_native_admin_layout(self):
        # The theme styles direct children of the admin grid differently from
        # bare headings and paragraphs in the main content column.
        with patch.object(self.routes, "read_visible_session",
                          return_value=((), {})):
            page = self.client.get(self.url, headers=self.admin)
        self.assertEqual(page.status_code, 200)
        self.assertRegex(page.data, rb'<body class="metadata_cleanup admin">\s*<div class="container-fluid">\s*<div class="row">\s*<div class="col">\s*<h2>Metadata Cleanup</h2>')
        self.assertRegex(page.data, rb'<div class="row">\s*<div class="col">\s*<h2>Incoming metadata mappings - Tags</h2>')
        self.assertIn(b"No spelling variants found.", page.data)
        self.assertIn(b"LIKE: % matches", page.data)
        self.assertIn(b'class="btn btn-default" type="submit" name="action" value="analyze">Analyze', page.data)
        self.assertRegex(page.data, rb'aria-label="Automatic analysis" style="display:flex;[^"]*">[\s\S]*?id="cleanup-field"[\s\S]*?name="typos"[\s\S]*?value="analyze">Analyze</button>\s*</div>\s*<div role="group" aria-label="Manual search" style="display:flex;[^"]*">[\s\S]*?id="cleanup-mode"[\s\S]*?id="cleanup-query"[\s\S]*?value="search">Search</button>')
        self.assertNotIn(b"Merge history", page.data)
        for action in (b"Merge Existing Metadata", b"Save Mappings Only", b"Batch Merge Selected", b"Apply Saved Mappings"):
            self.assertEqual(page.data.count(b"<li><strong>" + action + b":</strong>"), 1)
        self.assertIn(b'value="preview_rules" disabled>Apply Saved Mappings</button>', page.data)
        self.assertIn(b'value="preview_selected" disabled>Batch Merge Selected</button>', page.data)
        self.assertIn(b"Saved mappings for Tags: 0", page.data)

    # What: A merge preview needs a CSRF token, HTML is escaped, and invalid
    #      sources (unknown id, the target itself) are rejected.
    def test_preview_and_csrf(self):
        import re
        page = self.client.get(self.url, headers=self.admin)
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.headers["Cache-Control"], "no-store")
        token = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
        data = {"field": "tags", "target": "1", "sources": "2"}
        self.assertEqual(self.client.post(self.url, headers=self.admin, data=data).status_code, 400)

        data["csrf_token"] = token
        preview = self.client.post(self.url, headers=self.admin, data=data)
        self.assertEqual(preview.status_code, 200)
        self.assertIn(b"&lt;Second&gt;", preview.data)
        self.assertNotIn(b"<Second>", preview.data)
        data["sources"] = "99"
        self.assertEqual(self.client.post(self.url, headers=self.admin, data=data).status_code, 400)
        data["sources"] = data["target"]
        self.assertEqual(self.client.post(self.url, headers=self.admin, data=data).status_code, 400)

    # What: The candidate panel uses the native theme markup: panels, table
    #      headers, aria labels and the merge and save buttons.
    def test_candidate_panel_matches_native_theme_selector(self):
        page = self.client.get(self.url, headers=self.admin)
        self.assertEqual(page.status_code, 200)
        self.assertRegex(
            page.data,
            rb'<section class="panel panel-default">\s*'
            rb'<div class="panel-heading">\s*<h4 class="panel-title">Separators</h4>\s*</div>\s*'
            rb'<div class="panel-collapse">\s*<div class="panel-body">\s*<form',
        )
        self.assertIn(b'<th>Replace</th><th>Keep</th>', page.data)
        self.assertIn(b'aria-label="Replace: Sci-Fi"', page.data)
        self.assertIn(b'aria-label="Keep: Sci-Fi"', page.data)
        self.assertIn(b'<label>With <input class="form-control" name="target"', page.data)
        self.assertIn(b'data-cleanup-group>', page.data)
        self.assertIn(b'type="submit" class="btn btn-default">Merge Existing Metadata</button>', page.data)
        self.assertIn(b'value="remember_group">Save Mappings Only</button>', page.data)

    # What: For the authors field the panel is titled "Author Order".
    def test_author_order_heading(self):
        values = (Value(1, "Jason Dark", (1,)), Value(2, "Dark| Jason", (2,)))
        with patch.object(self.routes, "read_visible_session",
                          return_value=(values, {1: "First", 2: "Second"})):
            page = self.client.get(self.url + "?field=authors", headers=self.admin)
        self.assertIn(b'<h4 class="panel-title">Author Order</h4>', page.data)

    # What: The inline script for selecting candidates runs correctly in
    #      Node.js: checkboxes, disable logic, the batch payload
    #      and the delete confirmation.
    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_candidate_selection(self):
        page = self.client.get(self.url, headers=self.admin)
        script = re.search(rb'<script>(.*?)</script>', page.data, re.S).group(1).decode()
        # Exercise the actual inline script with two independent form fixtures.
        setup = """
const assert = require('node:assert/strict');
function group() {
  const sources = ['1', '2', '3'].map(value => ({value, checked: false, disabled: false}));
  const buttons = [{}, {}];
  const keep = {value: "", addEventListener(event, callback) { this.input = callback; }};
  return {
    sources, buttons, keep, target: null,
    querySelectorAll(selector) {
      return selector === 'input[name="sources"]' ? sources : buttons;
    },
    querySelector(selector) { return selector === 'input[name="keep"]' ? keep : this.target; },
    addEventListener(event, callback) { this.change = callback; }
  };
}
const first = group(), second = group();
const payload = {}, batchButton = {}, count = {};
const batchForm = {querySelector: selector => selector === 'input[name="selections"]' ? payload : batchButton};
const deleteButton = {addEventListener(event, callback) { this.click = callback; }};
const deleteForm = {dataset: {cleanupDelete: ""}, querySelector: () => deleteButton, submit() { this.submitted = true; }};
const headerClasses = new Set(['modal-header', 'bg-danger', 'text-center']);
const confirmClasses = new Set(['btn', 'btn-danger']);
const modal = {querySelector: selector => selector === '.modal-header'
  ? {classList: {remove: name => headerClasses.delete(name)}}
  : {classList: {add: name => confirmClasses.add(name)}}};
let confirmAction;
function confirmDialog(id, dialog, data, yesFn, noFn, text) {
  assert.equal(dialog, 'GeneralDeleteModal');
  assert.match(text.main, /Undo will no longer be available/);
  confirmAction = () => yesFn(data);
}
const document = {
  querySelectorAll: selector => selector === 'form[data-cleanup-group]' ? [first, second] : [deleteForm],
  getElementById: id => id === 'cleanup-selected-batch' ? batchForm : id === 'GeneralDeleteModal' ? modal : count
};
const window = {addEventListener() {}};
"""
        checks = """
assert(batchButton.disabled && count.textContent === 0);
assert(first.buttons.every(b => b.disabled));
assert(first.sources.every(s => !s.checked && !s.disabled));
first.sources[0].checked = first.sources[1].checked = true;
first.change();
assert(first.buttons.every(b => b.disabled));
first.target = {value: '1', dataset: {name: 'First'}};
first.change();
assert(first.sources[0].disabled && !first.sources[0].checked);
assert(first.sources[1].checked);
assert(first.buttons.every(b => !b.disabled));
first.target = {value: '2', dataset: {name: 'Second'}};
first.change();
assert(!first.sources[0].disabled && !first.sources[0].checked);
assert(first.sources[1].disabled && !first.sources[1].checked);
assert(first.buttons.every(b => b.disabled));
first.sources[0].checked = first.sources[2].checked = true;
first.change();
assert(first.buttons.every(b => !b.disabled));
assert(second.buttons.every(b => b.disabled));
assert(second.sources.every(s => !s.checked && !s.disabled));
assert(batchButton.disabled && count.textContent === 1);
second.target = {value: '1', dataset: {name: 'First'}};
second.sources[2].checked = true;
second.change();
assert(!batchButton.disabled && count.textContent === 2);
assert.deepEqual(JSON.parse(payload.value), [
  {group: 0, target: '2', sources: ['1', '3'], keep: 'Second'},
  {group: 1, target: '1', sources: ['3'], keep: 'First'}
]);
second.sources[2].checked = false;
second.change();
assert(batchButton.disabled && count.textContent === 1);
assert(second.buttons.every(b => b.disabled));
second.keep.value = 'Corrected';
second.keep.input();
assert(second.buttons.every(b => !b.disabled));
assert(!batchButton.disabled);
assert.deepEqual(JSON.parse(payload.value)[1], {group: 1, target: '1', sources: [], keep: 'Corrected'});
second.keep.value = '';
second.keep.input();
assert(second.buttons.every(b => b.disabled));
deleteButton.click();
assert(!headerClasses.has('bg-danger'));
assert(confirmClasses.has('btn-default') && confirmClasses.has('btn-danger'));
assert(!deleteForm.submitted);
confirmAction();
assert(deleteForm.submitted);
"""
        result = subprocess.run(["node", "-"], input=setup + script + checks,
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    # What: A merge that cannot be undone asks for a clear confirmation
    #      instead of the normal preview.
    def test_one_way_merge_confirmation(self):
        import re
        page = self.client.get(self.url, headers=self.admin)
        csrf = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
        with patch.object(self.routes, "_proposal", return_value={"id": "test", "plan": {"undoable": False}}):
            page = self.client.post(self.url, headers=self.admin, data={
                "csrf_token": csrf, "field": "authors", "typos": "1", "target": "1", "sources": "2"})
        self.assertIn(b"Confirm Merge Without Undo", page.data)
        self.assertIn(b'action="/admin/metadata-cleanup/apply?field=authors&amp;typos=1"', page.data)
        self.assertIn(b'name="remember" value="1">', page.data)
        self.assertNotIn(b'name="remember" value="1" checked', page.data)
        self.assertIn(b'<p role="alert"><strong><span class="glyphicon glyphicon-warning-sign"', page.data)
        self.assertNotIn(b'class="alert alert-warning"', page.data)

    # What: Saved rules enable the "Apply Saved Mappings" button, and the
    #      batch preview shows a confirmable plan that is recorded
    #      in the journal.
    def test_saved_mappings_batch_preview(self):
        import re
        with patch.object(self.routes, "_rules", return_value=[("Sci-Fi", "Science Fiction")]):
            page = self.client.get(self.url, headers=self.admin)
        self.assertIn(b'value="preview_rules">Apply Saved Mappings</button>', page.data)
        self.assertIn(b"Saved mappings for Tags: 1", page.data)
        self.assertEqual(page.data.count(b'value="preview_rules"'), 1)
        self.assertLess(page.data.index(b'value="preview_rules"'), page.data.index(b'data-cleanup-group'))
        csrf = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
        batch = {"books": {"1": {"old_names": ["Sci-Fi"], "new_names": ["Science Fiction"]},
                           "2": {"old_names": ["Sci Fi"], "new_names": ["Science Fiction"]}},
                 "groups": {"Science Fiction": [1, 2]}, "undoable": True}
        with patch.object(self.routes, "_journal") as journal, \
                patch.object(self.routes, "_actor", return_value="1"), \
                patch.object(self.routes, "_protected", return_value=set()), \
                patch.object(self.routes, "plan_saved_rules", return_value=batch):
            journal.return_value.propose.return_value = {"id": "batch"}
            page = self.client.post(self.url, headers=self.admin, data={
                "csrf_token": csrf, "field": "tags", "typos": "1", "action": "preview_rules"})
            self.assertEqual(page.status_code, 200)
            self.assertIn(b"Batch Merge Preview", page.data)
            self.assertIn(b">Confirm Batch Merge</button>", page.data)
            self.assertIn(b'action="/admin/metadata-cleanup/apply?field=tags&amp;typos=1"', page.data)
            self.assertIn(b"Science Fiction", page.data)
            self.assertIn(b' name="record_id" value="batch"', page.data)
            journal.return_value.propose.assert_called_once_with(batch, "1")

    # What: "Batch Merge Selected" plans only from the marked checkboxes,
    #      not from saved rules, and needs at least two groups.
    def test_selected_batch_preview_independent_of_rules(self):
        values = (Value(1, "Sci-Fi", (1,)), Value(2, "Sci Fi", (2,)),
                  Value(3, "Crime-Fiction", (3,)), Value(4, "Crime Fiction", (4,)))
        books = {i: f"Book {i}" for i in range(1, 5)}
        batch = {"books": {"2": {"old_names": ["Sci Fi"], "new_names": ["Sci-Fi"]},
                           "4": {"old_names": ["Crime Fiction"], "new_names": ["Crime-Fiction"]}},
                 "groups": {"Sci-Fi": [1, 2], "Crime-Fiction": [3, 4]}, "undoable": True}
        with patch.object(self.routes, "read_visible_session", return_value=(values, books)), \
                patch.object(self.routes, "_journal") as journal, \
                patch.object(self.routes, "_actor", return_value="1"), \
                patch.object(self.routes, "_protected", return_value=set()), \
                patch.object(self.routes, "plan_selected_batch", return_value=batch) as planner, \
                patch.object(self.routes, "plan_saved_rules") as saved:
            page = self.client.get(self.url, headers=self.admin)
            csrf = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
            result = self.routes.scan("tags", values)
            selections = []
            for group, candidate in enumerate(result.groups):
                ids = sorted(value.id for value in candidate.values)
                selections.append({"group": group, "target": str(ids[0]), "sources": [str(ids[1])]})
            journal.return_value.propose.return_value = {"id": "selected"}
            data = {"csrf_token": csrf, "field": "tags", "action": "preview_selected",
                    "selections": json.dumps(selections)}
            page = self.client.post(self.url, headers=self.admin, data=data)
            self.assertIn(b"Batch Merge Preview", page.data)
            self.assertIn(b'name="exclude" value="2"', page.data)
            self.assertIn(b'name="record_id" value="selected"', page.data)
            planner.assert_called_once_with("tags", [(int(s["target"]), list(map(int, s["sources"])))
                                                     for s in selections],
                                            self.routes.calibre_db, self.routes.db, set())
            saved.assert_not_called()
            journal.return_value.propose.assert_called_once_with(batch, "1")
            journal.return_value.write_rules.assert_not_called()
            planner.reset_mock()
            data["selections"] = json.dumps(selections[:1])
            page = self.client.post(self.url, headers=self.admin, data=data)
            self.assertIn(b"Select at least two candidate groups", page.data)
            planner.assert_not_called()

    # What: Analyze always shows the automatic groups, while search counts
    #      matches over all visible values in every mode.
    def test_analyze_and_search_are_independent(self):
        values = (Value(1, "Jason Dark", (1,)), Value(2, "Dark| Jason", (2,)),
                  Value(3, "J. Dark", (3,)), Value(4, "Jasn Dark", (4,)),
                  Value(5, "Max Mustermann", (5,)), Value(6, "M. Mustermann", (6,)),
                  Value(7, "Mustermann| Max", (7,)), Value(8, "Alice Writer", (8,)))
        books = {v.id: str(v.id) for v in values}
        with patch.object(self.routes, "read_visible_session", return_value=(values, books)):
            base = {"field": "authors", "typos": "1"}
            automatic = self.routes.scan("authors", values, True)
            self.assertGreater(automatic.total_groups, 2)
            # Selecting Analyze restores the automatic scan even if a manual query is present.
            page = self.client.get(self.url, headers=self.admin, query_string=dict(
                base, mode="contains", query="Dark", action="analyze"))
            self.assertIn(f"Candidate groups: {automatic.total_groups}".encode(), page.data)
            # Search uses the complete visible metadata list, not the automatic groups.
            for mode, query, count in (("contains", "Dark", 4), ("contains", "Alice", 1),
                                       ("auto", "Dark", 4), ("auto", "%Dark%", 4),
                                       ("exact", "Jason Dark", 1), ("like", "%Dark%", 4)):
                with self.subTest(mode=mode, query=query):
                    page = self.client.get(self.url, headers=self.admin, query_string=dict(
                        base, mode=mode, query=query, action="search"))
                    self.assertEqual(page.status_code, 200)
                    self.assertIn(f"Search matches: {count}".encode(), page.data)
                    self.assertIn(b'name="typos" value="1" checked', page.data)
            page = self.client.get(self.url, headers=self.admin, query_string=dict(
                base, mode="contains", query="Dark", action="search"))
            self.assertIn(b'name="action" value="search">Search', page.data)
            self.assertIn(b'name="action" value="analyze">Analyze', page.data)

    # What: The Reset link clears field, typo mode, search mode and query
    #      back to the start state.
    def test_reset_restores_initial_state(self):
        page = self.client.get(self.url, headers=self.admin, query_string={
            "field": "publishers", "typos": "1", "mode": "like", "query": "%Sci%"})
        self.assertIn(b'value="publishers" selected', page.data)
        self.assertIn(b'name="typos" value="1" checked', page.data)
        self.assertIn(b'value="like" selected', page.data)
        reset = re.search(rb'<a class="btn btn-danger" href="([^"]+)">Reset</a>', page.data)
        self.assertEqual(reset.group(1).decode(), self.url)
        self.assertGreater(reset.start(), page.data.index(b'</form>', page.data.index(b'<form method="get"')))
        page = self.client.get(reset.group(1).decode(), headers=self.admin)
        self.assertIn(b'value="tags" selected', page.data)
        self.assertNotIn(b'name="typos" value="1" checked', page.data)
        self.assertIn(b'value="contains" selected', page.data)
        self.assertRegex(page.data, rb'id="cleanup-query"[^>]*></textarea>')
        self.assertIn(b"Candidate groups:", page.data)
        self.assertNotIn(b"Search matches:", page.data)

    # What: A manual search shows its matches, a merge preview keeps the
    #      search in the links, and applying returns to the same
    #      search.
    def test_manual_search_preview_and_redirect(self):
        values = (Value(1, "Jason Dark", (1,)), Value(2, "Dark| Jason", (2,)),
                  Value(3, "Unrelated Author", (3,)))
        books = {1: "First", 2: "Second", 3: "Other"}
        with patch.object(self.routes, "read_visible_session", return_value=(values, books)), \
                patch.object(self.routes, "_proposal", return_value={"id": "test", "plan": {"undoable": True}}):
            query = {"field": "authors", "mode": "like", "query": "%dark%"}
            page = self.client.get(self.url, headers=self.admin, query_string=query)
            self.assertEqual(page.status_code, 200)
            self.assertIn(b"Search matches: 2", page.data)
            self.assertIn(b"Search Results", page.data)
            self.assertIn(b"Dark, Jason", page.data)
            self.assertNotIn(b"Unrelated Author", page.data)
            self.assertIn(b'value="like" selected', page.data)
            self.assertIn(b'name="query" value="%dark%"', page.data)
            csrf = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
            page = self.client.post(self.url, headers=self.admin, data=dict(
                query, csrf_token=csrf, target="1", sources="2"))
            self.assertIn(b"Merge Preview", page.data)
            self.assertIn(b"mode=like&amp;query=%25dark%25", page.data)
            with patch.object(self.routes, "run_operation", return_value=""), \
                    patch.object(self.routes, "_actor", return_value="1"), \
                    patch.object(self.routes, "_journal"), \
                    patch.object(self.routes, "_protected", return_value=set()):
                response = self.client.post(self.url + "/apply", headers=self.admin,
                                            query_string=query,
                                            data={"csrf_token": csrf, "record_id": "test"})
                self.assertEqual(response.status_code, 302)
                self.assertIn("mode=like&query=%25dark%25", response.location)
            self.assertIn(b"LIKE: % matches", page.data)
            page = self.client.get(self.url, headers=self.admin, query_string=dict(query, query="%nothing%"))
            self.assertIn(b"No matching metadata values", page.data)

    # What: "Save Mappings Only" stores the group as a rule and performs
    #      no merge.
    def test_save_candidate_without_merging(self):
        import re
        import tempfile
        from metadata_tools.metadata_cleanup.journal import Journal
        page = self.client.get(self.url, headers=self.admin)
        csrf = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(tmp)
            with patch.object(self.routes, "_journal", return_value=journal), \
                    patch.object(self.routes, "library_id", return_value="lib"), \
                    patch.object(self.routes, "_protected", return_value=set()), \
                    patch.object(self.routes, "plan_merge"), \
                    patch.object(self.routes, "run_operation") as run:
                result = self.client.post(self.url + "/rules", headers=self.admin, data={
                    "csrf_token": csrf, "field": "tags", "target": "1", "sources": "2",
                    "action": "remember_group"})
                self.assertEqual(result.status_code, 302)
                self.assertEqual(journal.read_rules("lib")["tags"], [["Sci Fi", "Sci-Fi"]])
                run.assert_not_called()

    # What: A custom keep value gives a preview without exclusions, and the
    #      same group can be stored as a rule without merging.
    def test_custom_keep_preview_and_mapping_only(self):
        from metadata_tools.metadata_cleanup.journal import Journal
        page = self.client.get(self.url, headers=self.admin)
        csrf = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
        batch = {"books": {"1": {"old_names": ["Sci-Fi"], "new_names": ["Science Fiction"]}},
                 "groups": {"Science Fiction": [1]}, "undoable": True, "field": "tags"}
        with patch.object(self.routes, "plan_selected_batch", return_value=batch) as planner, \
                patch.object(self.routes, "_journal") as journal, \
                patch.object(self.routes, "_actor", return_value="1"), \
                patch.object(self.routes, "_protected", return_value=set()):
            journal.return_value.propose.return_value = {"id": "custom"}
            data = {"csrf_token": csrf, "field": "tags", "target": "1", "keep": "Science Fiction"}
            page = self.client.post(self.url, headers=self.admin, data=data)
            self.assertEqual(page.status_code, 200)
            self.assertEqual(planner.call_args.args[1], [(1, [], "Science Fiction")])
            self.assertIn(b"Merge Preview", page.data)
            self.assertIn(b'name="remember"', page.data)
            self.assertNotIn(b'name="exclude"', page.data)
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(tmp)
            with patch.object(self.routes, "_journal", return_value=journal), \
                    patch.object(self.routes, "library_id", return_value="lib"), \
                    patch.object(self.routes, "_protected", return_value=set()), \
                    patch.object(self.routes, "plan_selected_batch", return_value=batch), \
                    patch.object(self.routes, "run_operation") as run:
                result = self.client.post(self.url + "/rules", headers=self.admin,
                                          data=dict(data, action="remember_group", sources="2"))
                self.assertEqual(result.status_code, 302)
                self.assertCountEqual(journal.read_rules("lib")["tags"],
                                      [["Sci-Fi", "Science Fiction"], ["Sci Fi", "Science Fiction"]])
                run.assert_not_called()

    # What: An unknown field is rejected with 400.
    def test_invalid_field(self):
        self.assertEqual(self.client.get(self.url + "?field=invalid", headers=self.admin).status_code, 400)

    # What: Apply and undo only run for admins with a CSRF token, pass the
    #      remember flag and record id, and always redirect back,
    #      even when the operation fails.
    def test_apply_and_undo_require_admin_and_csrf(self):
        import re
        page = self.client.get(self.url, headers=self.admin)
        csrf = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
        with patch.object(self.routes, "_actor", return_value="1"), \
                patch.object(self.routes, "_journal"), \
                patch.object(self.routes, "_protected"), \
                patch.object(self.routes, "run_operation", return_value="") as run:
            for endpoint in ("apply", "undo"):
                url = self.url + "/" + endpoint
                self.assertEqual(self.client.get(url, headers=self.admin).status_code, 405)
                self.assertEqual(self.client.post(url, headers=self.admin).status_code, 400)
                self.assertEqual(self.client.post(url, data={"csrf_token": csrf},
                    headers={"X-Test-Role": "user"}).status_code, 403)
            run.assert_not_called()
            for endpoint in ("apply", "undo"):
                self.assertEqual(self.client.post(self.url + "/" + endpoint, headers=self.admin,
                    data={"csrf_token": csrf, "record_id": "record"}).status_code, 302)
                self.assertEqual(run.call_args.args[:3], (endpoint, "record", "1"))
                if endpoint == "apply":
                    self.assertFalse(run.call_args.kwargs["remember"])
            self.assertEqual(self.client.post(self.url + "/apply", headers=self.admin,
                data={"csrf_token": csrf, "record_id": "record", "remember": "1"}).status_code, 302)
            self.assertTrue(run.call_args.kwargs["remember"])
            for endpoint in ("apply", "undo"):
                url = self.url + "/" + endpoint + "?field=authors&typos=1"
                for failure in (None, ValueError("metadata changed")):
                    run.side_effect = failure
                    result = self.client.post(url, headers=self.admin,
                        data={"csrf_token": csrf, "record_id": "record"})
                    self.assertEqual(result.status_code, 302)
                    self.assertEqual(result.location, self.url + "?field=authors&typos=1")

    # What: The rule editor saves, updates and removes rules, rejects
    #      duplicates and protected values, and needs admin plus
    #      CSRF.
    def test_rule_editor_auth_csrf_and_validation(self):
        import re
        import tempfile
        from metadata_tools.metadata_cleanup.journal import Journal

        page = self.client.get(self.url, headers=self.admin)
        csrf = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
        url = self.url + "/rules"
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(tmp)
            with patch.object(self.routes, "_journal", return_value=journal), \
                    patch.object(self.routes, "library_id", return_value="lib"), \
                    patch.object(self.routes, "_protected", return_value={"Secret"}):
                data = {"field": "tags", "source": "A", "target": "B", "action": "save"}
                self.assertEqual(self.client.post(url, headers=self.admin, data=data).status_code, 400)
                data["csrf_token"] = csrf
                self.assertEqual(self.client.post(url, headers={"X-Test-Role": "user"}, data=data).status_code, 403)
                self.assertEqual(self.client.post(url, headers=self.admin, data=data).status_code, 302)
                self.assertEqual(journal.read_rules("lib")["tags"], [["A", "B"]])
                for source,target in [("a", "C"), ("C", "Secret")]:
                    self.client.post(url, headers=self.admin, data=dict(data, source=source, target=target))
                    self.assertEqual(journal.read_rules("lib")["tags"], [["A", "B"]])
                self.client.post(url, headers=self.admin, data=dict(data, old_source="A", old_target="B", target="C"))
                self.assertEqual(journal.read_rules("lib")["tags"], [["A", "C"]])
                self.client.post(url, headers=self.admin, data=dict(data, old_source="A", old_target="B", action="remove"))
                self.assertEqual(journal.read_rules("lib")["tags"], [["A", "C"]])
                self.client.post(url, headers=self.admin, data=dict(data, old_source="A", old_target="C", action="remove"))
                self.assertEqual(journal.read_rules("lib")["tags"], [])

    # What: Deleting a history record needs POST, admin and CSRF, and only
    #      works when the actor can see all affected books.
    def test_delete_history_post_and_access(self):
        import tempfile
        from metadata_tools.metadata_cleanup.journal import Journal
        page = self.client.get(self.url, headers=self.admin)
        csrf = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(tmp)
            record = journal.propose({"library": "lib", "books": {"1": {}}, "target_books": [2]}, "1")
            record["state"] = "applied"
            journal.write(record)
            journal.write_rules("lib", "tags", [["A", "B"]])
            url = self.url + "/history/delete?field=authors&typos=1"
            with patch.object(self.routes, "_journal", return_value=journal), \
                    patch.object(self.routes, "_actor", return_value="1"), \
                    patch.object(self.routes, "library_id", return_value="lib"), \
                    patch.object(self.routes, "book_visibility", return_value=({1, 2}, {1})) as visibility, \
                    patch.object(self.routes, "run_operation") as run:
                data = {"record_id": record["id"]}
                self.assertEqual(self.client.get(url, headers=self.admin).status_code, 405)
                self.assertEqual(self.client.post(url, headers=self.admin, data=data).status_code, 400)
                data["csrf_token"] = csrf
                self.assertEqual(self.client.post(url, headers={"X-Test-Role": "user"}, data=data).status_code, 403)
                self.assertEqual(self.client.post(url, headers=self.admin, data=data).status_code, 302)
                self.assertEqual(journal.read(record["id"]), record)
                visibility.return_value = ({1, 2}, {1, 2})
                result = self.client.post(url, headers=self.admin, data=data)
                self.assertEqual(result.status_code, 302)
                self.assertEqual(result.location, self.url + "?field=authors&typos=1")
                with self.assertRaises(FileNotFoundError):
                    journal.read(record["id"])
                self.assertEqual(journal.read_rules("lib")["tags"], [["A", "B"]])
                run.assert_not_called()

    # What: Clearing history removes only applied records, keeps pending
    #      ones, and works the same way on both admin pages.
    def test_clear_history_post_and_access_for_both_blueprints(self):
        import tempfile
        from metadata_tools.metadata_cleanup.journal import Journal
        from test_cps.metadata_cleanup.mass_assign_series import routes as assignments
        from test_cps.metadata_cleanup.mass_assign_series.journal import AssignmentJournal

        self.app.register_blueprint(assignments.mass_assign_series)
        page = self.client.get(self.url, headers=self.admin)
        csrf = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for routes, journal, url in (
                    (self.routes, Journal(root / "metadata_cleanup_history"), self.url),
                    (assignments, AssignmentJournal(root), "/admin/mass-assign-series")):
                with self.subTest(url=url):
                    record = journal.propose({"library": "lib", "books": {"1": {}}}, "1")
                    record["state"] = "applied"
                    journal.write(record)
                    pending = journal.propose({"library": "lib", "books": {"2": {}}}, "1")
                    target = url + "/history/clear"
                    with patch.object(routes, "_journal", return_value=journal), \
                            patch.object(routes, "_actor", return_value="1"), \
                            patch.object(routes, "library_id", return_value="lib"), \
                            patch.object(routes, "book_visibility", return_value=({1, 2}, {1, 2})):
                        self.assertEqual(self.client.get(target, headers=self.admin).status_code, 405)
                        self.assertEqual(self.client.post(target, headers=self.admin).status_code, 400)
                        data = {"csrf_token": csrf}
                        self.assertEqual(self.client.post(target, data=data,
                                                         headers={"X-Test-Role": "user"}).status_code, 403)
                        self.assertEqual(journal.read(record["id"]), record)
                        response = self.client.post(target, headers=self.admin, data=data)
                        self.assertEqual(response.status_code, 302)
                        with self.assertRaises(FileNotFoundError):
                            journal.read(record["id"])
                        self.assertEqual(journal.read(pending["id"]), pending)

    # What: Batch history entries escape HTML and show both the previewed
    #      and the actual values after a partial failure.
    def test_batch_history_shows_reviewed_and_actual_values(self):
        record = {"id": "test", "created": "2026-01-01", "state": "partial",
                  "plan": {"field": "tags", "groups": {"Target": [1]},
                           "books": {"2": {"old_names": ["<Source>"], "new_names": ["Target"]}}},
                  "results": {"2": {"state": "changed before failure", "actual": ["Other"]}}}
        with patch.object(self.routes, "_history", return_value=[record]):
            page = self.client.get(self.url, headers=self.admin)
        self.assertIn(b"&lt;Second&gt;", page.data)
        self.assertIn(b"&lt;Source&gt;", page.data)
        self.assertIn(b"After (preview): Target", page.data)
        self.assertIn(b"Actual: Other", page.data)

    # What: The history section offers undo and, for applied records, the
    #      delete and clear buttons with CSRF-safe forms.
    def test_history_template(self):
        record = {"id": "test", "created": "2026-01-01", "state": "applied",
                  "plan": {"field": "tags", "target": 1, "entities": {"1": {"name": "Sci-Fi"}},
                           "books": {"1": {}}}}
        with patch.object(self.routes, "_history", return_value=[record]):
            page = self.client.get(self.url + "?field=authors&typos=1", headers=self.admin)
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Merge history", page.data)
        self.assertIn(b' name="record_id" value="test"', page.data)
        self.assertIn(b'action="/admin/metadata-cleanup/undo?field=authors&amp;typos=1"', page.data)
        self.assertIn(b'class="btn btn-default" type="submit">Undo</button>', page.data)
        self.assertIn(b'action="/admin/metadata-cleanup/history/delete?field=authors&amp;typos=1"', page.data)
        self.assertIn(b'id="GeneralDeleteModal"', page.data)
        self.assertIn(b'action="/admin/metadata-cleanup/history/clear?field=authors&amp;typos=1"', page.data)
        self.assertIn(b'class="btn btn-default btn-danger" type="button">Clear History</button>', page.data)
        self.assertIn(b'class="btn btn-default btn-danger" type="button">Delete</button>', page.data)
        record["state"] = "incomplete"
        with patch.object(self.routes, "_history", return_value=[record]):
            page = self.client.get(self.url, headers=self.admin)
        self.assertNotIn(b'action="/admin/metadata-cleanup/history/delete', page.data)

    # What: The mass assignment page: role checks, escaping, the preview
    #      flow with the back button, CSRF on preview and apply,
    #      and the form states in empty mode.
    def test_assignment_admin_search_preview_and_csrf(self):
        from test_cps.metadata_cleanup.mass_assign_series import routes
        from test_cps.metadata_cleanup.mass_assign_series.assignment import BookRow, SearchGroup
        self.app.register_blueprint(routes.mass_assign_series)
        url = "/admin/mass-assign-series"
        params = dict(field="authors", mode="contains", query="Author",
                      title_mode="like", title_query="Book%", metadata_filter="1", title_filter="1")
        groups = (SearchGroup("Author", (1, 2)), SearchGroup("Other", (2,)))
        rows = (BookRow(1, "Book A", ("Author",), ("Old",), 42),
                BookRow(2, "<Book B>", ("Author", "Other"), ("SF",), 2.5))
        proposal = {"id": "test", "plan": {"target": "SF", "mode": "replace", "books": {
            "1": {"old_names": ["Old"], "new_names": ["SF"], "series_index": 42}}}}
        with patch.object(routes, "_read", return_value=(groups, {1: "Book A", 2: "<Book B>"}, ["Old", "SF"], rows)), \
                patch.object(routes, "_history", return_value=[]), \
                patch.object(routes, "_plan", return_value=proposal) as plan:
            self.assertEqual(self.client.get(url).status_code, 401)
            self.assertEqual(self.client.get(url, headers={"X-Test-Role": "user"}).status_code, 403)
            page = self.client.get(url, query_string=params, headers=self.admin)
            self.assertEqual(page.status_code, 200)
            self.assertEqual(page.headers["Cache-Control"], "no-store")
            self.assertIn(b"Mass Assign Series", page.data)
            self.assertIn(b"&lt;Book B&gt;", page.data)
            self.assertIn(b"Matching Books (2)", page.data)
            self.assertEqual(page.data.count(b'name="books" value="2"'), 1)
            self.assertIn(b"<td>Author &amp; Other</td>", page.data)
            self.assertIn(b"<td>SF</td>", page.data)
            self.assertNotIn(b"<details", page.data)
            self.assertIn(b'name="title_query"', page.data)
            csrf = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
            data = dict(params, target="SF", assignment="replace", books=["1"])
            self.assertEqual(self.client.post(url + "/preview", headers=self.admin, data=data).status_code, 400)
            plan.assert_not_called()
            page = self.client.post(url + "/preview", headers=self.admin, data=dict(data, csrf_token=csrf))
            self.assertEqual(page.status_code, 200)
            self.assertIn(b"Confirm Replace Series", page.data)
            self.assertIn(b'name="exclude" value="1"', page.data)
            self.assertIn(b'id="assignment-preview"', page.data)
            self.assertNotIn(b'id="assign-results"', page.data)
            self.assertEqual(page.data.count(b'<table class="table table-striped">'), 1)
            self.assertIn(b'formaction="/admin/mass-assign-series"', page.data)
            self.assertIn(b'name="books" value="1"', page.data)
            self.assertIn(b'name="target" value="SF"', page.data)
            self.assertEqual(plan.call_count, 1)
            back = self.client.post(url, headers=self.admin, data=dict(data, csrf_token=csrf))
            self.assertEqual(back.status_code, 200)
            self.assertIn(b'id="assign-results"', back.data)
            self.assertNotIn(b'id="assignment-preview"', back.data)
            self.assertIn(b'name="books" value="1" checked', back.data)
            self.assertIn(b'name="target" list="assign-series" value="SF"', back.data)
            self.assertEqual(plan.call_count, 1)
            with patch.object(routes, "_run") as run:
                self.assertEqual(self.client.post(url + "/apply", headers=self.admin,
                                                 data={"record_id": "test"}).status_code, 400)
                run.assert_not_called()
                response = self.client.post(url + "/apply", headers=self.admin,
                                            query_string=params,
                                            data={"record_id": "test", "csrf_token": csrf, "exclude": "1"})
                self.assertEqual(response.status_code, 302)
                run.assert_called_once_with("apply", "test", ["1"])

            empty = dict(field="series", mode="empty", title_mode="contains",
                         title_query="Book", query="ignored", metadata_filter="1", title_filter="1")
            with patch.object(routes, "_read", return_value=((), {}, [], ())) as read:
                page = self.client.get(url, query_string=empty, headers=self.admin)
                self.assertIn(b'value="empty" selected', page.data)
                self.assertRegex(page.data, rb'id="assign-query"[^>]* disabled')
                self.assertIn(b"No matching books.", page.data)
                self.assertNotIn(b'id="assign-results"', page.data)
                self.assertEqual(read.call_args.args[0]["query"], "ignored")
                self.assertEqual(read.call_args.args[0]["mode"], "empty")
                self.assertIn(b'name="metadata_filter" value="1" checked', page.data)
                self.assertIn(b'name="title_filter" value="1" checked', page.data)
                self.assertEqual(self.client.get(url, query_string=dict(empty, mode="exact", query=" "),
                                                 headers=self.admin).status_code, 400)
                self.assertEqual(self.client.get(url, query_string=dict(empty, title_query=""),
                                                 headers=self.admin).status_code, 400)
                page = self.client.get(url, query_string=dict(empty, metadata_filter="0", title_filter="0"),
                                       headers=self.admin)
                self.assertIn(b'id="assign-search-submit" disabled', page.data)
                self.assertNotIn(b"No matching books.", page.data)

