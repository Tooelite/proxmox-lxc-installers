# SPDX-License-Identifier: GPL-3.0-or-later
"""Apply reviewed series number guesses through the installed Calibre API.

What: The native script that applies and undoes guessed series
      numbers inside Calibre, fully checked before any write.
When: Started by the shared routes when an admin applies or undoes.
How:  Runs under calibre-debug with ACW's library; checks identities,
      series names and stored indexes, writes only series_index,
      records the outcome and queues enforcement logs.
Where: metadata_tools/guess_series_numbers/native.py.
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

from ..shared.native import queue_metadata
from .journal import GuessJournal


# What: A book's series name and stored index, by uuid.
def _current(cache, bid, uuid):
    """Identity, exactly one series, and the stored index; numbers only."""
    if cache.field_for("uuid", bid) != uuid:
        raise ValueError("Book identity changed")
    names = sorted(cache.get_item_name("series", i) for i in cache.field_ids_for("series", bid))
    if len(names) != 1:
        raise ValueError("Book series changed; preview again")
    return names[0], cache.field_for("series_index", bid)


# What: One apply or undo, fully checked before any write.
def execute(cache, journal, record, action, exclude=()):
    """Preflight every guessed index before writing; series names never change."""
    plan = record["plan"]
    if plan["field"] != "series_index" or cache.library_id != plan["library"]:
        raise ValueError("Library identity changed")
    if action not in ("apply", "undo") or record["state"] != {"apply": "proposed", "undo": "applied"}[action]:
        raise ValueError("Change set is not ready for this operation")
    if exclude and (action != "apply" or not set(exclude) <= plan["books"].keys()):
        raise ValueError("Invalid excluded books")
    selected = set(plan["books"]) - set(exclude) if action == "apply" else set(record["applied_books"])
    if not selected:
        raise ValueError("No selected books")
    before, wanted = {}, {}
    for key in sorted(selected):
        change = plan["books"][key]
        bid = int(key)
        expected = change["old_index"] if action == "apply" else change["new_index"]
        name, index = _current(cache, bid, change["uuid"])
        if name != change["series"] or index != expected:
            raise ValueError("Book series or series index changed; preview again")
        before[bid] = index
        wanted[bid] = change["new_index"] if action == "apply" else change["old_index"]
    record["state"] = "applying" if action == "apply" else "undoing"
    journal.write(record)
    try:
        changed = cache.set_field("series_index", wanted)
        if set(changed) - set(wanted):
            raise ValueError("Calibre changed unselected books")
        for bid, index in wanted.items():
            name, actual = _current(cache, bid, plan["books"][str(bid)]["uuid"])
            if name != plan["books"][str(bid)]["series"] or actual != index:
                raise ValueError("Calibre did not preserve the reviewed series numbers")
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
            for bid in wanted:
                record["results"][str(bid)] = {"reason": "Could not verify series numbers after failed write"}
        else:
            for bid, old in before.items():
                try:
                    name, actual = _current(cache, bid, plan["books"][str(bid)]["uuid"])
                    if actual != old:
                        affected.add(bid)
                    record["results"][str(bid)] = {"actual_index": actual}
                except Exception:
                    record["results"][str(bid)] = {"reason": "Could not verify series numbers after failed write"}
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
    journal = GuessJournal(Path(config_dir))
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
        sys.exit(f"guess-series-numbers: rejected: {exc}")
