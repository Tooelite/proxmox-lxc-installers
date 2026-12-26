# SPDX-License-Identifier: GPL-3.0-or-later
"""Launch a native Calibre script using ACW's configured paths.

What: Runs the addon's native scripts with the calibre-debug binary
      and the library paths that ACW itself uses.
When: Called when an admin applies or undoes a change set.
How:  Builds the command line, points Calibre at ACW's database and
      library, and passes the installed Calibre release to the script.
Where: metadata_tools/shared; used by the shared tool routes.
"""

import os
from pathlib import Path
import subprocess


# What: One native Calibre run for an action on one record.
def run_native(config, script, action, directory, record_id, *, library=None, env=None, extra=()):
    """Use the installed binary and split-library handling of ACW ingest."""
    binary = Path(config.config_binariesdir) / "calibre-debug"
    if not binary.is_file() or not os.access(binary, os.X_OK):
        raise ValueError("Configured calibre-debug executable not found")
    database = Path(config.config_calibre_dir) / "metadata.db"
    library = Path(library if library is not None else config.get_book_path())
    if not database.is_file() or not library.is_dir():
        raise ValueError("Configured library is unavailable")
    marker = Path(os.environ.get("ACW_INSTALL_DIR", "/opt/autocaliweb")) / "CALIBRE_RELEASE"
    version = marker.read_text().strip().removeprefix("v")
    env = os.environ.copy() if env is None else env.copy()
    env["CALIBRE_OVERRIDE_DATABASE_PATH"] = str(database)
    return subprocess.run([str(binary), "-e", str(script), "--", action,
                           str(library), str(directory), record_id, version, *extra],
                          env=env, check=True, capture_output=True, text=True)
