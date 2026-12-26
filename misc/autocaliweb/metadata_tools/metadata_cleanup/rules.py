# SPDX-License-Identifier: GPL-3.0-or-later
"""NextGen-style incoming value maps, independent of merge history.

What: The saved mappings: validation, lookup and the batch plans
      built from rules or from selected categories.
When: Used by the ingest hook, the rule editor and the batch tools.
How:  Folded keys map incoming spellings to one canonical target;
      plans stay pure data until the native script writes them.
Where: metadata_tools/metadata_cleanup; used by acw.py, merge.py and
       the native script.
"""

from ..shared.values import FIELDS, fold


# What: Checks a rule list for one field before storing it.
def clean_rules(field, rules):
    """Validate one-target mappings using NextGen's folded incoming keys."""
    if field not in FIELDS or not isinstance(rules, list):
        raise ValueError("Invalid metadata rules")
    incoming, canonical = {}, {}
    for pair in rules:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError("Invalid metadata rule")
        source, target = pair
        if not all(isinstance(v, str) and v.strip() and fold(v) for v in pair):
            raise ValueError("Source and target must not be empty")
        separator = {"tags": ",", "authors": "&"}.get(field)
        if target != target.strip() or (separator and separator in target):
            raise ValueError("Invalid canonical target")
        key, target_key = fold(source), fold(target)
        if key in incoming:
            raise ValueError(f"Duplicate incoming value: {source}")
        if target_key in canonical and canonical[target_key] != target:
            raise ValueError(f"Conflicting canonical spelling: {target}")
        incoming[key] = target
        canonical[target_key] = target
    # A canonical value cannot simultaneously be redirected elsewhere.
    for key, target in canonical.items():
        if key in incoming and incoming[key] != target:
            raise ValueError(f"Conflicting mapping for canonical value: {target}")
    return [list(pair) for pair in rules]


# What: Lookup table from incoming and canonical keys to targets.
def _lookup(rules, protected=()):
    """Find both incoming spelling variants and the canonical target itself."""
    protected = {fold(value) for value in protected}
    incoming, canonical = {}, {}
    for source, target in rules:
        key, target_key = fold(source), fold(target)
        if {key, target_key} & protected:
            continue
        incoming[key] = target
        canonical[target_key] = target
    return {**canonical, **incoming}


# What: Applies the lookup to one list of values.
def map_values(values, rules, protected=()):
    """One lookup per incoming value, just like NextGen's ValueMap."""
    lookup = _lookup(rules, protected)
    out = []
    for value in values:
        mapped = lookup.get(fold(value), value)
        if mapped not in out:
            out.append(mapped)
    return out


# What: Rules after a merge, with the new target.
def merge_rules(field, current, sources, target):
    """The newly confirmed target supersedes old rules for merged categories."""
    selected = {fold(value) for value in (*sources, target)}
    result = {}
    for source, old_target in current:
        key = fold(source)
        if key in selected:
            continue
        result[key] = [source, target if fold(old_target) in selected else old_target]
    for source in sources:
        result.setdefault(fold(source), [source, target])
    return clean_rules(field, list(result.values()))


# What: The batch plan for all saved rules of one field.
def plan_changes(field, values, rules):
    """Plan all saved mappings for one field, without writing library data."""
    names = {v.id: v.name.replace("|", ",") if field == "authors" else v.name
             for v in values}
    lookup = _lookup(rules)
    mapped = {i: lookup.get(fold(name), name) for i, name in names.items()}
    # Group source and target categories; the native API works with their IDs.
    targets = {mapped[i] for i, name in names.items() if mapped[i] != name}
    groups = {target: [] for target in sorted(targets)}
    for i, target in sorted(mapped.items()):
        if target in groups:
            groups[target].append(i)
    return _plan_batch(values, names, mapped, groups)


# What: The batch plan for explicitly selected categories.
def plan_selected_changes(field, values, selections):
    """Plan explicit category IDs, without matching or storing incoming rules."""
    names = {v.id: v.name.replace("|", ",") if field == "authors" else v.name
             for v in values}
    replacements, groups = {}, {}
    existing_targets = set()
    separator = {"tags": ",", "authors": "&"}.get(field)
    for selection in selections:
        target, sources = selection[:2]
        if target not in names or target in sources or not set(sources) <= names.keys():
            raise ValueError("Invalid selected group")
        name = selection[2] if len(selection) == 3 else names[target]
        if not name or name != name.strip() or (separator and separator in name):
            raise ValueError("Invalid canonical target")
        ids = {target, *sources}
        if name == names[target] and not sources:
            raise ValueError("Select at least one replacement or edit the keep value")
        if len(selection) == 2:
            if any(names[i] == name for i in sources):
                raise ValueError("Invalid selected replacement")
            existing_targets.add(target)
        # Include an existing canonical category in the reviewed associations.
        if len(selection) == 3:
            for i, existing in names.items():
                if existing == name:
                    ids.add(i)
                elif existing.casefold() == name.casefold() and i not in ids:
                    raise ValueError("Keep value matches another spelling. Select that value first.")
        for i in ids:
            if replacements.setdefault(i, name) != name:
                raise ValueError("A spelling has conflicting keep selections")
        groups.setdefault(name, set()).update(ids)
    if (len({names[i] for i in existing_targets}) != len(existing_targets)
            or len({name.casefold() for name in groups}) != len(groups)):
        raise ValueError("Conflicting canonical spelling")
    mapped = {i: replacements.get(i, name) for i, name in names.items()}
    return _plan_batch(values, names, mapped, {name: sorted(ids) for name, ids in groups.items()})


# What: The shared batch plan behind both planning paths.
def _plan_batch(values, names, mapped, groups):
    """Build the same native batch plan for saved rules or selected IDs."""
    selected = {i for ids in groups.values() for i in ids}
    entities = {str(v.id): {"name": names[v.id], "books": sorted(v.books)}
                for v in values if v.id in selected}
    # Build complete before/after values per book, including unrelated values.
    memberships = {}
    for value in values:
        for book in value.books:
            memberships.setdefault(book, []).append(value.id)
    books = {}
    for book, ids in sorted(memberships.items()):
        before = sorted(names[i] for i in ids)
        after = sorted({mapped[i] for i in ids})
        if any(names[i] != mapped[i] for i in ids):
            books[str(book)] = {"before": sorted(ids), "old_names": before, "new_names": after}
    undoable = all(len({names[i].casefold() for i in ids}) == len(ids)
                   for ids in groups.values())
    return {"groups": groups, "entities": entities, "books": books, "undoable": undoable}
