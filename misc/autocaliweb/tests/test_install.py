"""Tests for the inner installer install.py.

What: Checks the patch engine of the addon installer: apply, revert and
      the state classification of an installation, the update path for
      a changed module, the in-place core repatch, and the service
      handling around every operation.
When: Runs with the local regression suite, after every change to
      install.py or to this suite.
How:  Every test builds a fake ACW tree with one core file, a patch
      file and pin data generated on the fly, runs manage or
      manage_services, and checks states, files and service calls.
      Failures are simulated by making os.replace or the patch run
      raise.
Where: Part of the metadata tools test suite in misc/autocaliweb/tests;
       runs without a real ACW checkout and without real services.
"""
import difflib
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import os
import shutil

from install import configure_detector, manage, manage_services, patch_state, require_lxc, service_state


def sha(value):
    # What: Small helper so pin hashes match the real lock format.
    return hashlib.sha256(value.encode()).hexdigest()


class DetectorTest(unittest.TestCase):
    # Mirror both v0.12.13 call forms so the test exercises the replacement
    # against SQLite without importing the full AutoCaliWeb application.
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.script = self.root / "scripts/cover_enforcer.py"
        self.script.parent.mkdir()
        self.script.write_text("""import os, sqlite3
with sqlite3.connect("/config/app.db", timeout=60) as con:
    unicode_names = con.execute("SELECT config_unicode_filename FROM settings").fetchone()[0]
con.close()
con = sqlite3.connect("/config/app.db", timeout=60)
split = con.execute("SELECT config_calibre_split FROM settings").fetchone()[0]
con.close()
""")

    def test_native_config_and_repeat_apply(self):
        import runpy
        import sqlite3
        config = self.root / "native config"
        config.mkdir()
        db = sqlite3.connect(config / "app.db")
        db.execute("CREATE TABLE settings AS SELECT 1 config_unicode_filename, 0 config_calibre_split")
        db.close()
        self.script.chmod(0o750)
        configure_detector(self.root)
        with patch.dict(os.environ, ACW_CONFIG_DIR=str(config)):
            result = runpy.run_path(str(self.script))
        self.assertEqual((result["unicode_names"], result["split"]), (1, 0))
        stat = self.script.stat()
        self.assertEqual(stat.st_mode & 0o777, 0o750)
        # An identical file could still have been replaced on every update.
        # The inode check detects that unnecessary rewrite.
        configure_detector(self.root)
        self.assertEqual(stat.st_ino, self.script.stat().st_ino)

    def test_reject_partial_or_linked_script(self):
        original = self.script.read_text()
        self.script.write_text(original.replace("/config/", "/custom/", 1))
        before = self.script.read_bytes()
        with self.assertRaises(ValueError):
            configure_detector(self.root)
        self.assertEqual(before, self.script.read_bytes())
        target = self.root / "other.py"
        target.write_text(original)
        self.script.unlink()
        self.script.symlink_to(target)
        with self.assertRaises(ValueError):
            configure_detector(self.root)
        self.assertEqual(target.read_text(), original)


class InstallTest(unittest.TestCase):
    # What: Suite for manage(), manage_services() and patch_state(),
    #      the three functions the status and apply paths rely on.

    def setUp(self):
        # How: A fake ACW tree (one core file plus one untouched file
        #      with equal before/after hashes), a project directory
        #      with a tiny module and a matching patch plus pin. The
        #      patch is generated with difflib, so no patch binary is
        #      needed for most tests.
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name)
        self.root = base / "acw"
        self.project = base / "project"
        self.module = self.project / "metadata_tools"
        self.module.mkdir(parents=True)
        (self.module / "__init__.py").write_text("# module\n")
        (self.root / "cps").mkdir(parents=True)
        self.name = "cps/main.py"
        self.original = "before\n"
        self.changed = "after\n"
        (self.root / self.name).write_text(self.original)
        (self.root / "cps/untouched.py").write_text("unchanged\n")
        (self.project / "change.patch").write_text("".join(difflib.unified_diff(
            self.original.splitlines(True), self.changed.splitlines(True),
            fromfile="a/" + self.name, tofile="b/" + self.name)))
        self.pin = {"patch": "change.patch", "files": {
            self.name: {"before_sha256": sha(self.original), "after_sha256": sha(self.changed)},
            "cps/untouched.py": {"before_sha256": sha("unchanged\n"),
                                 "after_sha256": sha("unchanged\n")}}}
        self.installed = self.root / "cps/metadata_cleanup"

    def run_action(self, action):
        # What: Run manage with the prepared tree.
        return manage(self.root, action, self.pin, self.module, self.project)

    def state(self):
        # What: Classify the prepared tree without changing it.
        return patch_state(self.root, self.pin, self.module)

    def test_idempotent(self):
        # What: Apply and revert are idempotent: a second call reports
        #      "unchanged" and changes nothing.
        self.assertEqual(self.state(), "unpatched")
        self.assertEqual(self.run_action("apply"), "applied")
        self.assertEqual(self.state(), "patched")
        self.assertEqual(self.run_action("apply"), "unchanged")
        self.assertEqual(self.run_action("revert"), "reverted")
        self.assertEqual(self.run_action("revert"), "unchanged")

    def test_reapply_after_core_overwrite_with_module_leftover(self):
        # What: If ACW was overwritten by a clean update (core back to
        #      original, module still installed), apply recognizes
        #      "reapply", patches again without touching the module,
        #      and revert later removes the leftover module.
        self.run_action("apply")
        (self.root / self.name).write_text(self.original)
        self.assertEqual(self.state(), "reapply")
        self.assertEqual(self.run_action("apply"), "applied")
        self.assertEqual(self.state(), "patched")
        (self.root / self.name).write_text(self.original)
        self.assertEqual(self.run_action("revert"), "removed leftover module")
        self.assertEqual(self.state(), "unpatched")

    def test_reapply_after_clean_overwrite(self):
        # What: After a fully clean overwrite (no module left), a
        #      fresh apply works like a first install.
        self.run_action("apply")
        (self.root / self.name).write_text(self.original)
        shutil.rmtree(self.installed)
        self.assertEqual(self.state(), "unpatched")
        self.run_action("apply")
        self.assertEqual(self.state(), "patched")

    def test_mixed_and_unknown_core_state(self):
        # What: A core file that matches neither pin side leaves the
        #      tree "unsupported" or "inconsistent", and the installer
        #      refuses instead of guessing.
        (self.root / self.name).write_text(self.changed)
        self.assertEqual(self.state(), "inconsistent")
        (self.root / self.name).write_text("unknown")
        self.assertEqual(self.state(), "unsupported")

    def test_require_lxc(self):
        # What: Only lxc and lxc-libvirt pass the container check;
        #      docker, kvm and no container are rejected.
        from types import SimpleNamespace
        for detected, code in [("lxc", 0), ("lxc-libvirt", 0)]:
            with patch("install.subprocess.run", return_value=SimpleNamespace(stdout=detected, returncode=code)):
                require_lxc()
        for detected, code in [("docker", 0), ("none", 1), ("kvm", 1)]:
            with patch("install.subprocess.run", return_value=SimpleNamespace(stdout=detected, returncode=code)), self.assertRaises(ValueError):
                require_lxc()

    def test_service_lifecycle_and_idempotency(self):
        # What: Services stop before the change and start again after;
        #      an already inactive service is never touched, and an
        #      "unchanged" operation touches no service at all.
        units = ["acw.service", "worker.service", "inactive.service"]
        states = {unit: "active" for unit in units[:2]}
        states[units[2]] = "inactive"
        calls = []
        def command(action, selected):
            calls.append((action, selected))
            for unit in selected:
                states[unit] = "active" if action == "start" else "inactive"
        with patch("install.service_state", side_effect=states.__getitem__), \
                patch("install.service_command", side_effect=command):
            self.assertEqual(manage_services(self.root, "apply", self.pin, units,
                                             self.module, self.project), "applied")
            self.assertEqual(manage_services(self.root, "apply", self.pin, units,
                                             self.module, self.project), "unchanged")
        self.assertEqual(calls, [("stop", tuple(units[:2])), ("start", tuple(units[:2]))])
        self.assertEqual(states[units[2]], "inactive")

    def test_unstable_service_reports_actual_state(self):
        # What: A service not in a stable state (here "activating")
        #      is reported with its exact states instead of being
        #      guessed.
        from types import SimpleNamespace
        with patch("install.subprocess.run", return_value=SimpleNamespace(
                stdout="LoadState=loaded\nActiveState=activating\n")):
            with self.assertRaisesRegex(ValueError, "LoadState=loaded, ActiveState=activating"):
                service_state("autocaliweb.service")

    def test_service_restored_on_safe_failure(self):
        # What: If the operation fails while the state is unchanged,
        #      the previously active services are started again.
        with patch("install.service_state", side_effect=["active", "inactive"]), \
                patch("install.service_command") as call, \
                patch("install.manage", side_effect=OSError("patch failed")):
            with self.assertRaises(OSError):
                manage_services(self.root, "apply", self.pin, ["acw.service"],
                                self.module, self.project)
            self.assertEqual([x.args for x in call.call_args_list],
                             [("stop", ("acw.service",)), ("start", ("acw.service",))])

    def test_service_untouched_on_unsupported_version(self):
        # What: An unsupported or inconsistent installation is
        #      rejected before any service is even inspected.
        (self.root / self.name).write_text("different")
        with patch("install.service_command") as call, \
                patch("install.service_state") as state:
            with self.assertRaises(ValueError):
                manage_services(self.root, "apply", self.pin, ["acw.service"],
                                self.module, self.project)
            call.assert_not_called()
            state.assert_not_called()

    def test_roundtrip(self):
        # What: Apply patches the core and installs the module; revert
        #      restores the original core and removes the module.
        self.run_action("apply")
        self.assertEqual((self.root / self.name).read_text(), self.changed)
        self.assertEqual((self.installed / "__init__.py").read_text(), "# module\n")
        self.run_action("revert")
        self.assertEqual((self.root / self.name).read_text(), self.original)
        self.assertFalse(self.installed.exists())

    def test_version_mismatch_and_modified_install(self):
        # What: A core file that does not match the pin refuses the
        #      apply, and a locally modified installed module refuses
        #      the revert; nothing is overwritten in either case.
        (self.root / "cps/untouched.py").write_text("different\n")
        with self.assertRaises(ValueError):
            self.run_action("apply")
        self.assertFalse(self.installed.exists())
        (self.root / "cps/untouched.py").write_text("unchanged\n")
        self.run_action("apply")
        (self.installed / "__init__.py").write_text("modified\n")
        with self.assertRaises(ValueError):
            self.run_action("revert")
        self.assertEqual((self.root / self.name).read_text(), self.changed)

    def test_failed_replace_restores_module_state(self):
        # What: If the core file replacement fails mid-apply, the
        #      installed module is rolled back and the core keeps its
        #      original content.
        original_replace = os.replace
        def fail_on_core(src, dst):
            if Path(dst) == self.root / self.name:
                raise OSError("simulated failure")
            return original_replace(src, dst)
        with patch("install.os.replace", side_effect=fail_on_core), self.assertRaises(OSError):
            self.run_action("apply")
        self.assertFalse(self.installed.exists())
        self.assertEqual((self.root / self.name).read_text(), self.original)

    def test_refresh_known_leftover_after_core_update(self):
        # What: With a byte-identical previous module on record, a
        #      core overwritten to original plus the old module counts
        #      as "reapply": the new module is installed and the core
        #      patched, in one step.
        self.run_action("apply")
        previous = self.project / "previous"
        shutil.copytree(self.module, previous)
        (self.module / "__init__.py").write_text("# new module\n")
        self.assertEqual(patch_state(self.root, self.pin, self.module, previous), "update")
        (self.root / self.name).write_text(self.original)
        self.assertEqual(self.state(), "inconsistent")
        self.assertEqual(patch_state(self.root, self.pin, self.module, previous), "reapply")
        self.assertEqual(manage(self.root, "apply", self.pin, self.module, self.project, previous), "applied")
        self.assertEqual((self.installed / "__init__.py").read_text(), "# new module\n")
        self.assertEqual(self.run_action("revert"), "reverted")

    def test_update_patched_core_without_repatching_or_intermediate_restart(self):
        # What: A module refresh with an already patched core ("update")
        #      runs no patch command at all, keeps the core file in
        #      place (same inode), and stops services exactly once
        #      around the module swap.
        self.run_action("apply")
        previous = self.project / "previous"
        shutil.copytree(self.module, previous)
        (self.module / "__init__.py").write_text("# new module\n")
        core = self.root / self.name
        before = core.stat()
        with patch("install.service_state", side_effect=["active", "inactive"]), \
                patch("install.service_command") as service, \
                patch("install.subprocess.run") as run:
            self.assertEqual(manage_services(self.root, "apply", self.pin, ["acw.service"],
                                             self.module, self.project, previous), "updated")
        run.assert_not_called()
        self.assertEqual([call.args for call in service.call_args_list],
                         [("stop", ("acw.service",)), ("start", ("acw.service",))])
        self.assertEqual(core.stat().st_ino, before.st_ino)
        self.assertEqual(core.read_text(), self.changed)
        self.assertEqual(self.state(), "patched")
        self.assertEqual(self.run_action("revert"), "reverted")

    def test_update_rejects_modified_installed_module(self):
        # What: The update path accepts only a byte-identical
        #      installed module; a local edit refuses the update and
        #      leaves everything as it is.
        self.run_action("apply")
        previous = self.project / "previous"
        shutil.copytree(self.module, previous)
        (self.module / "__init__.py").write_text("# new module\n")
        (self.installed / "__init__.py").write_text("# local edit\n")
        with self.assertRaises(ValueError):
            manage(self.root, "apply", self.pin, self.module, self.project, previous)
        self.assertEqual((self.installed / "__init__.py").read_text(), "# local edit\n")
        self.assertEqual((self.root / self.name).read_text(), self.changed)

    def test_failed_update_restores_previous_module(self):
        # What: If the module swap fails mid-update, the previously
        #      installed module is restored and the core stays
        #      patched.
        self.run_action("apply")
        previous = self.project / "previous"
        shutil.copytree(self.module, previous)
        (self.module / "__init__.py").write_text("# new module\n")
        original_replace = os.replace
        def fail_on_module(src, dst):
            if Path(dst) == self.installed and Path(src).name == "module":
                raise OSError("simulated failure")
            return original_replace(src, dst)
        with patch("install.os.replace", side_effect=fail_on_module), self.assertRaises(OSError):
            manage(self.root, "apply", self.pin, self.module, self.project, previous)
        self.assertEqual((self.installed / "__init__.py").read_text(), "# module\n")
        self.assertEqual((self.root / self.name).read_text(), self.changed)

    def test_reject_modified_leftover_even_with_previous_checkout(self):
        # What: A locally modified leftover module is never silently
        #      replaced, even when a previous checkout is on record.
        self.run_action("apply")
        previous = self.project / "previous"
        shutil.copytree(self.module, previous)
        (self.root / self.name).write_text(self.original)
        (self.installed / "__init__.py").write_text("# local changes\n")
        (self.module / "__init__.py").write_text("# new module\n")
        with self.assertRaises(ValueError):
            manage(self.root, "apply", self.pin, self.module, self.project, previous)
        self.assertEqual((self.installed / "__init__.py").read_text(), "# local changes\n")

    def test_failed_refresh_restores_known_leftover(self):
        # What: If the core patch fails during a refresh of a known
        #      leftover, the old module stays in place and the core
        #      keeps its original content.
        self.run_action("apply")
        previous = self.project / "previous"
        shutil.copytree(self.module, previous)
        (self.root / self.name).write_text(self.original)
        (self.module / "__init__.py").write_text("# new module\n")
        original_replace = os.replace
        def fail_on_core(src, dst):
            if Path(dst) == self.root / self.name:
                raise OSError("simulated failure")
            return original_replace(src, dst)
        with patch("install.os.replace", side_effect=fail_on_core), self.assertRaises(OSError):
            manage(self.root, "apply", self.pin, self.module, self.project, previous)
        self.assertEqual((self.installed / "__init__.py").read_text(), "# module\n")
        self.assertEqual((self.root / self.name).read_text(), self.original)

    def prepare_core_repatch(self):
        # What: Helper that simulates a new fork release with a
        #      different core patch: it records the current patch as
        #      the previous checkout (module, patch and pin), then
        #      changes the core content and the patch to the new
        #      release.
        self.run_action("apply")
        previous_project = self.project / "previous"
        previous = previous_project / "metadata_cleanup"
        shutil.copytree(self.module, previous)
        release = "v0.12.13"
        (self.root / "ACW_RELEASE").write_text(release)
        catalog = previous_project / "patches/autocaliweb/0.12.13"
        catalog.mkdir(parents=True)
        shutil.copy2(self.project / "change.patch", catalog / "patch.diff")
        old_pin = dict(self.pin, supported_release=release)
        (catalog / "upstream.lock.json").write_text(json.dumps(old_pin))
        self.changed = "new core\n"
        self.pin["files"][self.name]["after_sha256"] = sha(self.changed)
        (self.project / "change.patch").write_text("".join(difflib.unified_diff(
            self.original.splitlines(True), self.changed.splitlines(True),
            fromfile="a/" + self.name, tofile="b/" + self.name)))
        (self.module / "__init__.py").write_text("# new module\n")
        return previous

    def test_exact_previous_core_patch_upgrades_in_place(self):
        # What: When the retained previous checkout matches exactly,
        #      the old core patch is reversed and the new one applied
        #      in one pass ("repatch"), so a changed fork patch lands
        #      without a clean reinstall.
        previous = self.prepare_core_repatch()
        self.assertEqual(patch_state(self.root, self.pin, self.module, previous), "repatch")
        with patch("install.service_state", side_effect=["active", "inactive"]), \
                patch("install.service_command") as service:
            self.assertEqual(manage_services(self.root, "apply", self.pin, ["acw.service"],
                                             self.module, self.project, previous), "updated")
        self.assertEqual([call.args for call in service.call_args_list],
                         [("stop", ("acw.service",)), ("start", ("acw.service",))])
        self.assertEqual(self.state(), "patched")
        self.assertEqual(self.run_action("revert"), "reverted")
        self.assertEqual(self.state(), "unpatched")

    def test_core_repatch_rejects_modified_previous_checkout(self):
        # What: A modified installed module breaks the exact-match
        #      condition, so the repatch is refused and the core
        #      keeps the old patch.
        previous = self.prepare_core_repatch()
        (self.installed / "__init__.py").write_text("# local edit\n")
        self.assertNotEqual(patch_state(self.root, self.pin, self.module, previous), "repatch")
        with self.assertRaises(ValueError):
            manage(self.root, "apply", self.pin, self.module, self.project, previous)
        self.assertEqual((self.root / self.name).read_text(), "after\n")

    def test_core_repatch_rejects_wrong_reverse_patch(self):
        # What: An invalid previous patch file aborts the repatch; no
        #      live file changes.
        previous = self.prepare_core_repatch()
        (previous.parent / "patches/autocaliweb/0.12.13/patch.diff").write_text("invalid")
        with self.assertRaises((ValueError, __import__("subprocess").CalledProcessError)):
            manage(self.root, "apply", self.pin, self.module, self.project, previous)
        self.assertEqual((self.root / self.name).read_text(), "after\n")
        self.assertEqual((self.installed / "__init__.py").read_text(), "# module\n")

    def test_core_repatch_rolls_back_on_failed_replace(self):
        # What: If the final core replacement fails during a
        #      repatch, the installation is back in the old state
        #      (still "repatch"), with the old core content and the
        #      old module.
        previous = self.prepare_core_repatch()
        replace = os.replace
        def fail_core(src, dst):
            if Path(dst) == self.root / self.name:
                raise OSError("simulated failure")
            return replace(src, dst)
        with patch("install.os.replace", side_effect=fail_core), self.assertRaises(OSError):
            manage(self.root, "apply", self.pin, self.module, self.project, previous)
        self.assertEqual(patch_state(self.root, self.pin, self.module, previous), "repatch")
        self.assertEqual((self.root / self.name).read_text(), "after\n")
        self.assertEqual((self.installed / "__init__.py").read_text(), "# module\n")
