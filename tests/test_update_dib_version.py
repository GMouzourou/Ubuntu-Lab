import argparse
import hashlib
import io
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import URLError

import yaml

from scripts import update_dib_version as updater


class UpdateDibVersionTests(unittest.TestCase):
    version = "2.3.4"
    original = (
        "---\n"
        "# Preserve other pins and formatting.\n"
        "helm_version: v3.22.1\n"
        "dib_version: 0.1.0 # controller\n"
        "dib_chart_sha256: old-controller\n"
        "external_dns_version: 0.1.0\n"
        "external_dns_chart_sha256: old-bridge\n"
        "lab_charts:\n"
        "  example: {version: 1.0.0}\n"
    )

    def chart(self, name, version=None):
        content = yaml.safe_dump({
            "name": name,
            "version": version or self.version,
            "appVersion": version or self.version,
        }).encode()
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
            member = tarfile.TarInfo(f"{name}/Chart.yaml")
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))
        return buffer.getvalue()

    def assets(self):
        return {
            f"{name}-{self.version}.tgz": self.chart(name)
            for name in updater.CHARTS
        }

    def manifest(self, assets):
        return "".join(
            f"{hashlib.sha256(content).hexdigest()}  ./{name}\n"
            for name, content in assets.items()
        ).encode()

    def run_update(self, pins, assets):
        def download(url, timeout):
            self.assertTrue(url.startswith(
                f"https://github.com/GMouzourou/Domain-In-A-Box/releases/download/v{self.version}/"
            ))
            return io.BytesIO(assets[url.rsplit("/", 1)[1]])

        with patch.object(updater, "urlopen", side_effect=download):
            return updater.update_pins(self.version, pins)

    def test_updates_both_profiles_preserves_other_text_and_is_idempotent(self):
        assets = self.assets()
        assets["SHA256SUMS"] = self.manifest(assets)
        with tempfile.TemporaryDirectory() as directory:
            pins = Path(directory) / "versions.yml"
            pins.write_text(self.original)
            pins.chmod(0o640)
            self.assertTrue(self.run_update(pins, assets))
            expected = self.original.replace("0.1.0", self.version)
            for chart, prefix in updater.CHARTS.items():
                digest = hashlib.sha256(assets[f"{chart}-{self.version}.tgz"]).hexdigest()
                old = "old-controller" if prefix == "dib" else "old-bridge"
                expected = expected.replace(old, digest)
            self.assertEqual(expected, pins.read_text())
            self.assertEqual(0o640, pins.stat().st_mode & 0o777)
            self.assertFalse(self.run_update(pins, assets))
            self.assertEqual(expected, pins.read_text())

    def test_rejects_bad_release_assets_without_changing_any_pins(self):
        bridge = f"domain-in-a-box-external-dns-bridge-{self.version}.tgz"
        for failure in ("missing-checksum", "duplicate-checksum", "bad-checksum", "wrong-version", "bad-archive"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory:
                pins = Path(directory) / "versions.yml"
                pins.write_text(self.original)
                assets = self.assets()
                if failure == "wrong-version":
                    assets[bridge] = self.chart("domain-in-a-box-external-dns-bridge", "9.9.9")
                elif failure == "bad-archive":
                    assets[bridge] = b"not a chart"
                manifest = self.manifest(assets)
                if failure == "missing-checksum":
                    manifest = manifest.splitlines(keepends=True)[0]
                elif failure == "duplicate-checksum":
                    manifest += manifest.splitlines(keepends=True)[0]
                elif failure == "bad-checksum":
                    assets[bridge] += b"corrupted"
                assets["SHA256SUMS"] = manifest
                with self.assertRaises((ValueError, tarfile.TarError)):
                    self.run_update(pins, assets)
                self.assertEqual(self.original, pins.read_text())

    def test_refuses_missing_or_duplicate_pin_keys_without_writing(self):
        assets = self.assets()
        assets["SHA256SUMS"] = self.manifest(assets)
        for original in (
            self.original.replace("external_dns_chart_sha256: old-bridge\n", ""),
            self.original + "dib_version: 0.1.0\n",
        ):
            with self.subTest(original=original), tempfile.TemporaryDirectory() as directory:
                pins = Path(directory) / "versions.yml"
                pins.write_text(original)
                with self.assertRaisesRegex(ValueError, "exactly one"):
                    self.run_update(pins, assets)
                self.assertEqual(original, pins.read_text())

    def test_version_input_and_cli_download_failure(self):
        self.assertEqual(self.version, updater.release_version("v" + self.version))
        for value in ("", "latest", "../2.3.4", "v2.3", "2.3.4/other"):
            with self.subTest(value=value), self.assertRaises(argparse.ArgumentTypeError):
                updater.release_version(value)
        with (
            patch.object(updater, "urlopen", side_effect=URLError("missing release")),
            patch("sys.stderr", new_callable=io.StringIO) as stderr,
        ):
            self.assertEqual(1, updater.main([self.version]))
            self.assertIn("DIB pin update failed", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
