# SPDX-License-Identifier: GPL-3.0-or-later
"""Executed by the installed calibre-debug, not ACW's Python interpreter.

What: The native script: performs and undoes merges and batches with
      Calibre's own API, never with direct SQL.
When: Started by merge.py when an admin applies or undoes, and by
      ACW when a book is imported.
How:  Snapshots book values, checks identities, spellings and owners,
      writes through Calibre's setters, records per-book results and
      queues enforcement logs.
Where: metadata_tools/metadata_cleanup/native.py.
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

from ..shared.native import (
    _SERIES_INDEX, _has_case_duplicates, _require_exact_setter, _series_input, queue_metadata,
)
from .journal import Journal
from .rules import map_values, merge_rules

FIELDS = {"tags": "tags", "authors": "authors", "series": "series",
          "publishers": "publisher"}


# What: A book's current values plus data needed for undo.
def _snapshot(cache, field, plan):
    """Read the real book values and keep the extra data needed for undo."""
    result = {}
    for key, book in plan["books"].items():
        bid = int(key)
        if cache.field_for("uuid", bid) != book["uuid"]:
            raise ValueError("Book identity changed")
        ids = list(cache.field_ids_for(field, bid))
        values = [cache.get_item_name(field, i) for i in ids]
        result[key] = {"ids": ids, "values": values}
        if field == "authors":
            result[key]["author_sort"] = cache.field_for("author_sort", bid)
        if field == "series":
            result[key]["series_index"] = cache.field_for("series_index", bid)
    return result


# What: Display spelling of one value.
def _name(field, value):
    return value.replace("|", ",") if field == "authors" else value


# What: Native rename of reviewed spellings, with case guard.
def _rename_reviewed(cache, field, mapping, restriction):
    if restriction is None:
        cache.rename_items(field, mapping, change_index=False)
        return
    if field == "series" and any(_SERIES_INDEX.match(name.strip()) for name in mapping.values()):
        # Restricted renames use set_field internally. Supply the actual
        # series index explicitly so a literal bracket remains in the name.
        series = {bid: name for i, name in mapping.items()
                  for bid in cache.books_for_field(field, i) & restriction}
        indices = {bid: cache.field_for("series_index", bid) for bid in series}
        cache.set_field(field, {bid: _series_input(name, indices[bid]) for bid, name in series.items()})
        negative = {bid: index for bid, index in indices.items() if index < 0}
        if negative:
            cache.set_field("series_index", negative)
        return
    cache.rename_items(field, mapping, change_index=False, restrict_to_book_ids=restriction)


# What: Restores saved values, then verifies the result.
def _restore(cache, field, plan, record):
    """Restore the saved book values with Calibre, then check the result."""
    before = record["before"]
    multiple = field in ("tags", "authors")
    values = {int(k): (v["values"] if multiple else v["values"][0])
              for k, v in before.items()}
    if field == "series":
        values = {int(k): _series_input(v["values"][0], v["series_index"]) for k, v in before.items()}
    cache.set_field(field, values, allow_case_change=False)
    if field == "authors":
        cache.set_sort_for_authors({cache.get_item_id(field, n): sort
                                   for n, sort in record["author_sorts"].items()})
        cache.set_field("author_sort", {int(k): v["author_sort"] for k, v in before.items()})
    if field == "series":
        cache.set_field("series_index", {int(k): v["series_index"] for k, v in before.items()})
    restored = _snapshot(cache, field, plan)
    def comparable(entry):
        data = {k: v for k, v in entry.items() if k != "ids"}
        if field == "tags":
            data["values"] = sorted(data["values"])
        return data
    if any(comparable(restored[k]) != comparable(v) for k, v in before.items()):
        raise ValueError("Calibre did not restore the reviewed values")


# What: One direct merge or its undo, via Calibre's API.
def execute(cache, journal, record, action, version, remember=False, exclude=()):
    """Use Calibre's own category merge and field setters (no SQL writes)."""
    plan = record["plan"]
    if "groups" in plan:
        return execute_saved_rules(cache, journal, record, action, version, exclude, remember)
    field = FIELDS[plan["field"]]
    if cache.library_id != plan["library"]:
        raise ValueError("Library identity changed")
    target, sources = plan["target"], plan["sources"]
    names = {int(i): _name(field, v["name"]) for i, v in plan["entities"].items()}
    current = _snapshot(cache, field, plan)
    if action == "apply":
        if record["state"] != "proposed":
            raise ValueError("Change set is not proposed")
        undoable = plan.get("undoable", True)
        winner = cache.get_item_id(field, names[target])
        for i, name in names.items():
            resolved = cache.get_item_id(field, name)
            if (cache.get_item_name(field, i) != name or resolved not in names
                    or (undoable and resolved != i)):
                raise ValueError("Calibre category identity changed or is ambiguous")
        if cache.books_for_field(field, target) != set(plan["target_books"]):
            raise ValueError("Target associations changed")
        for source in sources:
            expected = {int(k) for k, b in plan["books"].items() if source in b["before"]}
            if cache.books_for_field(field, source) != expected:
                raise ValueError("Source associations changed")
        # A case-insensitive lookup can select a different surviving ID.
        # Calibre owns that identity; the selected spelling is restored below.
        removed = [i for i in names if i != winner]
        for i in removed:
            if cache.link_for(field, i) or cache.notes_for(field, i):
                raise ValueError("Source category contains a link or note")
        separator = "&" if field == "authors" else "," if field == "tags" else None
        if separator and (separator in names[target] or names[target].strip() != names[target]):
            raise ValueError("Select a target without surrounding whitespace or list separators")
        for key, entry in current.items():
            if sorted(entry["ids"]) != plan["books"][key]["before"]:
                raise ValueError("Book metadata changed")
        if remember:
            current_rules = journal.read_rules(cache.library_id).get(plan["field"], [])
            updated_rules = merge_rules(plan["field"], current_rules,
                                        [names[i] for i in sources], names[target])
        record["before"] = current
        record["calibre_version"] = version
        if field == "authors" and undoable:
            record["author_sorts"] = {names[i]: row["sort"]
                                      for i, row in cache.author_data(sources).items()}
        record["state"] = "incomplete"
        journal.write(record)
        cache.rename_items(field, {i: names[winner] for i in removed}, change_index=False)
        if names[winner] != names[target]:
            cache.rename_items(field, {winner: names[target]}, change_index=False)
        if (cache.get_item_name(field, winner) != names[target] or
                cache.books_for_field(field, winner) != set(plan["target_books"]) | set(map(int, plan["books"]))):
            raise ValueError("Calibre did not produce the reviewed target")
        after = _snapshot(cache, field, plan)
        for key, entry in after.items():
            expected = [winner if i == target else i for i in plan["books"][key]["after"]]
            if sorted(entry["ids"]) != sorted(expected):
                raise ValueError("Calibre did not produce the reviewed merge")
        record["after"] = after
        record["state"] = "applied"
    elif action == "undo":
        if not plan.get("undoable", True) or record["state"] != "applied":
            raise ValueError("Change set is not undoable")
        if current != record["after"]:
            raise ValueError("Book metadata changed")
        if cache.books_for_field(field, target) != set(plan["target_books"]) | set(map(int, plan["books"])):
            raise ValueError("Target associations changed")
        if any(cache.get_item_id(field, names[i]) is not None for i in sources):
            raise ValueError("Source category has been recreated")
        # set_field() repairs case duplicates throughout the field. Refuse an
        # otherwise unrelated repair in an undo operation.
        if _has_case_duplicates(cache, field):
            raise ValueError("Resolve case-only duplicates before undo")
        for entry in record["before"].values():
            _require_exact_setter(cache, field, entry["values"])
        record["state"] = "incomplete"
        journal.write(record)
        _restore(cache, field, plan, record)
        record["state"] = "undone"
    else:
        raise ValueError("Invalid operation")
    journal.write(record)
    if action == "apply" and remember:
        try:
            journal.write_rules(cache.library_id, plan["field"], updated_rules)
        except OSError as exc:
            print(f"metadata-cleanup: rule save: {exc}", flush=True)
    affected = set(map(int, plan["books"]))
    if action == "apply" and not plan.get("undoable", True):
        affected.update(plan["target_books"])
    return affected


# What: Groups of books that share one snapshot.
def _components(plan, excluded=()):
    """Group changes that must share one before/after snapshot."""
    selected = set(plan["books"]) - set(excluded)
    pending = []
    for target, ids in plan["groups"].items():
        # An unchanged or excluded book must not connect independent groups.
        # The native merge still validates all category owners before writing.
        owners = {str(b) for i in ids for b in plan["entities"][str(i)]["books"]} & selected
        targets = {target}
        for other_targets, other_owners in pending[:]:
            if owners & other_owners:
                targets.update(other_targets)
                owners.update(other_owners)
                pending.remove((other_targets, other_owners))
        pending.append((targets, owners))
    return [(sorted(targets), sorted(owners)) for targets, owners in pending]


# What: The plan slice for one component.
def _part(plan, component):
    """Use only the books belonging to this group for its snapshots."""
    return dict(plan, books={k: plan["books"][k] for k in component["books"]})


# What: Owner checks and rename calls for one component.
def _apply_component(cache, field, plan, component):
    """Check category owners and prepare native rename calls; do not write yet."""
    selected = set(map(int, component["books"]))
    entities = plan["entities"]
    work, recase = [], {}
    undoable = True
    for target in component["targets"]:
        ids = plan["groups"][target]
        names = {i: entities[str(i)]["name"] for i in ids}
        owners = {i: set(entities[str(i)]["books"]) for i in ids}
        if any(cache.get_item_name(field, i) != names[i] or
               cache.books_for_field(field, i) != owners[i] for i in ids):
            raise ValueError("Category associations changed; preview again")
        sources = {i for i in ids if names[i] != target and owners[i] & selected}
        if not sources:
            continue
        winner = cache.get_item_id(field, target)
        if winner is not None and winner not in ids:
            raise ValueError("Calibre category identity is ambiguous")
        resolved = {i: cache.get_item_id(field, names[i]) for i in ids}
        if any(value not in ids for value in resolved.values()):
            raise ValueError("Calibre category identity is ambiguous")
        duplicate_case = (len({name.casefold() for name in names.values()}) != len(ids)
                          or any(i != value for i, value in resolved.items()))
        partial = any(owners[i] - selected for i in sources)
        if winner is not None and names[winner] != target and owners[winner] - selected:
            raise ValueError("Case change requires all books sharing the category")
        if duplicate_case and partial:
            raise ValueError("Case-only duplicates require all books sharing the categories")
        if duplicate_case and any(cache.link_for(field, i) or cache.notes_for(field, i)
                                  for i in ids if i != winner):
            raise ValueError("Source category contains a link or note")
        if partial and _has_case_duplicates(cache, field):
            raise ValueError("Resolve case-only duplicates before a partial merge")
        if partial:
            # Partial category changes use Calibre's field setter. Check the
            # whole book, since even unrelated legacy values could be changed.
            for i in sources:
                if owners[i] <= selected and not (field == "series" and _SERIES_INDEX.match(target.strip())):
                    continue
                for bid in owners[i] & selected:
                    values = [target if item == i else cache.get_item_name(field, item)
                              for item in cache.field_ids_for(field, bid)]
                    _require_exact_setter(cache, field, values)
        for i in sources:
            if not (owners[i] - selected) and (i != winner or names[i].casefold() != target.casefold()):
                if cache.link_for(field, i) or cache.notes_for(field, i):
                    raise ValueError("Source category contains a link or note")
        if duplicate_case:
            if len({name.casefold() for name in names.values()}) == len(ids):
                raise ValueError("Calibre resolves these spellings ambiguously; use an individual merge")
            undoable = False
        elif winner is not None and names[winner] != target:
            # One existing spelling is merely re-cased, not recreated on undo.
            recase[target] = names[winner]
        if partial:
            # Calibre can move only the selected books to another category.
            work.append(({i: target for i in sorted(sources)}, selected))
        else:
            if winner is None:
                # Rename one source first when the canonical category is new.
                winner = next((i for i in sorted(sources)
                               if cache.get_item_id(field, names[i]) == i), None)
                if winner is None:
                    raise ValueError("Calibre category identity is ambiguous")
                work.append(({winner: target}, None))
                current_name = target
            else:
                current_name = names[winner]
            removed = {i: current_name for i in sorted(sources | ({i for i in ids if duplicate_case} - {winner}))
                       if i != winner}
            if removed:
                work.append((removed, None))
            if current_name != target:
                work.append(({winner: target}, None))
    component["recase"] = recase
    component["undoable"] = undoable
    return work


# What: Undo that spares later edits and shared spellings.
def _prepare_undo(cache, field, plan, component):
    """Make sure undo will not overwrite later edits or shared spellings."""
    current = _snapshot(cache, field, plan)
    if current != component["after"]:
        raise ValueError("Book metadata changed")
    if _has_case_duplicates(cache, field):
        raise ValueError("Resolve case-only duplicates before undo")
    for entry in component["before"].values():
        _require_exact_setter(cache, field, entry["values"])
    selected = set(map(int, plan["books"]))
    recase = component.get("recase", {})
    for target, old in recase.items():
        winner = cache.get_item_id(field, target)
        if (winner is None or cache.get_item_name(field, winner) != target
                or cache.books_for_field(field, winner) - selected
                or cache.get_item_id(field, old) != winner):
            raise ValueError("Shared spelling changed since application")
    for entry in component["before"].values():
        for name in entry["values"]:
            existing = cache.get_item_id(field, name)
            if existing is not None:
                actual = cache.get_item_name(field, existing)
                if actual != name and recase.get(actual) != name:
                    raise ValueError("Source category has a conflicting spelling")
    for target in component["targets"]:
        if target in recase:
            continue
        winner = cache.get_item_id(field, target)
        if winner is not None and cache.books_for_field(field, winner) <= selected:
            # A new target can disappear on undo; never discard a new note/link.
            if all(plan["entities"][str(i)]["name"] != target for i in plan["groups"][target]):
                if cache.link_for(field, winner) or cache.notes_for(field, winner):
                    raise ValueError("Target category now contains a link or note")
    restore = dict(component)
    if field == "authors":
        restore["author_sorts"] = {name: sort for name, sort in component.get("author_sorts", {}).items()
                                   if cache.get_item_id(field, name) is None or name in recase.values()}
    return restore


# What: The reviewed batch, with a result per book.
def _apply_saved_rules(cache, journal, record, field, version, exclude):
    """Apply the reviewed batch, recording each book's result."""
    plan = record["plan"]
    affected = set()
    if record["state"] != "proposed":
        raise ValueError("Change set is not proposed")
    # Selected groups use exact IDs and do not depend on permanent mappings.
    # Saved-rule batches still require the same rules as their preview.
    if "rules" in plan and journal.read_rules(cache.library_id).get(plan["field"], []) != plan["rules"]:
        raise ValueError("Saved mappings or metadata changed; preview again")
    excluded = set(map(str, exclude))
    if not excluded <= plan["books"].keys():
        raise ValueError("Unknown excluded book")
    record["components"] = []
    record["results"] = {key: {"state": "skipped", "reason": "Excluded by administrator"}
                         for key in excluded}
    # Save the change set before the first native write.
    record["state"] = "incomplete"
    record["calibre_version"] = version
    journal.write(record)
    cache_ok = True
    for targets, keys in _components(plan, excluded):
        if not keys:
            continue
        if not cache_ok:
            for key in keys:
                record["results"][key] = {"state": "skipped", "reason": "Calibre cache could not be reloaded after a failed write"}
            continue
        component = {"targets": targets, "books": keys, "state": "incomplete"}
        record["components"].append(component)
        part = _part(plan, component)
        started = False
        try:
            current = _snapshot(cache, field, part)
            if any(sorted(entry["ids"]) != plan["books"][key]["before"]
                   or sorted(entry["values"]) != plan["books"][key]["old_names"]
                   for key, entry in current.items()):
                raise ValueError("Book metadata changed; preview again")
            work = _apply_component(cache, field, plan, component)
            component["before"] = current
            if field == "authors" and component["undoable"]:
                ids = [i for target in targets for i in plan["groups"][target]]
                component["author_sorts"] = {plan["entities"][str(i)]["name"]: row["sort"]
                                             for i, row in cache.author_data(ids).items()}
            journal.write(record)
            started = True
            for mapping, restriction in work:
                _rename_reviewed(cache, field, mapping, restriction)
            after = _snapshot(cache, field, part)
            if any(sorted(entry["values"]) != plan["books"][key]["new_names"]
                   for key, entry in after.items()):
                raise ValueError("Calibre did not produce the reviewed changes")
            component["after"] = after
            component["state"] = "applied"
            affected.update(map(int, keys))
            if not component["undoable"]:
                affected.update(b for target in targets for i in plan["groups"][target]
                                for b in plan["entities"][str(i)]["books"])
            for key in keys:
                record["results"][key] = {"state": "applied", "undoable": component["undoable"]}
        except Exception as exc:
            component["state"] = "failed" if started else "skipped"
            reason = str(exc)
            if started:
                # Reload Calibre's own cache after a failed native write;
                # report actual values rather than claiming atomic rollback.
                try:
                    cache.reload_from_db()
                    actual = _snapshot(cache, field, part)
                    for key, entry in actual.items():
                        if entry != current[key]:
                            affected.add(int(key))
                    component["actual"] = actual
                except Exception:
                    cache_ok = False
                    reason += "; current metadata could not be verified"
            for key in keys:
                result = {"state": component["state"], "reason": reason}
                if key in component.get("actual", {}):
                    result["actual"] = component["actual"][key]["values"]
                    if component["actual"][key] != current[key]:
                        result["state"] = "changed before failure"
                record["results"][key] = result
        journal.write(record)
    record["state"] = "applied" if any(c["state"] == "applied" for c in record["components"]) else "failed"
    return affected


# What: Undo of succeeded groups only.
def _undo_saved_rules(cache, journal, record, field):
    """Undo successful groups without touching skipped or failed ones."""
    plan = record["plan"]
    affected = set()
    if record["state"] != "applied":
        raise ValueError("Change set is not undoable")
    if "components" not in record:
        # Existing RC2 history used a single snapshot.
        record["components"] = [dict(targets=list(plan["groups"]), books=list(plan["books"]),
                                      state="applied", undoable=plan["undoable"],
                                      before=record["before"], after=record["after"],
                                      author_sorts=record.get("author_sorts", {}))]
        record["results"] = {key: {"state": "applied", "undoable": plan["undoable"]}
                             for key in plan["books"]}
    cache_ok = True
    for component in record["components"]:
        if not cache_ok or component["state"] != "applied" or not component.get("undoable"):
            continue
        part = _part(plan, component)
        started = False
        try:
            restore = _prepare_undo(cache, field, part, component)
            component["state"] = "undoing"
            journal.write(record)
            started = True
            for target, old in component.get("recase", {}).items():
                cache.rename_items(field, {cache.get_item_id(field, target): old}, change_index=False)
            _restore(cache, field, part, restore)
        except Exception as exc:
            reason = str(exc)
            component["state"] = "applied"
            actual = {}
            if started:
                try:
                    cache.reload_from_db()
                    actual = _snapshot(cache, field, part)
                    if actual != component["after"]:
                        component["state"] = "undo failed"
                        affected.update(int(k) for k, entry in actual.items()
                                        if entry != component["after"][k])
                except Exception:
                    cache_ok = False
                    component["state"] = "undo failed"
                    reason += "; current metadata could not be verified"
            for key in component["books"]:
                result = {"state": "undo failed", "reason": reason}
                if key in actual:
                    result["actual"] = actual[key]["values"]
                    if actual[key] != component["after"][key]:
                        result["state"] = "changed before undo failure"
                record["results"][key] = result
        else:
            component["state"] = "undone"
            affected.update(map(int, component["books"]))
            for key in component["books"]:
                record["results"][key] = {"state": "undone"}
        journal.write(record)
    if not any(c["state"] == "applied" and c.get("undoable") for c in record["components"]):
        record["state"] = "undone" if all(c["state"] in ("undone", "skipped") for c in record["components"]) else "partial"
    return affected


# What: One batch action, with the final status saved.
def execute_saved_rules(cache, journal, record, action, version, exclude=(), remember=False):
    """Check the library, run the batch action and save its final status."""
    plan = record["plan"]
    field = FIELDS[plan["field"]]
    if cache.library_id != plan["library"]:
        raise ValueError("Library identity changed")
    if action == "apply":
        if remember:
            if not plan.get("single_merge") or exclude:
                raise ValueError("Mappings require an individual merge")
            target, ids = next(iter(plan["groups"].items()))
            names = [plan["entities"][str(i)]["name"] for i in ids
                     if plan["entities"][str(i)]["name"] != target]
            updated_rules = merge_rules(plan["field"], journal.read_rules(cache.library_id).get(plan["field"], []),
                                        names, target)
        affected = _apply_saved_rules(cache, journal, record, field, version, exclude)
        if remember and record["state"] == "applied":
            try:
                journal.write_rules(cache.library_id, plan["field"], updated_rules)
            except OSError as exc:
                print(f"metadata-cleanup: rule save: {exc}", flush=True)
    elif action == "undo":
        affected = _undo_saved_rules(cache, journal, record, field)
    else:
        raise ValueError("Invalid operation")
    record["undoable"] = any(c["state"] == "applied" and c.get("undoable") for c in record["components"])
    journal.write(record)
    return affected


# What: Saved mappings applied to one new book.
def apply_ingest(cache, journal, book_id, protected):
    """Apply saved mappings to the new book after ACW fetched its metadata."""
    value_map = journal.read_rules(cache.library_id)
    changed = set()
    for field, native in FIELDS.items():
        rules = value_map.get(field, [])
        if not rules:
            continue
        ids = cache.field_ids_for(native, book_id)
        values = [cache.get_item_name(native, i) for i in ids]
        mapped = map_values(values, rules, protected if field == "tags" else ())
        if mapped == values:
            continue
        # The native setter repairs pre-existing case duplicates across the
        # whole field. Do not repair unrelated books during an ingest.
        if _has_case_duplicates(cache, native):
            print(f"metadata-cleanup: skipped {field} with case duplicates", flush=True)
            continue
        # A category shared with another book keeps its existing spelling.
        # Only recase categories belonging exclusively to the imported book.
        for index, name in enumerate(mapped):
            category = cache.get_item_id(native, name)
            if category is not None and cache.books_for_field(native, category) - {book_id}:
                mapped[index] = cache.get_item_name(native, category)
        mapped = list(dict.fromkeys(mapped))
        if mapped != values:
            try:
                _require_exact_setter(cache, native, mapped)
            except ValueError as exc:
                print(f"metadata-cleanup: skipped {field}: {exc}", flush=True)
                continue
            value = mapped if field in ("tags", "authors") else mapped[0]
            restore_index = None
            if field == "series":
                index = cache.field_for("series_index", book_id)
                try:
                    encoded = _series_input(value, index)
                except ValueError as exc:
                    print(f"metadata-cleanup: skipped series: {exc}", flush=True)
                    continue
                if encoded != value and index < 0:
                    restore_index = index
                value = encoded
            changed.update(cache.set_field(native, {book_id: value}, allow_case_change=True))
            if restore_index is not None:
                changed.update(cache.set_field("series_index", {book_id: restore_index}))
    return changed


# What: Script entry: open the library, run, close.
def main():
    from calibre.constants import numeric_version
    from calibre.db.backend import DB
    from calibre.db.cache import Cache

    action, library, history, record_id, version, *extra = sys.argv[1:]
    if ".".join(map(str, numeric_version)) != version:
        raise ValueError("Installed Calibre does not match CALIBRE_RELEASE")
    journal = Journal(history)
    # Serialize this addon's changes. The native API owns library writes.
    with journal.locked():
        cache = Cache(DB(library))
        try:
            cache.init()
            if action == "ingest":
                affected = apply_ingest(cache, journal, int(record_id), json.loads(extra[0]))
            else:
                affected = execute(cache, journal, journal.read(record_id), action, list(numeric_version),
                                   remember=action == "apply" and extra == ["remember"],
                                   exclude=json.loads(extra[1]) if extra[:1] == ["exclude"] else ())
            queue_metadata(cache, affected)
        finally:
            cache.close()


if __name__ == "__main__":
    try:
        main()
    except ValueError as exc:
        sys.exit(f"metadata-cleanup: rejected: {exc}")
