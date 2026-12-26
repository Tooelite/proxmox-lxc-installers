# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared admin route skeleton for the metadata tools.

What: The apply, undo and history endpoints that all three tools
      share, plus the journal, actor and redirect helpers wired onto
      each tool's routes module.
When: Registered when a tool's blueprint is created at startup.
How:  The tool keeps its own search and page logic; this skeleton
      reads journal, actor and database helpers from the tool module
      at call time so tests can replace them.
Where: metadata_tools/shared; used by all three metadata tools.
"""

import json
from pathlib import Path
import subprocess

from flask import flash, redirect, request, url_for
from flask_babel import gettext as _
from sqlalchemy.exc import SQLAlchemyError

from ...admin import admin_required
from ...usermanagement import user_login_required
from .calibre_runner import run_native
from .values import positive_id


# What: Registers the history delete and clear endpoints.
def register_history_routes(module, blueprint, *, url_prefix, return_view):
    """Register the history endpoints shared by every metadata tool.

    The tool keeps its journal, actor and database helpers; they are read
    from the tool's routes module at call time. return_view renders the
    redirect back to the tool's own page.
    """

    # What: Forgets one completed record, books untouched.
    @blueprint.route(url_prefix + "/history/delete", methods=["POST"])
    @user_login_required
    @admin_required
    def delete_history():
        """Forget a completed operation without modifying books or mappings."""
        try:
            journal = module._journal()
            with journal.locked():
                existing, visible = module.book_visibility(module.calibre_db, module.db)
                journal.delete(request.form.get("record_id", ""),
                               module.library_id(module.calibre_db.session, module.db),
                               module._actor(), existing, visible)
        except (ValueError, KeyError) as exc:
            flash(str(exc), "error")
        except (OSError, SQLAlchemyError):
            flash(_("Could not delete history entry."), "error")
        else:
            flash(_("History entry deleted."), "success")
        return return_view()

    # What: Deletes all completed records of the journal.
    @blueprint.route(url_prefix + "/history/clear", methods=["POST"])
    @user_login_required
    @admin_required
    def clear_history():
        try:
            journal = module._journal()
            with journal.locked():
                existing, visible = module.book_visibility(module.calibre_db, module.db)
                deleted = journal.delete_all(module.library_id(module.calibre_db.session, module.db),
                                             module._actor(), existing, visible)
        except (ValueError, KeyError, OSError, SQLAlchemyError):
            flash(_("Could not clear all history entries."), "error")
        else:
            flash(_("History entries deleted.") if deleted else _("No deletable history entries."),
                  "success")
        return return_view()


# What: Wires the shared helpers and registers apply, undo and history.
def register_tool_routes(module, blueprint, *, url_prefix, journal_class, native_script,
                         stderr_prefix, flash_messages, return_endpoint, return_fallback):
    """Register the reviewed change-set endpoints of a search-based tool.

    The tool keeps its search, page and planning logic. This skeleton wires
    the shared journal, actor, native run and redirect helpers onto the
    tool's routes module and registers apply, undo and the history
    endpoints. All helpers are read from the module at call time so the
    tool and its tests can replace them. flash_messages is a callable
    returning the tool's translated operation texts; it is evaluated when
    the request is handled so the literals stay extractable for babel.
    """

    # What: The tool's journal, stored next to ACW's settings.
    def _journal():
        from ... import cli_param
        return journal_class(Path(cli_param.settings_path).resolve().parent)

    # What: The current admin's id, as a string.
    def _actor():
        from ...cw_login import current_user
        return str(current_user.id)

    # What: Applies or undoes one record through the native script.
    def _run(action, record_id, exclude=()):
        from ... import config

        journal = module._journal()
        record = journal.read(record_id)
        plan = record["plan"]
        if (record["actor"] != module._actor()
                or plan["library"] != module.library_id(module.calibre_db.session, module.db)):
            raise ValueError("Change set belongs to another user or library")
        if (action not in ("apply", "undo")
                or record["state"] != {"apply": "proposed", "undo": "applied"}[action]):
            raise ValueError("Change set is not ready for this operation")
        if exclude and (action != "apply" or not set(exclude) <= plan["books"].keys()):
            raise ValueError("Invalid excluded books")
        _, visible = module.book_visibility(module.calibre_db, module.db)
        affected = set(plan["books"]) - set(exclude) if action == "apply" else set(record["applied_books"])
        if not affected or not set(map(int, affected)) <= visible:
            raise ValueError("Affected books are not accessible")
        if config.config_use_google_drive:
            raise ValueError("Only native filesystem libraries are supported")
        module.calibre_db.session.rollback()
        try:
            result = run_native(config, native_script, action,
                                journal.directory.parent, record_id,
                                extra=[json.dumps(list(exclude))])
        except subprocess.CalledProcessError as exc:
            for line in (exc.stderr or "").splitlines():
                if line.startswith(stderr_prefix):
                    raise ValueError(line.removeprefix(stderr_prefix)) from exc
            raise
        if "metadata-cleanup: enforcement log" in result.stdout:
            flash(_("Could not queue all metadata changes for ACW enforcement."), "warning")

    # What: Redirects back to the tool page with its filters.
    def _return():
        try:
            filters = module._args(request.args)
        except ValueError:
            filters = return_fallback
        return redirect(url_for(return_endpoint, **filters))

    module._journal = _journal
    module._actor = _actor
    module._run = _run
    module._return = _return

    # What: Applies a proposed record, with optional exclusions.
    @blueprint.route(url_prefix + "/apply", methods=["POST"])
    @user_login_required
    @admin_required
    def apply():
        try:
            module._run("apply", request.form.get("record_id", ""),
                        [str(positive_id(v)) for v in request.form.getlist("exclude")])
        except (ValueError, KeyError) as exc:
            flash(str(exc), "error")
        except (OSError, SQLAlchemyError, subprocess.CalledProcessError):
            flash(flash_messages()["apply_error"], "error")
        else:
            flash(flash_messages()["apply_success"], "success")
        return module._return()

    # What: Undoes an applied record.
    @blueprint.route(url_prefix + "/undo", methods=["POST"])
    @user_login_required
    @admin_required
    def undo():
        try:
            module._run("undo", request.form.get("record_id", ""))
        except (ValueError, KeyError) as exc:
            flash(str(exc), "error")
        except (OSError, SQLAlchemyError, subprocess.CalledProcessError):
            flash(flash_messages()["undo_error"], "error")
        else:
            flash(flash_messages()["undo_success"], "success")
        return module._return()

    register_history_routes(module, blueprint, url_prefix=url_prefix, return_view=module._return)
