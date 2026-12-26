# SPDX-License-Identifier: GPL-3.0-or-later
"""Apply cleanup mappings to incoming AutoCaliWeb metadata.

What: The ingest hook: applies saved mappings when ACW writes or
      imports metadata, without ever breaking the import.
When: Called at ACW's native edit and upload entry points.
How:  Looks up folded names in the saved rules, keeps the spelling of
      existing shared categories, skips protected tags and always
      falls back to the original values on any problem.
Where: metadata_tools/metadata_cleanup/acw.py; imported by the pinned
       ACW patch via the stable import at metadata_tools/acw.py.
"""

# What: Tags used by ACW access filters, off-limits for rules.
def protected_tags(config, ub):
    """Keep tags used by ACW access filters out of automatic cleanup."""
    names = config.list_allowed_tags() + config.list_denied_tags()
    for user in ub.session.query(ub.User):
        names.extend(user.list_allowed_tags())
        names.extend(user.list_denied_tags())
    return frozenset(name.casefold() for name in names if name)


# What: Incoming values with saved mappings applied.
def map_incoming(field, values, existing=()):
    """Apply saved mappings at ACW's native edit/upload entry points.

    Keep the spelling of existing shared categories: ACW's setters can
    otherwise rename the category globally while editing a single book.
    A rule-store failure must not discard incoming metadata.
    """
    from pathlib import Path
    from ... import calibre_db, cli_param, config, db, logger, ub
    from .journal import Journal
    from ..shared.acw import library_id
    from .rules import fold, _lookup

    original = list(values)
    try:
        if config.config_use_google_drive:
            return original
        journal = Journal(Path(cli_param.settings_path).resolve().parent / "metadata_cleanup_history")
        if not (journal.directory / "value-map.json").is_file():
            return original
        session = calibre_db.session
        with session.no_autoflush:
            rules = journal.read_rules(library_id(session, db)).get(field, [])
            if not rules:
                return original
            protected = protected_tags(config, ub) if field == "tags" else ()
            lookup = _lookup(rules, protected)
            # Saving an existing book must not silently apply rules to old values.
            existing = set(existing)
            mapped = [name if name in existing else lookup.get(fold(name), name) for name in original]
            if mapped == original:
                return original
            changed_targets = {target for name, target in zip(original, mapped) if name != target}
            model = getattr(db, field.capitalize())
            spellings = {}
            for name, in session.query(model.name):
                name = name.replace("|", ",") if field == "authors" else name
                spellings.setdefault(name.casefold(), set()).add(name)
            # Do not recase unrelated values or introduce global renames.
            result = []
            for name in mapped:
                if name in changed_targets:
                    matches = spellings.get(name.casefold(), set())
                    if len(matches) > 1:
                        return original  # ambiguous shared category
                    if matches:
                        name = next(iter(matches))
                result.append(name)
            return list(dict.fromkeys(result))
    except Exception as exc:
        logger.create().warning(f"Could not apply metadata cleanup mappings: {exc}")
        return original
