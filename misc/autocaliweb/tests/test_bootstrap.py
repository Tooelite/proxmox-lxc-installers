"""Tests for the bootstrap script install.sh.

What: Checks the outer installer shell script: download of the addon
      archive, the LXC and service checks before anything happens,
      and how failures leave no half-installed addon behind.
When: Runs with the local regression suite, after every change to
      install.sh or to this suite.
How:  Every test builds a fake installation with a prepared addon
      archive and stub binaries for curl, systemctl and
      systemd-detect-virt, runs the real script, and checks the exit
      code, the output and the file system.
Where: Part of the metadata tools test suite in misc/autocaliweb/tests;
       runs without a real container (the stubs fake the LXC checks).
"""
import io
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "install.sh"


class BootstrapTest(unittest.TestCase):
    # What: Suite for install.sh, the script a container runs once to
    #      install the addon from the fork archive.

    def setUp(self):
        # How: A fake ACW checkout with the release marker and the
        #      core files, a prepared addon archive, and stub
        #      binaries; the environment points the script at all of
        #      them.
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.addon = self.root / "addon"
        self.acw = self.root / "acw"
        for name in ("ACW_RELEASE", "cps.py", "cps/constants.py", "cps/main.py", "cps/templates/admin.html", "uv.lock"):
            file = self.acw / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.touch()
        (self.acw / "ACW_RELEASE").write_text("v0.12.13\n")
        self.archive = self.root / "archive.tar.gz"
        self.write_archive("initial")
        self.setup_commands()

    def write_archive(self, revision):
        # What: Build the addon archive that the stub curl "downloads";
        #      the module marker shows which revision the archive
        #      carries. The installer inside the archive only prints
        #      its arguments (or fails on request) instead of patching.
        with tarfile.open(self.archive, "w:gz") as archive:
            for name, content in {"install.py": """import os, sys
print('ARGS', *sys.argv[1:])
if os.getenv('TEST_UNSUPPORTED') == '1':
    sys.exit('Operation failed: No patch available for ACW v0.12.14')
if sys.argv[1] == 'status' and os.getenv('TEST_NO_STATUS') == '1':
    sys.exit('Unexpected status call')
""",
                                  "upstream.lock.json": "{}",
                                  "patches/autocaliweb/0.12.13/upstream.lock.json": "{}",
                                  "patches/autocaliweb/0.12.13/patch.diff": "",
                                  "metadata_tools/__init__.py": revision}.items():
                raw = content.encode()
                prefix = "" if name.startswith("patches/autocaliweb/") else "misc/autocaliweb/"
                info = tarfile.TarInfo("checkout/" + prefix + name)
                info.size = len(raw)
                archive.addfile(info, io.BytesIO(raw))
    def setup_commands(self):
        # What: Stub binaries for everything the script calls: curl
        #      copies the prepared archive (or fails on request),
        #      systemctl answers for the three ACW services, and the
        #      virt stub claims to be inside an LXC (or not).
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        curl = bin_dir / "curl"
        curl.write_text("""#!/bin/bash
set -eu
if [[ ${FAIL_DOWNLOAD:-0} == 1 ]]; then exit 22; fi
while (( $# )); do
    if [[ $1 == -o ]]; then cp "$TEST_ARCHIVE" "$2"; exit; fi
    shift
done
exit 2
""")
        curl.chmod(0o755)
        systemctl = bin_dir / "systemctl"
        systemctl.write_text("""#!/bin/bash
case "${@: -1}" in
  autocaliweb.service) echo "${TEST_MAIN_UNIT:-loaded}" ;;
  acw-ingest-service.service|metadata-change-detector.service) echo loaded ;;
  *) echo not-found ;;
esac
""")
        systemctl.chmod(0o755)
        detect = bin_dir / "systemd-detect-virt"
        detect.write_text("""#!/bin/bash
echo "${TEST_VIRT:-lxc}"
if [[ ${TEST_VIRT:-lxc} == none ]]; then exit 1; fi
""")
        detect.chmod(0o755)
        self.env = {**os.environ, "PATH": str(bin_dir) + ":" + os.environ["PATH"],
                    "ACW_ADDON_DIR": str(self.addon), "ACW_ADDON_REF": "main",
                    "TEST_ARCHIVE": str(self.archive), "ACW_ROOT": str(self.acw),
                    "TEST_VIRT": "lxc"}

    def invoke(self, *args):
        # What: Run the real install.sh with the prepared environment.
        return subprocess.run(["bash", str(SCRIPT), *args], env=self.env,
                              capture_output=True, text=True)

    def test_standard_oneliner_no_arguments(self):
        # What: The one-liner form (script text piped to bash) applies
        #      the addon with the three services, without a status
        #      call first.
        self.env["TEST_NO_STATUS"] = "1"
        result = subprocess.run(["bash", "-c", SCRIPT.read_text()], env=self.env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"ARGS apply --root {self.acw} --service autocaliweb.service --service acw-ingest-service.service --service metadata-change-detector.service", result.stdout)

    def test_maintenance_commands_need_no_service_arguments(self):
        # What: The plain actions (apply, revert) stop and restore the
        #      main service on their own; status asks nothing.
        for action in ("apply", "revert"):
            result = self.invoke(action)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(f"ARGS {action} --root {self.acw} --service autocaliweb.service", result.stdout)
        result = self.invoke("status")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("--service", result.stdout)

    def test_download_and_forward(self):
        # What: The script downloads the addon archive, unpacks
        #      install.py and forwards its arguments; a failed later
        #      download falls back to the already present copy.
        result = self.invoke("apply", "--offline")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ARGS apply --offline", result.stdout)
        self.assertTrue((self.addon / "install.py").is_file())
        self.env["FAIL_DOWNLOAD"] = "1"
        result = self.invoke("revert", "--offline")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ARGS revert --offline", result.stdout)

    def test_reject_host_vm_and_other_containers_before_download(self):
        # What: Outside an LXC (bare host, docker, kvm) the script
        #      refuses before it downloads anything.
        for virt in ("none", "docker", "kvm", "container-other"):
            with self.subTest(virt=virt):
                self.env["TEST_VIRT"] = virt
                result = self.invoke("apply", "--offline")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("requires an existing LXC", result.stderr)
                self.assertFalse(self.addon.exists())

    def test_reject_lxc_without_acw(self):
        # What: Inside an LXC without a native ACW installation the
        #      script refuses and downloads nothing.
        (self.acw / "cps.py").unlink()
        result = self.invoke("apply", "--offline")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("No supported native AutoCaliWeb installation", result.stderr)
        self.assertFalse(self.addon.exists())

    def test_reject_default_without_native_service(self):
        # What: Without the native autocaliweb.service the default
        #      apply refuses, because there is nothing to stop and
        #      restart safely.
        self.env["TEST_MAIN_UNIT"] = "not-found"
        result = self.invoke()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("No native autocaliweb.service found", result.stderr)
        self.assertFalse(self.addon.exists())

    def test_explicit_root_takes_precedence(self):
        # What: A --root argument wins over the environment variable,
        #      even when the variable points nowhere.
        self.env["ACW_ROOT"] = str(self.root / "missing")
        result = self.invoke("apply", "--offline", "--root", str(self.acw))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ARGS apply --offline --root", result.stdout)

    def test_lxc_libvirt_is_accepted(self):
        # What: lxc-libvirt counts as a supported container type.
        self.env["TEST_VIRT"] = "lxc-libvirt"
        result = self.invoke("apply", "--offline")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_incompatible_pin_refuses_to_install_addon(self):
        # What: If the installer inside the archive reports an
        #      unsupported release, the script refuses and leaves no
        #      addon and no temporary files behind.
        self.env["TEST_UNSUPPORTED"] = "1"
        result = self.invoke("apply", "--offline")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("No patch available for ACW", result.stderr)
        self.assertFalse(self.addon.exists())
        self.assertEqual(list(self.root.glob(".metadata-cleanup-*")), [])

    def test_failed_download_leaves_no_addon(self):
        # What: A failed download leaves nothing behind.
        self.env["FAIL_DOWNLOAD"] = "1"
        self.assertNotEqual(self.invoke("apply", "--offline").returncode, 0)
        self.assertFalse(self.addon.exists())
        self.assertEqual(list(self.root.glob(".metadata-cleanup-*")), [])

    def test_existing_unrelated_directory_is_not_overwritten(self):
        # What: An addon directory that exists but is not ours is
        #      never overwritten.
        self.addon.mkdir()
        (self.addon / "keep").write_text("unchanged")
        self.assertNotEqual(self.invoke("apply", "--offline").returncode, 0)
        self.assertEqual((self.addon / "keep").read_text(), "unchanged")

    def test_invalid_action_does_not_download(self):
        # What: An unknown action is rejected before any download.
        self.assertNotEqual(self.invoke("invalid").returncode, 0)
        self.assertFalse(self.addon.exists())

    def test_upgrade_from_legacy_checkout(self):
        # What: An addon from the old layout (directory named
        #      metadata_cleanup) is recognized, passed as
        #      --previous-module to the installer and replaced cleanly
        #      by the new layout.
        self.assertEqual(self.invoke("apply", "--offline").returncode, 0)
        legacy = self.addon / "metadata_cleanup"
        (self.addon / "metadata_tools").rename(legacy)
        self.assertEqual(self.invoke("status").returncode, 0)
        self.write_archive("updated")
        result = self.invoke("apply", "--offline")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"--previous-module {legacy}", result.stdout)
        self.assertFalse(legacy.exists())
        self.assertEqual((self.addon / "metadata_tools/__init__.py").read_text(), "updated")

    def test_apply_refreshes_catalog_and_preserves_previous_on_failure(self):
        # What: Every apply refreshes the addon from the archive; if
        #      the download or the installer fails on the way, the
        #      previous addon stays completely intact.
        self.assertEqual(self.invoke("apply", "--offline").returncode, 0)
        module = self.addon / "metadata_tools/__init__.py"
        self.assertEqual(module.read_text(), "initial")
        self.env["FAIL_DOWNLOAD"] = "1"
        self.assertNotEqual(self.invoke("apply", "--offline").returncode, 0)
        self.assertEqual(module.read_text(), "initial")
        del self.env["FAIL_DOWNLOAD"]
        self.write_archive("updated")
        self.env["TEST_UNSUPPORTED"] = "1"
        self.assertNotEqual(self.invoke("apply", "--offline").returncode, 0)
        self.assertEqual(module.read_text(), "initial")
        del self.env["TEST_UNSUPPORTED"]
        result = self.invoke("apply", "--offline")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--previous-module", result.stdout)
        self.assertEqual(module.read_text(), "updated")

    def test_missing_release_marker(self):
        # What: A missing ACW_RELEASE marker is rejected before
        #      anything is installed.
        (self.acw / "ACW_RELEASE").unlink()
        result = self.invoke("apply", "--offline")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ACW_RELEASE", result.stderr)
        self.assertFalse(self.addon.exists())
