# SPDX-License-Identifier: GPL-3.0-or-later
"""Apply reviewed series assignments through the installed Calibre API.

What: The native script that performs and undoes series assignments
      inside Calibre, with a full preflight before any write.
When: Started by the shared routes when an admin applies or undoes.
How:  Runs under calibre-debug with ACW's library; checks identities
      and spellings, writes series and index, records the outcome in
      the journal and queues enforcement logs.
Where: metadata_tools/mass_assign_series/native.py.
"""

import json
from pathlib import Path
import sys

if __name__ == "__main__":
    # calibre-debug keeps its own package context. Resolve this script in
    # either the source checkout or the installed cps/metadata_cleanup tree.
    directory = Path(__file__).resolve().parent
    sys.path.insert(0, str(directory.parent.parent))
    __package__ = f"{directory.parent.name}.{directory.name}"

from ..shared.native import _has_case_duplicates, _require_exact_setter, _series_input, queue_metadata
from .assignment import target_name
from .journal import AssignmentJournal


# What: A book's current series names and index, by uuid.
def _current(cache, bid, uuid):
    if cache.field_for("uuid", bid) != uuid:
        raise ValueError("Book identity changed")
    return sorted(cache.get_item_name("series", i) for i in cache.field_ids_for("series", bid)), cache.field_for("series_index", bid)


# What: One apply or undo, fully checked before any write.
def execute(cache, journal, record, action, exclude=()):
    """Preflight every selected book before writing; never rename shared series."""
    plan = record["plan"]
    if plan["field"] != "series" or cache.library_id != plan["library"]:
        raise ValueError("Library identity changed")
    if action not in ("apply", "undo") or record["state"] != {"apply": "proposed", "undo": "applied"}[action]:
        raise ValueError("Change set is not ready for this operation")
    if exclude and (action != "apply" or not set(exclude) <= plan["books"].keys()):
        raise ValueError("Invalid excluded books")
    selected = set(plan["books"]) - set(exclude) if action == "apply" else set(record["applied_books"])
    if not selected:
        raise ValueError("No selected books")
    if _has_case_duplicates(cache, "series"):
        raise ValueError("Resolve case-only duplicate series before assigning series")
    names = cache.get_id_map("series")
    if action == "apply":
        target_name(plan["target"], names.values())
    before, after, indices = {}, {}, {}
    for key in sorted(selected):
        change = plan["books"][key]
        bid = int(key)
        expected, wanted = (change["old_names"], change["new_names"]) if action == "apply" else (change["new_names"], change["old_names"])
        index = change["series_index"]
        if _current(cache, bid, change["uuid"]) != (expected, index):
            raise ValueError("Book series or series index changed; preview again")
        for name in wanted:
            target_name(name, names.values())
        # Both directions must preserve the reviewed spellings.
        if expected:
            _require_exact_setter(cache, "series", expected)
        if wanted:
            _require_exact_setter(cache, "series", wanted)
        indices[bid] = index
        before[bid], after[bid] = expected, wanted
    # Removing a last association can delete series-owned notes and links.
    removed = {}
    for bid, values in before.items():
        for name in set(values) - set(after[bid]):
            removed.setdefault(name, set()).add(bid)
    for name, books in removed.items():
        i = cache.get_item_id("series", name)
        if i is None:
            raise ValueError("Series identity changed")
        if cache.books_for_field("series", i) <= books and (cache.link_for("series", i) or cache.notes_for("series", i)):
            raise ValueError("A removed series contains a link or note")
    record["state"] = "applying" if action == "apply" else "undoing"
    journal.write(record)
    try:
        # Calibre may modify shared series rows, so disallow case changes.
        changed = cache.set_field("series", {bid: _series_input(values[0], indices[bid]) if values else None
                                             for bid, values in after.items()}, allow_case_change=False)
        changed |= cache.set_field("series_index", indices)
        if set(changed) - set(after):
            raise ValueError("Calibre changed unselected books")
        if any(_current(cache, bid, plan["books"][str(bid)]["uuid"]) != (values, indices[bid]) for bid, values in after.items()):
            raise ValueError("Calibre did not preserve the reviewed series")
    except Exception as exc:
        # Calibre's in-memory tables may differ from the database after a
        # failed write. Reload before reporting values or queuing enforcement.
        record["state"] = "partial"
        record["failure"] = str(exc)
        record["results"] = {key: {"reason": "Excluded by administrator"} for key in exclude}
        affected = set()
        try:
            cache.reload_from_db()
            if cache.library_id != plan["library"]:
                raise ValueError("Library identity changed")
        except Exception:
            for bid in before:
                record["results"][str(bid)] = {"reason": "Could not verify series after failed write"}
        else:
            for bid, old in before.items():
                try:
                    actual = _current(cache, bid, plan["books"][str(bid)]["uuid"])
                    if actual != (old, indices[bid]):
                        affected.add(bid)
                    record["results"][str(bid)] = {"actual": actual[0], "actual_index": actual[1]}
                except Exception:
                    record["results"][str(bid)] = {"reason": "Could not read actual series"}
        journal.write(record)
        if affected:
            queue_metadata(cache, affected)
        raise
    if action == "apply":
        record["applied_books"] = sorted(selected)
    record["state"] = "applied" if action == "apply" else "undone"
    journal.write(record)
    return set(changed)


# What: Script entry: open the library, run, close.
def main():
    from calibre.constants import numeric_version
    from calibre.db.backend import DB
    from calibre.db.cache import Cache

    action, library, config_dir, record_id, version, exclude = sys.argv[1:]
    if ".".join(map(str, numeric_version)) != version:
        raise ValueError("Installed Calibre does not match CALIBRE_RELEASE")
    journal = AssignmentJournal(Path(config_dir))
    with journal.locked():
        cache = Cache(DB(library))
        try:
            cache.init()
            changed = execute(cache, journal, journal.read(record_id), action,
                              json.loads(exclude))
            queue_metadata(cache, changed)
        finally:
            cache.close()


if __name__ == "__main__":
    try:
        main()
    except ValueError as exc:
        sys.exit(f"mass-assign-series: rejected: {exc}")
