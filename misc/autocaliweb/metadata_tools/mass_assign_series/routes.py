# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent admin blueprint for reviewed series assignments."""

import json
from pathlib import Path
import subprocess

from flask import Blueprint, abort, flash, make_response, redirect, request, url_for
from flask_babel import gettext as _
from sqlalchemy.exc import SQLAlchemyError

from ... import calibre_db, db
from ...admin import admin_required
from ...render_template import render_title_template
from ...usermanagement import user_login_required
from ..shared.acw import book_visibility, library_id, read_visible_session
from ..shared.calibre_runner import run_native
from ..shared.journal import DELETABLE_STATES
from ..shared.values import FIELDS, field_name, positive_id
from .assignment import book_rows, plan_assignment, search, selection, validate_search
from .journal import AssignmentJournal

mass_assign_series = Blueprint("mass_assign_series", __name__, template_folder="templates")


def _actor():
    from ...cw_login import current_user
    return str(current_user.id)


def _journal():
    from ... import cli_param
    return AssignmentJournal(Path(cli_param.settings_path).resolve().parent)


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


def _history():
    journal = _journal()
    if not journal.directory.is_dir():
        return []
    existing, visible = book_visibility(calibre_db, db)
    return journal.list(library_id(calibre_db.session, db), _actor(), existing, visible)


@mass_assign_series.route("/admin/mass-assign-series", methods=["GET", "POST"])
@user_login_required
@admin_required
def index():
    return _page()


@mass_assign_series.route("/admin/mass-assign-series/preview", methods=["POST"])
@user_login_required
@admin_required
def preview():
    return _page(create_preview=True)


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


def _run(action, record_id, exclude=()):
    from ... import config

    journal = _journal()
    record = journal.read(record_id)
    plan = record["plan"]
    if record["actor"] != _actor() or plan["library"] != library_id(calibre_db.session, db):
        raise ValueError("Change set belongs to another user or library")
    if action not in ("apply", "undo") or record["state"] != {"apply": "proposed", "undo": "applied"}[action]:
        raise ValueError("Change set is not ready for this operation")
    if exclude and (action != "apply" or not set(exclude) <= plan["books"].keys()):
        raise ValueError("Invalid excluded books")
    _, visible = book_visibility(calibre_db, db)
    affected = set(plan["books"]) - set(exclude) if action == "apply" else set(record["applied_books"])
    if not affected or not set(map(int, affected)) <= visible:
        raise ValueError("Affected books are not accessible")
    if config.config_use_google_drive:
        raise ValueError("Only native filesystem libraries are supported")
    calibre_db.session.rollback()
    try:
        result = run_native(config, Path(__file__).with_name("native.py"), action,
                            journal.directory.parent, record_id,
                            extra=[json.dumps(list(exclude))])
    except subprocess.CalledProcessError as exc:
        for line in (exc.stderr or "").splitlines():
            if line.startswith("mass-assign-series: rejected: "):
                raise ValueError(line.removeprefix("mass-assign-series: rejected: ")) from exc
        raise
    if "metadata-cleanup: enforcement log" in result.stdout:
        flash(_("Could not queue all metadata changes for ACW enforcement."), "warning")


def _return():
    try:
        filters = _args(request.args)
    except ValueError:
        filters = {}
    return redirect(url_for("mass_assign_series.index", **filters))


@mass_assign_series.route("/admin/mass-assign-series/apply", methods=["POST"])
@user_login_required
@admin_required
def apply():
    try:
        _run("apply", request.form.get("record_id", ""),
             [str(positive_id(v)) for v in request.form.getlist("exclude")])
    except (ValueError, KeyError) as exc:
        flash(str(exc), "error")
    except (OSError, SQLAlchemyError, subprocess.CalledProcessError):
        flash(_("Assignment could not be completed. Review history before retrying."), "error")
    else:
        flash(_("Series assigned successfully."), "success")
    return _return()


@mass_assign_series.route("/admin/mass-assign-series/undo", methods=["POST"])
@user_login_required
@admin_required
def undo():
    try:
        _run("undo", request.form.get("record_id", ""))
    except (ValueError, KeyError) as exc:
        flash(str(exc), "error")
    except (OSError, SQLAlchemyError, subprocess.CalledProcessError):
        flash(_("Undo could not be completed. Review history before retrying."), "error")
    else:
        flash(_("Series assignment undone."), "success")
    return _return()


@mass_assign_series.route("/admin/mass-assign-series/history/delete", methods=["POST"])
@user_login_required
@admin_required
def delete_history():
    try:
        journal = _journal()
        with journal.locked():
            existing, visible = book_visibility(calibre_db, db)
            journal.delete(request.form.get("record_id", ""), library_id(calibre_db.session, db),
                           _actor(), existing, visible)
    except (ValueError, KeyError) as exc:
        flash(str(exc), "error")
    except (OSError, SQLAlchemyError):
        flash(_("Could not delete history entry."), "error")
    else:
        flash(_("History entry deleted."), "success")
    return _return()


@mass_assign_series.route("/admin/mass-assign-series/history/clear", methods=["POST"])
@user_login_required
@admin_required
def clear_history():
    try:
        journal = _journal()
        with journal.locked():
            existing, visible = book_visibility(calibre_db, db)
            deleted = journal.delete_all(library_id(calibre_db.session, db), _actor(), existing, visible)
    except (ValueError, KeyError, OSError, SQLAlchemyError):
        flash(_("Could not clear all history entries."), "error")
    else:
        flash(_("History entries deleted.") if deleted else _("No deletable history entries."), "success")
    return _return()
