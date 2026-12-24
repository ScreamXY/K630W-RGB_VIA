#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Offline checks for public tooling's recovery and device-selection guards."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import build_firmware
import flash_macos
import prepare_backup as recovery


def fixture_bundle(root, *extra):
    """Write a made-up bundle to root/build and return its manifest entries."""
    names = ("k630-via-experimental.bin", "evision_flash.py", "evision_oem_image.py", *extra)
    (root / "build").mkdir()
    for name in names:
        (root / "build" / name).write_bytes(b"fixture")
    return {name: recovery.digest(b"fixture") for name in names}


class RecoveryChecks(unittest.TestCase):
    def test_unknown_stock_is_rejected_even_with_valid_marker(self):
        with self.assertRaises(ValueError):
            recovery.validate_stock(bytes(65535))
        data = bytearray(65536)
        with self.assertRaises(ValueError):
            recovery.validate_stock(data)
        data[0x27c0:0x27c4] = recovery.MARKER
        with self.assertRaisesRegex(ValueError, "Unrecognized bootloader"):
            recovery.validate_stock(data)

    def test_local_record_rejects_modified_files_and_inexact_slice(self):
        # Fixture is not firmware. Mock only hardware validation to isolate
        # hash/slice checks independently from the optional real-ROM test.
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            full, app, path = root / "full.bin", root / "app.bin", root / "record.json"
            full.write_bytes(b"full backup fixture")
            app.write_bytes(b"app fixture")
            record = {"full_path": str(full), "app_path": str(app),
                      "full_sha256": recovery.digest(full.read_bytes()),
                      "app_sha256": recovery.digest(app.read_bytes()), "usb_location": "0x1234"}
            path.write_text(json.dumps(record))
            with patch.object(recovery, "validate_stock", return_value=b"app fixture"):
                self.assertEqual(recovery.validate_record(path), (record, app))
                for target in (full, app):
                    original = target.read_bytes()
                    target.write_bytes(original + b"changed")
                    with self.assertRaisesRegex(ValueError, "changed since registration"):
                        recovery.validate_record(path)
                    target.write_bytes(original)
                for location in ("0", "-1", "0x100000000"):
                    record["usb_location"] = location
                    path.write_text(json.dumps(record))
                    with self.assertRaisesRegex(ValueError, "Invalid saved USB location"):
                        recovery.validate_record(path)
            record["usb_location"] = "0x1234"
            path.write_text(json.dumps(record))
            with patch.object(recovery, "validate_stock", return_value=b"different app"):
                with self.assertRaisesRegex(ValueError, "not the exact slice"):
                    recovery.validate_record(path)

    def test_manifest_rejects_missing_files_paths_and_changed_content(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            files = fixture_bundle(root)
            invalid = [{}, {**files, "../outside.py": recovery.digest(b"fixture")},
                       {**files, "evision_flash.py": "0" * 64}]
            with patch.object(flash_macos, "ROOT", root), patch.object(flash_macos, "load_upstream") as loader:
                for entries in invalid:
                    (root / "build/manifest.json").write_text(json.dumps({"files": entries}))
                    with self.assertRaises(SystemExit):
                        flash_macos.validate_bundle("install", require_backup=False)
                loader.assert_not_called()

    def test_install_needs_a_bundle_that_passed_its_tests(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            files = fixture_bundle(root, "libk630_hid.dylib")
            manifest = root / "build/manifest.json"
            loaded = RuntimeError("reached the flasher")
            with patch.object(flash_macos, "ROOT", root), \
                    patch.object(flash_macos, "load_upstream", side_effect=loaded):
                for flag in ({}, {"tests_passed": False}, {"tests_passed": "yes"}):
                    manifest.write_text(json.dumps({"files": files, **flag}))
                    with self.assertRaisesRegex(SystemExit, "refusing to install"):
                        flash_macos.validate_bundle("install")
                    output = io.StringIO()
                    with self.assertRaises(RuntimeError), contextlib.redirect_stdout(output):
                        flash_macos.validate_bundle("restore")
                    self.assertIn("WARNING", output.getvalue())
                manifest.write_text(json.dumps({"files": files, "tests_passed": True}))
                with self.assertRaises(RuntimeError):
                    flash_macos.validate_bundle("install")

    def test_builder_marks_the_bundle_only_after_the_tests(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            manifest = root / "build/manifest.json"
            image = root / "build/qmk-8051" / build_firmware.IMAGE
            image.parent.mkdir(parents=True)
            image.write_bytes(b"fixture")

            def fresh_bundle(tree):
                manifest.write_text(json.dumps({"tests_passed": False}))

            for option, failing in (([], "compile_firmware"), ([], "package"), ([], "run"), ([], None),
                                    (["--package-only"], "package"), (["--package-only"], "run"),
                                    (["--package-only"], None)):
                manifest.write_text(json.dumps({"tests_passed": True}))  # an older, good bundle
                steps = {"compile_firmware": None, "package": fresh_bundle, "run": None}
                if failing:
                    steps[failing] = subprocess.CalledProcessError(1, failing)
                mocks = {name: Mock(side_effect=effect) for name, effect in steps.items()}
                expected = self.assertRaises(subprocess.CalledProcessError) if failing else contextlib.nullcontext()
                with self.subTest(failing=failing, option=option), \
                        patch.multiple(build_firmware, ROOT=root, **mocks), \
                        patch("sys.argv", ["build_firmware.py", *option]), \
                        contextlib.redirect_stdout(io.StringIO()):
                    with expected:
                        build_firmware.main()
                    self.assertEqual(json.loads(manifest.read_text())["tests_passed"], failing is None)

    def test_interrupted_write_keeps_the_old_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            manifest = root / "build/manifest.json"
            manifest.parent.mkdir()
            manifest.write_text("old")
            with patch.object(build_firmware, "ROOT", root), \
                    patch.object(Path, "replace", side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    build_firmware.write_manifest({})
            self.assertEqual(manifest.read_text(), "old")

    def test_builder_marks_no_older_image_as_new_after_an_early_failure(self):
        with tempfile.TemporaryDirectory() as td:
            tree = Path(td)
            (tree / ".git").mkdir()
            image = tree / build_firmware.IMAGE
            image.write_bytes(b"older image")
            with patch.object(build_firmware.subprocess, "check_output", return_value="other commit"):
                with self.assertRaisesRegex(SystemExit, "pinned commit"):
                    build_firmware.compile_firmware(tree)
            self.assertFalse(image.exists())

    def test_restore_cannot_skip_backup_validation(self):
        with self.assertRaisesRegex(ValueError, "verified backup"):
            flash_macos.validate_bundle("restore", require_backup=False)

    def test_native_location_parser_has_no_default_and_rejects_bad_values(self):
        with tempfile.TemporaryDirectory() as td:
            source, binary = Path(td) / "location.c", Path(td) / "location"
            source.write_text('#include "device_location.h"\nint main(void) { return k630_location() ? 0 : 1; }\n')
            subprocess.run(["clang", "-Wall", "-Wextra", "-Werror", "-I", str(recovery.ROOT / "tools"),
                            str(source), "-o", str(binary)], check=True)
            env = dict(os.environ)
            env.pop("K630_USB_LOCATION", None)
            self.assertEqual(subprocess.run([str(binary)], env=env).returncode, 1)
            for value in ("", "0", "-1", "+1", "0x100000000", "0x1234junk", "999999999999999999999999999"):
                env["K630_USB_LOCATION"] = value
                self.assertEqual(subprocess.run([str(binary)], env=env).returncode, 1, value)
            for value in ("0x1234", "4294967295", "1"):
                env["K630_USB_LOCATION"] = value
                self.assertEqual(subprocess.run([str(binary)], env=env).returncode, 0, value)


if __name__ == "__main__":
    unittest.main(verbosity=2)
