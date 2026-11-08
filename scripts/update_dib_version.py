import argparse
import hashlib
import io
import re
import stat
import sys
import tarfile
import tempfile
from pathlib import Path
from urllib.request import urlopen

import yaml


PINS_FILE = Path(__file__).resolve().parents[1] / "inventory/group_vars/all/versions.yml"
CHARTS = {
    "domain-in-a-box": "dib",
    "domain-in-a-box-external-dns-bridge": "external_dns",
}


def release_version(value):
    if not re.fullmatch(r"v?[0-9]+\.[0-9]+\.[0-9]+", value):
        raise argparse.ArgumentTypeError(
            "set DIB_VERSION to a published release, for example 0.6.1 or v0.6.1"
        )
    return value.removeprefix("v")


def download(url):
    with urlopen(url, timeout=30) as response:
        return response.read()


def release_checksums(manifest):
    checksums = {}
    for line in manifest.decode("utf-8").splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r"([0-9a-fA-F]{64}) [ *](?:\./)?(\S+)", line)
        if not match:
            raise ValueError("invalid SHA256SUMS entry")
        digest, filename = match.groups()
        if filename in checksums:
            raise ValueError(f"duplicate SHA256SUMS entry: {filename}")
        checksums[filename] = digest.lower()
    return checksums


def verify_chart(content, chart, version):
    with tarfile.open(fileobj=io.BytesIO(content), mode="r:gz") as archive:
        try:
            member = archive.getmember(f"{chart}/Chart.yaml")
        except KeyError:
            raise ValueError(f"{chart}: missing Chart.yaml") from None
        if not member.isfile():
            raise ValueError(f"{chart}: Chart.yaml must be a regular file")
        with archive.extractfile(member) as chart_file:
            metadata = yaml.safe_load(chart_file)
    if not isinstance(metadata, dict) or any(
        metadata.get(key) != expected
        for key, expected in (("name", chart), ("version", version), ("appVersion", version))
    ):
        raise ValueError(f"{chart}: chart name/version/appVersion do not match {version}")


def update_pins(version, pins_file=PINS_FILE):
    base_url = (
        "https://github.com/GMouzourou/Domain-In-A-Box"
        f"/releases/download/v{version}"
    )
    checksums = release_checksums(download(f"{base_url}/SHA256SUMS"))
    replacements = {}
    for chart, prefix in CHARTS.items():
        filename = f"{chart}-{version}.tgz"
        if filename not in checksums:
            raise ValueError(f"SHA256SUMS is missing {filename}")
        content = download(f"{base_url}/{filename}")
        if hashlib.sha256(content).hexdigest() != checksums[filename]:
            raise ValueError(f"SHA-256 mismatch: {filename}")
        verify_chart(content, chart, version)
        replacements[f"{prefix}_version"] = version
        replacements[f"{prefix}_chart_sha256"] = checksums[filename]

    original = pins_file.read_text()
    updated = original
    for key, value in replacements.items():
        updated, count = re.subn(
            rf"^({key}:[ \t]*)[^#\r\n]*?([ \t]*(?:#[^\r\n]*)?)$",
            lambda match: f"{match[1]}{value}{match[2]}",
            updated,
            flags=re.MULTILINE,
        )
        if count != 1:
            raise ValueError(f"{pins_file}: expected exactly one top-level {key} pin")
    parsed = yaml.safe_load(updated)
    if not isinstance(parsed, dict) or any(
        parsed.get(key) != value for key, value in replacements.items()
    ):
        raise ValueError(f"{pins_file}: updated YAML does not match the verified pins")
    if updated == original:
        return False
    with tempfile.TemporaryDirectory(prefix=".update-dib-", dir=pins_file.parent) as directory:
        staged = Path(directory) / pins_file.name
        staged.write_text(updated)
        staged.chmod(stat.S_IMODE(pins_file.stat().st_mode))
        staged.replace(pins_file)
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Verify a published DIB release and update controller/bridge pins; no deployment."
    )
    parser.add_argument("version", type=release_version)
    args = parser.parse_args(argv)
    try:
        changed = update_pins(args.version)
    except (OSError, ValueError, tarfile.TarError, yaml.YAMLError) as error:
        print(f"DIB pin update failed: {error}", file=sys.stderr)
        return 1
    status = "Updated" if changed else "Already pinned:"
    print(f"{status} controller and bridge to verified v{args.version}; no deployment performed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
