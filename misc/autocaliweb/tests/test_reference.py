import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from patches.check_reference import load_pin, mismatches


def digest(value):
    return hashlib.sha256(value).hexdigest()


class ReferenceTest(unittest.TestCase):
    def test_exact_hashes_and_mixed_state(self):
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
            (root / "admin.html").unlink()
            self.assertEqual(mismatches(root, pins, "after"), ["admin.html"])
            with self.assertRaises(ValueError):
                mismatches(root, pins, "unknown")

    def test_selects_exact_release_without_fallback(self):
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
            marker.write_text("v0.12.14")
            (root / "patches/autocaliweb/0.12.14/upstream.lock.json").write_text(
                json.dumps({"supported_release": "v0.12.13"}))
            with self.assertRaises(ValueError):
                load_pin(root, root)
            marker.unlink()
            with self.assertRaises(ValueError):
                load_pin(root, root)
