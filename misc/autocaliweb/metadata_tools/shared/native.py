# SPDX-License-Identifier: GPL-3.0-or-later
"""Calibre setter checks and AutoCaliWeb enforcement logs.

What: Helpers for the native scripts: series name handling, checks
      against Calibre's own value adapter, and change logs for ACW's
      metadata enforcer.
When: Runs inside the native script during apply and undo.
How:  Works on a Calibre cache object and writes log files into the
      addon's metadata_change_logs directory.
Where: metadata_tools/shared; imported by the tools' native scripts.
"""

from datetime import datetime
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import tempfile


# Calibre db.write.get_series_values reads a trailing numeric bracket as an index.
_SERIES_INDEX = re.compile(r"(.*)\s+\[([.0-9]+)\]$")


# What: Keeps a bracket number in a series name literal.
def _series_input(name, index):
    """Keep a literal series name and its separate number in Calibre's setter."""
    match = _SERIES_INDEX.match(name.strip())
    if not match:
        return name
    try:
        float(match.group(2))
    except ValueError:
        return name
    number = Decimal(str(index))
    if not number.is_finite():
        raise ValueError("Invalid series index")
    # Calibre's name parser only accepts non-negative numbers. Its separate
    # series_index setter can restore a negative index after the name write.
    return f"{name} [{max(number, Decimal(0)).copy_abs():f}]"


# What: True when names differ only by letter case.
def _has_case_duplicates(cache, field):
    """Use one native lookup for the whole field, not a scan per name."""
    names = cache.get_id_map(field)
    resolved = cache.get_item_ids(field, names.values())
    return any(resolved[name] != i for i, name in names.items())


# What: Rejects values Calibre's adapter would change.
def _require_exact_setter(cache, field, values):
    """Reject writes that Calibre's own value adapter would normalize."""
    adapter = cache.fields[field].writer.adapter
    expected = tuple(values) if field in ("tags", "authors") else values[0]
    if adapter(expected) != expected:
        raise ValueError("Calibre cannot preserve the reviewed metadata spelling")


# What: Writes the change logs ACW's enforcer consumes.
def queue_metadata(cache, ids):
    """Emit the same change logs consumed by ACW's metadata enforcer."""
    directory = Path(os.environ.get("ACW_INSTALL_DIR", "/opt/autocaliweb")) / "metadata_change_logs"
    for bid in ids:
        try:
            # ACW v0.12.13's enforcer handles EPUB and AZW3 only.
            if not {"EPUB", "AZW3"}.intersection(cache.formats(bid)):
                continue
            event = {"title": cache.field_for("title", bid),
                     "authors": " & ".join(cache.field_for("authors", bid))}
            name = f"{datetime.now():%Y%m%d%H%M%S}-{bid}.json"
            fd, temp = tempfile.mkstemp(prefix=".metadata-cleanup-", dir=directory)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as file:
                    json.dump(event, file, ensure_ascii=False)
                os.replace(temp, directory / name)
            finally:
                if os.path.exists(temp):
                    os.unlink(temp)
        except (OSError, ValueError, TypeError) as exc:
            print(f"metadata-cleanup: enforcement log for book {bid}: {exc}", flush=True)
