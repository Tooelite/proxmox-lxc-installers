# SPDX-License-Identifier: GPL-3.0-or-later
"""Adapt NextGen's reviewed change-set workflow to ACW's Calibre binaries.

What: The planning and running layer: turn previews, saved rules and
      selections into checked change sets, and hand them to the
      native Calibre script.
When: Runs when an admin previews or confirms, and on ingest.
How:  Re-validates every plan against the full library, checks book
      access and protected tags, then starts the native runner.
Where: metadata_tools/metadata_cleanup/merge.py; called by routes.py.
"""

import json
from pathlib import Path
import subprocess

from ..shared.acw import book_visibility, library_id, read_visible_session
from .analysis import preview_merge
from ..shared.calibre_runner import run_native
from .journal import Journal
from .rules import fold, plan_changes, plan_selected_changes


# What: A single merge as a checked, undoable change set.
def plan_merge(preview, calibre, db, protected=frozenset()):
    """Check the full library against the visible preview before saving it."""
    session = calibre.session
    values, _ = read_visible_session(preview.field, calibre, db, restrict=False)
    full = preview_merge(preview.field, values,
                         preview.target.id, [v.id for v in preview.sources])
    if preview != full:
        raise ValueError("Metadata changed or selected books are not accessible")
    selected = (full.target, *full.sources)
    if full.field == "tags" and any(v.name.casefold() in protected for v in selected):
        raise ValueError("Selected tag is used by an access restriction")
    books = {}
    for change in full.changes:
        if full.field in ("series", "publishers") and len(change.before) != 1:
            raise ValueError("Invalid single-valued metadata")
        book = session.get(db.Books, change.book_id)
        if book is None or not book.uuid:
            raise ValueError("Book identity unavailable")
        books[str(book.id)] = {"uuid": book.uuid, "before": list(change.before),
                               "after": list(change.after)}
    if not books:
        raise ValueError("No affected books")
    undoable = len({v.name.casefold() for v in selected}) == len(selected)
    return {"library": library_id(session, db), "field": full.field, "undoable": undoable,
            "target": full.target.id, "sources": [v.id for v in full.sources],
            "entities": {str(v.id): {"name": v.name} for v in selected},
            "books": books, "target_books": list(full.target.books)}


# What: The batch change set for one field's saved rules.
def plan_saved_rules(field, calibre, db, journal, protected=frozenset()):
    """Build a reviewed batch for one field and verify access to its books."""
    session = calibre.session
    library = library_id(session, db)
    rules = journal.read_rules(library).get(field, [])
    values, _ = read_visible_session(field, calibre, db, restrict=False)
    plan = plan_changes(field, values, rules)
    return dict(_validate_batch(field, plan, calibre, db, protected), rules=rules)


# What: The batch change set for selected categories.
def plan_selected_batch(field, selections, calibre, db, protected=frozenset()):
    """Use the same batch engine for selected category IDs, independent of rules."""
    values, _ = read_visible_session(field, calibre, db, restrict=False)
    plan = plan_selected_changes(field, values, selections)
    return _validate_batch(field, plan, calibre, db, protected)


# What: Common batch checks: access, identities, library.
def _validate_batch(field, plan, calibre, db, protected):
    session = calibre.session
    if not plan["books"]:
        raise ValueError("No existing books would change")
    _, visible = read_visible_session(field, calibre, db)
    if any(not set(item["books"]) <= visible.keys() for item in plan["entities"].values()):
        raise ValueError("Selected metadata is linked to books that are not accessible")
    if field == "tags" and ({fold(v["name"]) for v in plan["entities"].values()}
                            | {fold(target) for target in plan["groups"]}) & {fold(v) for v in protected}:
        raise ValueError("Selected tag is used by an access restriction")
    for key, change in plan["books"].items():
        book = session.get(db.Books, int(key))
        if book is None or not book.uuid:
            raise ValueError("Book identity unavailable")
        change["uuid"] = book.uuid
    return dict(plan, field=field, library=library_id(session, db))


# What: Applies or undoes a saved change set via native Calibre.
def run_operation(action, record_id, actor, calibre, db, config, journal,
                  protected=frozenset(), remember=False, exclude=()):
    """Check the request, then hand the saved change set to native Calibre."""
    record = journal.read(record_id)
    plan = record["plan"]
    if record["actor"] != str(actor) or plan["library"] != library_id(calibre.session, db):
        raise ValueError("Change set belongs to another user or library")
    expected = {"apply": "proposed", "undo": "applied"}.get(action)
    if expected is None or record["state"] != expected or (action == "undo" and not record.get("undoable", plan.get("undoable", True))):
        raise ValueError("Change set is not ready for this operation")
    if config.config_use_google_drive:
        raise ValueError("Only native filesystem libraries are supported")
    if plan["field"] == "tags":
        names = [v["name"] for v in plan["entities"].values()] + list(plan.get("groups", {}))
        if any(name.casefold() in protected for name in names) or (
                (remember or "groups" in plan) and {fold(name) for name in names} & {fold(name) for name in protected}):
            raise ValueError("Selected tag is used by an access restriction")
    existing, visible = book_visibility(calibre, db)
    affected = set(map(int, plan["books"]))
    if "groups" in plan:
        affected.update(b for value in plan["entities"].values() for b in value["books"])
    else:
        affected.update(plan.get("target_books", []))
    # Missing books are reported by the batch worker, not treated as hidden
    # books. A direct category merge still requires every reviewed book.
    required = affected & existing if "groups" in plan else affected
    if not required <= visible:
        raise ValueError("Affected books are not accessible")
    # Release the request's read transaction before Calibre opens its own.
    calibre.session.rollback()
    if exclude and (action != "apply" or "groups" not in plan
                    or plan.get("single_merge")
                    or not set(map(str, exclude)) <= plan["books"].keys()):
        raise ValueError("Invalid excluded books")
    extra = ["exclude", json.dumps(list(exclude))] if exclude else (
        ["remember"] if action == "apply" and remember else [])
    try:
        output = _run_native(action, record_id, config, journal, extra=extra).stdout
        if "groups" in plan:
            result = journal.read(record_id)
            counts = {}
            for row in result.get("results", {}).values():
                state = row["state"]
                counts[state] = counts.get(state, 0) + 1
            output += "\nmetadata-cleanup: results: " + json.dumps(counts)
        return output
    except subprocess.CalledProcessError as exc:
        for line in (exc.stderr or "").splitlines():
            if line.startswith("metadata-cleanup: rejected: "):
                raise ValueError(line.removeprefix("metadata-cleanup: rejected: ")) from exc
        raise


# What: Applies saved mappings to one imported book.
def apply_ingest_rules(book_id, config, ub, settings_path, library, env):
    """Call the same native adapter for an imported book, if rules exist."""
    from .acw import protected_tags

    journal = Journal(Path(settings_path).resolve().parent / "metadata_cleanup_history")
    if not book_id or config.config_use_google_drive or not (journal.directory / "value-map.json").is_file():
        return
    protected = json.dumps(sorted(protected_tags(config, ub)))
    result = _run_native("ingest", str(book_id), config, journal, library, env, [protected])
    if result.stdout.strip():
        print(f"[metadata-cleanup] {result.stdout.strip()}", flush=True)


# What: One call of the native script with its arguments.
def _run_native(action, record_id, config, journal, library=None, env=None, extra=()):
    return run_native(config, Path(__file__).with_name("native.py"), action,
                      journal.directory, record_id, library=library, env=env, extra=extra)
