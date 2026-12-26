# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent admin blueprint for reviewed series assignments.

What: The web pages of the tool: search form, result rows, preview
      and the shared apply, undo and history endpoints.
When: Registered at startup; serves /admin/mass-assign-series.
How:  Reads visible books through the shared session helpers, plans
      with assignment.py and renders the tool's template.
Where: metadata_tools/mass_assign_series/routes.py.
"""

from pathlib import Path
import sys

from flask import Blueprint, abort, make_response, request
from flask_babel import gettext as _

from ... import calibre_db, db
from ...admin import admin_required
from ...render_template import render_title_template
from ...usermanagement import user_login_required
from ..shared.acw import book_visibility, library_id, read_visible_session
from ..shared.journal import DELETABLE_STATES
from ..shared.routes import register_tool_routes
from ..shared.search import search, selection, validate_search
from ..shared.values import FIELDS, field_name
from .assignment import book_rows, plan_assignment
from .journal import AssignmentJournal

mass_assign_series = Blueprint("mass_assign_series", __name__, template_folder="templates")
# What: The tool's Flask blueprint with its own templates.


# What: The form filters, validated and bundled.
def _args(args):
    field = field_name(args.get("field", "authors"))
    metadata_filter, title_filter = args.get("metadata_filter", "0"), args.get("title_filter", "0")
    if metadata_filter not in ("0", "1") or title_filter not in ("0", "1"):
        raise ValueError("Invalid search filter")
    mode, title_mode = args.get("mode", "contains"), args.get("title_mode", "contains")
    query, title_query = args.get("query", ""), args.get("title_query", "")
    validate_search(mode, query, title_mode, title_query,
                    metadata_enabled=metadata_filter == "1", title_enabled=title_filter == "1")
    return dict(field=field, mode=mode, query=query, title_mode=title_mode, title_query=title_query,
                metadata_filter=metadata_filter, title_filter=title_filter)


# What: Visible books, search groups and the review rows.
def _read(args):
    session = calibre_db.session
    with session.no_autoflush:
        visible = (session.query(db.Books.id, db.Books.title, db.Books.series_index)
                   .filter(calibre_db.common_filters(allow_show_archived=True)).all())
        titles = {bid: title for bid, title, _ in visible}
        indices = {bid: index for bid, _, index in visible}
        metadata_search = args["metadata_filter"] == "1"
        values, _ = read_visible_session(args["field"], calibre_db, db) if metadata_search else ((), {})
        groups = search(args["field"], values, titles, args["mode"], args["query"],
                        args["title_mode"], args["title_query"], metadata_enabled=metadata_search,
                        title_enabled=args["title_filter"] == "1")
        if not groups:
            return groups, titles, [], ()
        series = values if args["field"] == "series" and metadata_search else read_visible_session("series", calibre_db, db)[0]
        authors = values if args["field"] == "authors" and metadata_search else read_visible_session("authors", calibre_db, db)[0]
        rows = book_rows(groups, titles, authors, series, indices)
    return groups, titles, sorted({v.name for v in series}, key=str.casefold), rows


# What: Builds the plan from the selection and proposes it.
def _plan(groups, args):
    selected = selection(groups, args.getlist("books"))
    session = calibre_db.session
    with session.no_autoflush:
        # Read current complete series, including books without a series.
        books = {}
        for bid in selected:
            book = session.get(db.Books, bid)
            if book is not None:
                books[bid] = {"uuid": book.uuid, "series": [series.name for series in book.series],
                              "series_index": book.series_index}
        names = [name for name, in session.query(db.Series.name)]
        plan = plan_assignment(selected, books, args.get("target"), args.get("assignment"),
                               names)
        plan["library"] = library_id(session, db)
    session.rollback()
    return _journal().propose(plan, _actor())


# What: The actor's visible history records.
def _history():
    journal = _journal()
    if not journal.directory.is_dir():
        return []
    existing, visible = book_visibility(calibre_db, db)
    return journal.list(library_id(calibre_db.session, db), _actor(), existing, visible)


# What: The main page: form, rows and history.
@mass_assign_series.route("/admin/mass-assign-series", methods=["GET", "POST"])
@user_login_required
@admin_required
def index():
    return _page()


# What: Same page, with a plan preview on top.
@mass_assign_series.route("/admin/mass-assign-series/preview", methods=["POST"])
@user_login_required
@admin_required
def preview():
    return _page(create_preview=True)


# What: Renders the page; 400 when the preview fails.
def _page(create_preview=False):
    args = request.form if request.method == "POST" else request.args
    try:
        filters = _args(args)
    except ValueError as exc:
        abort(400, description=str(exc))
    groups, titles, series_names, rows = _read(filters)
    proposal, error = None, None
    if create_preview:
        try:
            proposal = _plan(groups, args)
        except (ValueError, OSError) as exc:
            error = str(exc)
    response = make_response(render_title_template(
        "mass_assign_series.html", title=_("Mass Assign Series"), page="mass_assign_series",
        bodyClass="admin", fields=FIELDS, filters=filters, groups=groups,
        titles=titles, series_names=series_names, rows=rows, proposal=proposal, error=error,
        selected=set(args.getlist("books")), target=args.get("target", ""),
        assignment=args.get("assignment", "add"), history=_history(),
        match_count=len(rows),
        deletable_states=DELETABLE_STATES,
    ), 400 if error else 200)
    response.headers["Cache-Control"] = "no-store"
    return response


# What: The operation texts, translated at request time.
def _flash_messages():
    """Operation flash texts, translated when the request is handled."""
    return {
        "apply_error": _("Assignment could not be completed. Review history before retrying."),
        "apply_success": _("Series assigned successfully."),
        "undo_error": _("Undo could not be completed. Review history before retrying."),
        "undo_success": _("Series assignment undone."),
    }


# What: Wires apply, undo and history onto this blueprint.
register_tool_routes(sys.modules[__name__], mass_assign_series,
                     url_prefix="/admin/mass-assign-series",
                     journal_class=AssignmentJournal,
                     native_script=Path(__file__).with_name("native.py"),
                     stderr_prefix="mass-assign-series: rejected: ",
                     flash_messages=_flash_messages,
                     return_endpoint="mass_assign_series.index",
                     return_fallback={})
