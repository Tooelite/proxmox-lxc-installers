# SPDX-License-Identifier: GPL-3.0-or-later
"""AutoCaliWeb admin blueprint.

What: The web pages of the cleanup tool: candidates, previews, batch
      plans, the rule editor and apply, undo and history.
When: Registered at startup; serves /admin/metadata-cleanup.
How:  Reads visible metadata through the shared session helpers,
      plans with merge.py and page.py, renders the tool template and
      delegates the actual writes to the native runner.
Where: metadata_tools/metadata_cleanup/routes.py.
"""

import json
from subprocess import CalledProcessError
from pathlib import Path
import sys

from flask import Blueprint, abort, flash, make_response, redirect, request, url_for
from flask_babel import gettext as _
from sqlalchemy.exc import SQLAlchemyError

from ... import calibre_db, db
from ...admin import admin_required
from ...render_template import render_title_template
from ...usermanagement import user_login_required

from ..shared.acw import book_visibility, library_id, read_visible_session
from ..shared.journal import DELETABLE_STATES
from ..shared.routes import register_history_routes
from ..shared.values import FIELDS
from .acw import protected_tags
from .journal import Journal
from .merge import plan_merge, plan_saved_rules, plan_selected_batch, run_operation
from .page import field_name, group_selection, merge_preview, positive_id, scan, selected_groups
from .rules import fold, merge_rules

metadata_cleanup = Blueprint("metadata_cleanup", __name__, template_folder="templates")
# What: The tool's Flask blueprint with its own templates.


# What: The current admin's id, as a string.
def _actor():
    from ...cw_login import current_user
    return str(current_user.id)


# What: The cleanup journal next to ACW's settings.
def _journal():
    from ... import cli_param
    # ACW's settings DB lives in the configuration directory, not the library.
    return Journal(Path(cli_param.settings_path).resolve().parent / "metadata_cleanup_history")


# What: Tags behind ACW access restrictions.
def _protected():
    from ... import config, ub
    return protected_tags(config, ub)


# What: Checks a preview and saves it as a proposal.
def _proposal(preview):
    plan = plan_merge(preview, calibre_db, db, _protected())
    calibre_db.session.rollback()  # Release the read transaction before waiting for the addon lock.
    return _journal().propose(plan, _actor())


# What: The actor's visible history records.
def _history():
    journal = _journal()
    if not journal.directory.is_dir():
        return []
    existing, visible = book_visibility(calibre_db, db)
    return journal.list(library_id(calibre_db.session, db), _actor(), existing, visible)


# What: The saved rules of one field, or an empty list.
def _rules(field):
    journal = _journal()
    if not (journal.directory / "value-map.json").is_file():
        return []
    return journal.read_rules(library_id(calibre_db.session, db)).get(field, [])


# What: The rule editor: save, remove or remember rules.
@metadata_cleanup.route("/admin/metadata-cleanup/rules", methods=["POST"])
@user_login_required
@admin_required
def edit_rules():
    """Change rules only; existing books are changed by an approved batch."""
    try:
        field = field_name(request.form.get("field"))
    except ValueError:
        abort(400)
    try:
        journal = _journal()
        with journal.locked():
            library = library_id(calibre_db.session, db)
            rules = journal.read_rules(library).get(field, [])
            original = [request.form.get("old_source"), request.form.get("old_target")]
            if original[0] is not None:
                if original not in rules:
                    raise ValueError("Rule changed. Reload the page.")
                rules.remove(original)
            action = request.form.get("action")
            if action == "remember_group":
                values, _ = read_visible_session(field, calibre_db, db)
                selection = group_selection(field, values, request.form.get("target"),
                                            request.form.getlist("sources"), request.form.get("keep"))
                if len(selection) == 3:
                    plan_selected_batch(field, [selection], calibre_db, db, _protected())
                    chosen, sources, target = selection
                    names = [v.name for v in values if v.id in {chosen, *sources}]
                else:
                    preview = merge_preview(field, values, request.form.get("target"),
                                            request.form.getlist("sources"))
                    plan_merge(preview, calibre_db, db, _protected())
                    names = [v.name for v in preview.sources]
                    target = preview.target.name
                if field == "authors":
                    names = [name.replace("|", ",") for name in names]
                    target = target.replace("|", ",")
                names = [name for name in names if name != target]
                if field == "tags" and {fold(v) for v in [*names, target]} & {fold(v) for v in _protected()}:
                    raise ValueError("Selected tag is used by an access restriction")
                rules = merge_rules(field, rules, names, target)
            elif action == "save":
                source = request.form.get("source", "").strip()
                target = request.form.get("target", "").strip()
                if field == "tags" and {fold(source), fold(target)} & {fold(v) for v in _protected()}:
                    raise ValueError("Selected tag is used by an access restriction")
                rules.append([source, target])
            elif action != "remove" or original[0] is None:
                raise ValueError("Invalid rule operation")
            journal.write_rules(library, field, rules)
    except ValueError as exc:
        flash(str(exc), "error")
    except (OSError, SQLAlchemyError):
        flash(_("Could not save ingest mappings."), "error")
    return _return_to_scan(request.form)


# What: The main page: candidates, previews and batch plans.
@metadata_cleanup.route("/admin/metadata-cleanup", methods=["GET", "POST"])
@user_login_required
@admin_required
def index():
    """Show candidates or save a read-only preview for later confirmation."""
    args = request.form if request.method == "POST" else request.args
    try:
        field = field_name(args.get("field", "tags"))
        page_number = positive_id(args.get("page", "1"))
    except ValueError:
        abort(400)
    scan_args = _scan_args(args)
    include_typos = scan_args["typos"] == 1
    values, books = read_visible_session(field, calibre_db, db)
    try:
        result = scan(field, values, include_typos, page_number,
                      scan_args["mode"] or "auto", scan_args["query"] or "")
    except ValueError:
        abort(400)
    preview, error, proposal, blocked, batch = None, None, None, None, None
    if request.method == "POST" and args.get("action") in ("preview_rules", "preview_selected"):
        try:
            journal = _journal()
            if args.get("action") == "preview_selected":
                selections = selected_groups(result, json.loads(args.get("selections", "")))
                batch = plan_selected_batch(field, selections, calibre_db, db, _protected())
            else:
                batch = plan_saved_rules(field, calibre_db, db, journal, _protected())
            calibre_db.session.rollback()
            proposal = journal.propose(batch, _actor())
        except (ValueError, OSError) as exc:
            blocked = str(exc)
    elif request.method == "POST":
        try:
            selection = group_selection(field, values, args.get("target"),
                                        args.getlist("sources"), args.get("keep"))
            if len(selection) == 3:
                batch = plan_selected_batch(field, [selection], calibre_db, db, _protected())
                batch["single_merge"] = True
                calibre_db.session.rollback()
                proposal = _journal().propose(batch, _actor())
            else:
                preview = merge_preview(field, values, args.get("target"), args.getlist("sources"))
        except (ValueError, OSError) as exc:
            error = str(exc)
        if preview:
            try:
                proposal = _proposal(preview)
            except (ValueError, OSError) as exc:
                blocked = str(exc)
    try:
        rules = _rules(field)
    except (ValueError, OSError):
        rules = []
        flash(_("Could not load ingest mappings."), "error")
    response = make_response(render_title_template(
        "metadata_cleanup.html", title=_("Metadata Cleanup"), page="metadata_cleanup", bodyClass="admin",
        fields=FIELDS, scan=result, scan_args=scan_args,
        preview=preview, error=error, blocked=blocked,
        proposal=proposal, batch=batch, history=_history(), rules=rules,
        deletable_states=DELETABLE_STATES,
        books=books, names={value.id: value.name for value in values},
    ), 400 if error else 200)
    response.headers["Cache-Control"] = "no-store"
    return response


# What: Flash with the per-state batch counts.
def _operation_feedback(output, success):
    """Show the native batch counts instead of claiming every book changed."""
    for line in output.splitlines():
        if line.startswith("metadata-cleanup: results: "):
            counts = json.loads(line.removeprefix("metadata-cleanup: results: "))
            message = ", ".join(f"{state}: {count}" for state, count in sorted(counts.items()))
            flash(message, "warning" if any(state not in ("applied", "undone") for state in counts) else "success")
            return
    flash(success, "success")


# What: Field and search settings kept across requests.
def _scan_args(args):
    """Keep the field and search settings, but not obsolete page numbers."""
    field = args.get("field", "tags")
    mode = args.get("mode", "auto")
    query = args.get("query", "")
    # Analyze always runs the original scan. A typed query never silently
    # falls back to automatic detection (including old search URLs).
    if args.get("action") == "analyze":
        mode = "auto"
    elif mode == "auto" and query.strip():
        mode = "like" if "%" in query or "_" in query else "contains"
    return dict(field=field if field in FIELDS else "tags",
                typos=1 if args.get("typos") == "1" else None,
                mode=mode if mode != "auto" else None,
                query=query if mode != "auto" else None)


# What: Redirect back to the current scan.
def _return_to_scan(args=None):
    return redirect(url_for("metadata_cleanup.index",
                            **_scan_args(request.args if args is None else args)))


# What: Applies a proposed change set via the runner.
@metadata_cleanup.route("/admin/metadata-cleanup/apply", methods=["POST"])
@user_login_required
@admin_required
def apply():
    try:
        from ... import config
        warning = run_operation("apply", request.form.get("record_id", ""), _actor(),
                      calibre_db, db, config, _journal(), _protected(),
                      remember=request.form.get("remember") == "1",
                      exclude=[positive_id(v) for v in request.form.getlist("exclude")])
    except (ValueError, KeyError) as exc:
        flash(str(exc), "error")
    except (SQLAlchemyError, OSError, CalledProcessError):
        flash(_("Merge could not be completed. Review history before retrying."), "error")
    else:
        _operation_feedback(warning, _("Metadata merged successfully."))
        if "metadata-cleanup: enforcement log" in warning:
            flash(_("Could not queue all metadata changes for ACW enforcement."), "warning")
        if "metadata-cleanup: rule save" in warning:
            flash(_("Could not save ingest mappings."), "warning")
    return _return_to_scan()


# What: Undoes an applied change set via the runner.
@metadata_cleanup.route("/admin/metadata-cleanup/undo", methods=["POST"])
@user_login_required
@admin_required
def undo():
    try:
        from ... import config
        warning = run_operation("undo", request.form.get("record_id", ""), _actor(),
                      calibre_db, db, config, _journal(), _protected())
    except (ValueError, KeyError) as exc:
        flash(str(exc), "error")
    except (SQLAlchemyError, OSError, CalledProcessError):
        flash(_("Undo could not be completed. Review history before retrying."), "error")
    else:
        _operation_feedback(warning, _("Metadata merge undone."))
        if "metadata-cleanup: enforcement log" in warning:
            flash(_("Could not queue all metadata changes for ACW enforcement."), "warning")
    return _return_to_scan()


# What: Wires the history endpoints onto this blueprint.
register_history_routes(sys.modules[__name__], metadata_cleanup,
                        url_prefix="/admin/metadata-cleanup",
                        return_view=_return_to_scan)
