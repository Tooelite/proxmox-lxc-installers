"""Tests for the patch pin helpers in patches/check_reference.

What: Checks that the pin file is loaded for exactly the installed
      release, and that file hashes before and after the patch are
      compared correctly.
When: Runs with the local regression suite, after every change to the
      patch machinery or to this suite.
How:  Each test builds a temporary directory with fake ACW files and pin
      data, then compares the returned mismatches or expected errors.
Where: Part of the metadata tools test suite in misc/autocaliweb/tests;
       runs without a real ACW checkout.
"""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from patches.check_reference import load_pin, mismatches


def digest(value):
    # What: Small helper so the tests read like the real pin file format.
    return hashlib.sha256(value).hexdigest()


class ReferenceTest(unittest.TestCase):
    # What: Suite for load_pin and mismatches, the two helpers the
    #      installer uses to recognize the supported release and the
    #      exact state of every patched file.

    def test_exact_hashes_and_mixed_state(self):
        # What: mismatches reports each file whose hash differs from the
        #      selected pin side, and accepts partially patched states.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pins = {name: {"before_sha256": digest(b"old"), "after_sha256": digest(b"new")}
                    for name in ("main.py", "admin.html")}
            for name in pins:
                (root / name).write_bytes(b"old")
            self.assertEqual(mismatches(root, pins, "before"), [])
            self.assertCountEqual(mismatches(root, pins, "after"), pins)
            (root / "main.py").write_bytes(b"new")
            self.assertEqual(mismatches(root, pins, "before"), ["main.py"])
            self.assertEqual(mismatches(root, pins, "after"), ["admin.html"])
            # A missing file counts as mismatched, but must not crash.
            (root / "admin.html").unlink()
            self.assertEqual(mismatches(root, pins, "after"), ["admin.html"])
            with self.assertRaises(ValueError):
                mismatches(root, pins, "unknown")

    def test_selects_exact_release_without_fallback(self):
        # What: load_pin picks the patch directory that matches the
        #      installed ACW_RELEASE exactly, and rejects anything else,
        #      including development releases and path tricks.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            marker = root / "ACW_RELEASE"
            for version in ("0.12.13", "0.12.14"):
                relative = Path("patches/autocaliweb") / version
                patch_dir = root / relative
                patch_dir.mkdir(parents=True)
                release = "v" + version
                (patch_dir / "upstream.lock.json").write_text(json.dumps({
                    "supported_release": release, "files": {}}))
                (patch_dir / "patch.diff").touch()
                marker.write_text(release + "\n")
                pin = load_pin(root, root)
                self.assertEqual(pin["supported_release"], release)
                self.assertEqual(pin["patch"], str(relative / "patch.diff"))
            for release in ("v0.12.15", "v0.12.14-dev", "../0.12.13", ""):
                marker.write_text(release)
                with self.assertRaises(ValueError):
                    load_pin(root, root)
            # A pin file that names a different release than its directory
            # must be rejected, and so must a missing release marker.
            marker.write_text("v0.12.14")
            (root / "patches/autocaliweb/0.12.14/upstream.lock.json").write_text(
                json.dumps({"supported_release": "v0.12.13"}))
            with self.assertRaises(ValueError):
                load_pin(root, root)
            marker.unlink()
            with self.assertRaises(ValueError):
                load_pin(root, root)
