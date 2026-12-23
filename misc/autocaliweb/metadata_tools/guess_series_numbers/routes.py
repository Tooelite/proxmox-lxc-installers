# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent admin blueprint for reviewed series number guesses."""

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
from ..shared.values import positive_id
from .extraction import get_rule, guess, rule_ids
from .journal import GuessJournal
from .planning import plan_guess, rule_choice, visible_books

guess_series_numbers = Blueprint("guess_series_numbers", __name__, template_folder="templates")


def _actor():
    from ...cw_login import current_user
    return str(current_user.id)


def _journal():
    from ... import cli_param
    return GuessJournal(Path(cli_param.settings_path).resolve().parent)


def _args(args):
    return {"rule": rule_choice(args.get("rule", "trailing_number"))}


def _read():
    """Visible books with their series names; guessing itself stays pure."""
    session = calibre_db.session
    with session.no_autoflush:
        rows = (session.query(db.Books.id, db.Books.title, db.Books.series_index)
                .filter(calibre_db.common_filters(allow_show_archived=True)).all())
        series, _ = read_visible_session("series", calibre_db, db)
        return visible_books(rows, series)


def _plan(result, rule):
    session = calibre_db.session
    with session.no_autoflush:
        books = {}
        for proposal in result.proposals:
            book = session.get(db.Books, proposal.book_id)
            if book is not None:
                books[proposal.book_id] = {"uuid": book.uuid,
                                           "series": [series.name for series in book.series],
                                           "series_index": book.series_index}
        plan = plan_guess(result, books, rule, library_id(session, db))
    session.rollback()
    return _journal().propose(plan, _actor())


def _history():
    journal = _journal()
    if not journal.directory.is_dir():
        return []
    existing, visible = book_visibility(calibre_db, db)
    return journal.list(library_id(calibre_db.session, db), _actor(), existing, visible)


@guess_series_numbers.route("/admin/guess-series-numbers", methods=["GET", "POST"])
@user_login_required
@admin_required
def index():
    return _page()


@guess_series_numbers.route("/admin/guess-series-numbers/preview", methods=["POST"])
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
    books = _read()
    result = guess(books, filters["rule"])
    proposal, error = None, None
    if create_preview:
        try:
            proposal = _plan(result, filters["rule"])
        except (ValueError, OSError) as exc:
            error = str(exc)
    response = make_response(render_title_template(
        "guess_series_numbers.html", title=_("Guess Series Numbers"),
        page="guess_series_numbers", bodyClass="admin",
        rules=[get_rule(rule_id) for rule_id in rule_ids()],
        current_rule=filters["rule"], result=result,
        books={book.id: book for book in books}, proposal=proposal, error=error,
        history=_history(), deletable_states=DELETABLE_STATES,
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
            if line.startswith("guess-series-numbers: rejected: "):
                raise ValueError(line.removeprefix("guess-series-numbers: rejected: ")) from exc
        raise
    if "metadata-cleanup: enforcement log" in result.stdout:
        flash(_("Could not queue all metadata changes for ACW enforcement."), "warning")


def _return():
    try:
        filters = _args(request.args)
    except ValueError:
        filters = {"rule": "trailing_number"}
    return redirect(url_for("guess_series_numbers.index", **filters))


@guess_series_numbers.route("/admin/guess-series-numbers/apply", methods=["POST"])
@user_login_required
@admin_required
def apply():
    try:
        _run("apply", request.form.get("record_id", ""),
             [str(positive_id(v)) for v in request.form.getlist("exclude")])
    except (ValueError, KeyError) as exc:
        flash(str(exc), "error")
    except (OSError, SQLAlchemyError, subprocess.CalledProcessError):
        flash(_("Guess could not be completed. Review history before retrying."), "error")
    else:
        flash(_("Series numbers applied successfully."), "success")
    return _return()


@guess_series_numbers.route("/admin/guess-series-numbers/undo", methods=["POST"])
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
        flash(_("Series number changes undone."), "success")
    return _return()


@guess_series_numbers.route("/admin/guess-series-numbers/history/delete", methods=["POST"])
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


@guess_series_numbers.route("/admin/guess-series-numbers/history/clear", methods=["POST"])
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
