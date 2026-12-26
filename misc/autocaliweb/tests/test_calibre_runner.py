"""Contract tests for the shared native Calibre launcher and ingest hook.

What: Checks how the tools start the real Calibre binary for native
      operations and automatic ingest: the command line, the
      environment, and the checks that reject broken installations.
When: Runs with the local regression suite, after every change to the
      shared launcher or the ingest wrapper.
How:  Each test builds a fake installation with a dummy binary and a
      mocked process runner, calls the launcher, and compares the
      recorded command line and environment.
Where: Part of the metadata tools test suite in misc/autocaliweb/tests;
       runs without a real Calibre installation.
"""
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from metadata_tools.shared.calibre_runner import run_native
from metadata_tools.metadata_cleanup.journal import Journal
from metadata_tools.metadata_cleanup.merge import _run_native, apply_ingest_rules


class CalibreRunnerTest(unittest.TestCase):
    # What: Suite for run_native and the ingest wrapper; the mock
    #      records every launch instead of running a real binary.

    def setUp(self):
        # How: Build a temporary fake installation: a dummy
        #      calibre-debug binary, a library, a database file, a
        #      release marker and a config object; then replace the
        #      process runner with a mock.
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.binary = self.root / "calibre-debug"
        self.binary.touch()
        self.binary.chmod(0o755)
        self.library = self.root / "books"
        self.library.mkdir()
        self.database = self.root / "metadata.db"
        self.database.touch()
        (self.root / "CALIBRE_RELEASE").write_text("v9.21.0\n")
        self.config = SimpleNamespace(config_binariesdir=str(self.root),
                                      config_calibre_dir=str(self.root),
                                      get_book_path=lambda: str(self.library),
                                      config_use_google_drive=False)
        self.journal = Journal(self.root / "metadata_cleanup_history")
        environment = patch.dict(os.environ, {"ACW_INSTALL_DIR": str(self.root)})
        environment.start()
        self.addCleanup(environment.stop)
        process = patch("metadata_tools.shared.calibre_runner.subprocess.run", return_value=Mock(stdout=""))
        self.run = process.start()
        self.addCleanup(process.stop)

    def test_existing_cleanup_entry_point(self):
        # What: The cleanup merge launches its native script with the
        #      binary, the library, the history directory, the record
        #      id, the Calibre version and extra arguments, and sets
        #      the database override in the environment.
        _run_native("apply", "record", self.config, self.journal, extra=["remember"])
        arguments = self.run.call_args.args[0]
        self.assertEqual(arguments[:2], [str(self.binary), "-e"])
        self.assertEqual(Path(arguments[2]).parent.name, "metadata_cleanup")
        self.assertEqual(arguments[3:], ["--", "apply", str(self.library),
                                         str(self.journal.directory), "record", "9.21.0", "remember"])
        self.assertEqual(self.run.call_args.kwargs["env"]["CALIBRE_OVERRIDE_DATABASE_PATH"], str(self.database))
        self.assertTrue(self.run.call_args.kwargs["check"])

    def test_assignment_uses_own_script_and_arguments(self):
        # What: The assignment tool passes its own script path and its
        #      own arguments to the same shared launcher.
        script = Path("metadata_tools/mass_assign_series/native.py")
        run_native(self.config, script, "undo", self.root, "assignment", extra=["[]"])
        self.assertEqual(self.run.call_args.args[0], [str(self.binary), "-e", str(script), "--",
                        "undo", str(self.library), str(self.root), "assignment", "9.21.0", "[]"])

    def test_ingest_wrapper_reads_saved_rules_and_keeps_environment(self):
        # What: The ingest wrapper reads the saved mappings, adds the
        #      protected tags and the library override path to the
        #      call, and leaves the caller's environment unchanged.
        self.journal.write_rules("lib", "tags", [["Source", "Target"]])
        override = self.root / "ingest-library"
        override.mkdir()
        env = {"PATH": "native-path", "CALIBRE_OVERRIDE_DATABASE_PATH": "previous"}
        with patch("metadata_tools.metadata_cleanup.acw.protected_tags", return_value={"Restricted"}):
            apply_ingest_rules(123, self.config, None, self.root / "app.db", override, env)
        args = self.run.call_args.args[0]
        self.assertEqual(args[3:9], ["--", "ingest", str(override),
                                      str(self.journal.directory), "123", "9.21.0"])
        self.assertEqual(json.loads(args[9]), ["Restricted"])
        self.assertEqual(self.run.call_args.kwargs["env"],
                         {"PATH": "native-path", "CALIBRE_OVERRIDE_DATABASE_PATH": str(self.database)})
        self.assertEqual(env["CALIBRE_OVERRIDE_DATABASE_PATH"], "previous")

    def test_ingest_without_mappings_or_disabled_library_does_not_launch(self):
        # What: Without saved mappings, for a Google Drive library, or
        #      without a library id, the ingest hook starts nothing.
        apply_ingest_rules(123, self.config, None, self.root / "app.db", self.library, {})
        self.journal.write_rules("lib", "tags", [["Source", "Target"]])
        self.config.config_use_google_drive = True
        apply_ingest_rules(123, self.config, None, self.root / "app.db", self.library, {})
        self.config.config_use_google_drive = False
        apply_ingest_rules(None, self.config, None, self.root / "app.db", self.library, {})
        self.run.assert_not_called()

    def test_invalid_installed_paths_reject_without_launch(self):
        # What: A binary that is not executable or a missing database
        #      is rejected with a clear error before anything starts.
        self.binary.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "executable"):
            _run_native("apply", "record", self.config, self.journal)
        self.binary.chmod(0o755)
        self.database.unlink()
        with self.assertRaisesRegex(ValueError, "library is unavailable"):
            _run_native("apply", "record", self.config, self.journal)
        self.run.assert_not_called()
