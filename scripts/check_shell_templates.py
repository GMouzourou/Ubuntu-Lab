import os
import subprocess
import tempfile
from pathlib import Path

import yaml
from ansible.plugins.filter.core import FilterModule
from jinja2 import Environment, FileSystemLoader, StrictUndefined


ROOT = Path(__file__).resolve().parents[1]
SHELLCHECK_IMAGE = "koalaman/shellcheck@sha256:bb596a0d169b85ddd81d8b6d3a2ff6d5baf5fca10b97f575ebc647c3dff62b3d"


def read_template(name, path):
    path = Path(path).resolve()
    if name != "ansible.builtin.file" or path.parent != ROOT / "templates":
        raise ValueError("Shell lint lookups may read only project templates")
    return path.read_text()


def main():
    fixture = yaml.safe_load((ROOT / "tests/inventory-valid.yml").read_text())["all"]
    defaults = yaml.safe_load((ROOT / "inventory/group_vars/all/defaults.yml").read_text())
    context = defaults | fixture["vars"] | fixture["children"]["rke2_servers"]["hosts"]["node1"] | {
        "lab_project_dir": str(ROOT),
        "chart_namespace": "postgres",
        "dib_primary_release": "dib-primary",
        "dib_secondary_release": "dib-secondary",
        "dib_namespace": "dib",
        "dib_kubectl": ["kubectl"],
        "application_domain_dn": "DC=synthetic,DC=test",
        "application_directory_account": "synthetic-ldap",
        "application_directory_description": "Ubuntu-Lab's synthetic LDAP identity",
        "application_dns_records": [
            {"name": "synthetic", "address": "192.168.2.50", "marker": "ubuntu-lab:synthetic"},
            {"name": "synthetic-ssh", "address": "192.168.2.51", "marker": "ubuntu-lab:synthetic-ssh"},
        ],
    }
    environment = Environment(
        loader=FileSystemLoader(ROOT / "templates"), undefined=StrictUndefined,
        trim_blocks=True, lstrip_blocks=True,
    )
    environment.filters.update(FilterModule().filters())
    environment.globals["lookup"] = read_template
    with tempfile.TemporaryDirectory(prefix="ubuntu-lab-shellcheck-") as directory:
        generated = Path(directory)
        for index, reset in enumerate((False, True)):
            variant = context | {
                "dib_reset_stork_database": reset,
                "application_directory_reserved_username": "" if reset else "synthetic-recovery",
            }
            for template in sorted((ROOT / "templates").glob("*.sh.j2")):
                text = environment.get_template(template.name).render(variant)
                (generated / f"{index}-{template.stem}").write_text(text)
        for script in (ROOT / "scripts").glob("*.sh"):
            (generated / script.name).write_text(script.read_text())
        return subprocess.run([
            "docker", "run", "--rm", "--pull=missing", "--network=none", "--read-only",
            "--cap-drop=ALL", "--security-opt=no-new-privileges",
            "--user", f"{os.getuid()}:{os.getgid()}",
            "-v", f"{generated}:/scripts:ro", "-w", "/scripts",
            SHELLCHECK_IMAGE, "--shell=bash", *sorted(path.name for path in generated.iterdir()),
        ], check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
