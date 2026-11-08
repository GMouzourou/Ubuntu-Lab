import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined


ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = Environment(
    loader=FileSystemLoader(ROOT / "templates"),
    undefined=StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
)


class HostPreparationTemplateTests(unittest.TestCase):
    def setUp(self):
        self.context = {
            "lan_interface": "enp1s0",
            "macvlan_interface": "macvlan-host",
            "macvlan_shim_ip": "192.168.2.2",
            "lab_subnet": "192.168.2.0/24",
            "dib_primary_ip": "192.168.2.8",
            "dib_secondary_ip": "192.168.2.9",
            "dib_stork_ip": "192.168.2.10",
            "lab_gateway": "192.168.2.254",
            "macvlan_route_table": 100,
            "macvlan_rule_priority": 100,
            "longhorn_v2_hugepages_2m": 2048,
        }

    def test_macvlan_script_is_valid_bash_and_has_safe_explicit_routes(self):
        rendered = TEMPLATES.get_template("configure-macvlan-host.sh.j2").render(
            **self.context
        )
        subprocess.run(
            ["bash", "-n"],
            input=rendered,
            text=True,
            check=True,
            capture_output=True,
        )
        self.assertIn('ip route add "$destination" dev "$MACVLAN_INTERFACE"', rendered)
        self.assertIn('ip rule add from "$SHIM_IP/32" lookup "$ROUTE_TABLE"', rendered)
        self.assertIn('fail "Conflicting policy rule', rendered)

    def test_stale_controller_host_routes_are_pruned(self):
        self.context["dib_secondary_ip"] = "192.168.2.11"
        rendered = TEMPLATES.get_template("configure-macvlan-host.sh.j2").render(
            **self.context
        )
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            fake_ip = root / "ip"
            call_log = root / "calls.jsonl"
            fake_ip.write_text(
                "#!/usr/bin/env python3\n"
                "import json, os, sys\n"
                "args = sys.argv[1:]\n"
                "with open(os.environ['IP_CALL_LOG'], 'a') as log:\n"
                "    log.write(json.dumps(args) + '\\n')\n"
                "if args[:2] == ['-d', '-o']:\n"
                "    print('5: macvlan-host@enp1s0: <UP> mtu 1500\\n    macvlan mode bridge')\n"
                "    sys.exit(0)\n"
                "if args[:3] == ['-4', 'route', 'show'] and 'static' in args:\n"
                "    print('192.168.2.8 scope link\\n192.168.2.9 scope link\\n192.168.2.10 scope link\\n192.168.2.11 scope link')\n"
                "    sys.exit(0)\n"
                "if args[:3] == ['-4', 'route', 'show'] and 'exact' in args and 'kernel' not in args:\n"
                "    print(args[6] + ' dev macvlan-host proto static scope link')\n"
                "    sys.exit(0)\n"
                "if args[:4] == ['-4', '-o', 'address', 'show']:\n"
                "    print('5: macvlan-host    inet 192.168.2.2/24 scope global noprefixroute macvlan-host')\n"
                "    sys.exit(0)\n"
                "if args[:3] == ['-4', 'route', 'show'] and 'default' in args:\n"
                "    print('default via 192.168.2.254 dev macvlan-host onlink')\n"
                "    sys.exit(0)\n"
                "if args == ['-4', 'rule', 'show']:\n"
                "    print('100: from 192.168.2.2 lookup 100')\n"
                "sys.exit(0)\n",
                encoding="utf-8",
            )
            fake_ip.chmod(0o755)
            environment = os.environ.copy()
            environment["IP_CALL_LOG"] = str(call_log)
            environment["PATH"] = f"{root}:{environment['PATH']}"

            result = subprocess.run(
                ["bash", "-c", rendered],
                env=environment,
                text=True,
                capture_output=True,
            )
            calls = [json.loads(line) for line in call_log.read_text().splitlines()]

        self.assertEqual(0, result.returncode, result.stderr)
        deletions = [call for call in calls if call[:2] == ["route", "del"]]
        self.assertEqual(
            [
                ["route", "del", "192.168.2.9/32", "dev", "macvlan-host", "proto", "static", "scope", "link", "table", table]
                for table in ("main", "100")
            ],
            deletions,
        )

    def test_missing_policy_route_table_is_created(self):
        rendered = TEMPLATES.get_template("configure-macvlan-host.sh.j2").render(
            **self.context
        )
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            fake_ip = root / "ip"
            call_log = root / "calls.jsonl"
            fake_ip.write_text(
                "#!/usr/bin/env python3\n"
                "import json, os, sys\n"
                "args = sys.argv[1:]\n"
                "with open(os.environ['IP_CALL_LOG'], 'a') as log:\n"
                "    log.write(json.dumps(args) + '\\n')\n"
                "if args == ['link', 'show', 'dev', 'macvlan-host']:\n"
                "    sys.exit(1)\n"
                "if args[:4] == ['-4', '-o', 'address', 'show']:\n"
                "    sys.exit(0)\n"
                "if args[:5] == ['-4', 'route', 'show', 'table', '100']:\n"
                "    print('Error: ipv4: FIB table does not exist.', file=sys.stderr)\n"
                "    sys.exit(2)\n"
                "if args == ['-4', 'rule', 'show']:\n"
                "    print('0: from all lookup local\\n32766: from all lookup main\\n32767: from all lookup default')\n"
                "sys.exit(0)\n",
                encoding="utf-8",
            )
            fake_ip.chmod(0o755)
            environment = os.environ.copy()
            environment["IP_CALL_LOG"] = str(call_log)
            environment["PATH"] = f"{root}:{environment['PATH']}"

            result = subprocess.run(
                ["bash", "-c", rendered],
                env=environment,
                text=True,
                capture_output=True,
            )
            calls = [json.loads(line) for line in call_log.read_text().splitlines()]

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn(
            ["address", "replace", "192.168.2.2/24", "dev", "macvlan-host", "noprefixroute"],
            calls,
        )
        self.assertIn(
            [
                "route",
                "add",
                "192.168.2.8/32",
                "dev",
                "macvlan-host",
                "scope",
                "link",
                "proto",
                "static",
                "table",
                "100",
            ],
            calls,
        )
        for address in ("192.168.2.9/32", "192.168.2.10/32"):
            self.assertIn(
                ["route", "add", address, "dev", "macvlan-host", "scope", "link", "proto", "static"],
                calls,
            )
        self.assertIn(
            [
                "route",
                "add",
                "default",
                "via",
                "192.168.2.254",
                "dev",
                "macvlan-host",
                "onlink",
                "table",
                "100",
            ],
            calls,
        )

    def test_existing_ip_rule_is_idempotent_after_iproute_normalizes_host_prefix(self):
        rendered = TEMPLATES.get_template("configure-macvlan-host.sh.j2").render(
            **self.context
        )
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            fake_ip = root / "ip"
            call_log = root / "calls.jsonl"
            fake_ip.write_text(
                "#!/usr/bin/env python3\n"
                "import json, os, sys\n"
                "args = sys.argv[1:]\n"
                "with open(os.environ['IP_CALL_LOG'], 'a') as log:\n"
                "    log.write(json.dumps(args) + '\\n')\n"
                "if args == ['-d', '-o', 'link', 'show', 'dev', 'macvlan-host']:\n"
                "    print('4: macvlan-host@enp1s0: <UP> macvlan mode bridge')\n"
                "elif args == ['-4', '-o', 'address', 'show', 'dev', 'macvlan-host', 'scope', 'global']:\n"
                "    print('4: macvlan-host inet 192.168.2.2/24 scope global')\n"
                "elif args[:4] == ['-4', 'route', 'show', 'table']:\n"
                "    if args[-2:] == ['proto', 'kernel']:\n"
                "        print('192.168.2.0/24 dev macvlan-host proto kernel scope link src 192.168.2.2')\n"
                "    elif args[4] == 'main':\n"
                "        print(args[-1].removesuffix('/32') + ' dev macvlan-host proto static scope link')\n"
                "    elif args[5] == 'default':\n"
                "        print('default via 192.168.2.254 dev macvlan-host')\n"
                "    else:\n"
                "        print(args[-1].removesuffix('/32') + ' dev macvlan-host proto static scope link')\n"
                "elif args == ['-4', 'rule', 'show']:\n"
                "    print('0:\\tfrom all lookup local\\n100:\\tfrom 192.168.2.2 lookup 100\\n32766:\\tfrom all lookup main\\n32767:\\tfrom all lookup default')\n"
                "sys.exit(0)\n",
                encoding="utf-8",
            )
            fake_ip.chmod(0o755)
            environment = os.environ.copy()
            environment["IP_CALL_LOG"] = str(call_log)
            environment["PATH"] = f"{root}:{environment['PATH']}"

            result = subprocess.run(
                ["bash", "-c", rendered],
                env=environment,
                text=True,
                capture_output=True,
            )
            calls = [json.loads(line) for line in call_log.read_text().splitlines()]

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertFalse(any(call[:2] == ["route", "add"] for call in calls))
        self.assertFalse(any(call[:2] == ["rule", "add"] for call in calls))
        self.assertIn(
            [
                "route", "del", "192.168.2.0/24", "dev", "macvlan-host",
                "proto", "kernel", "scope", "link", "src", "192.168.2.2", "table", "main",
            ],
            calls,
        )

    def test_grub_reserves_the_pinned_page_count_for_intel_iommu(self):
        rendered = TEMPLATES.get_template("grub-lab-rke2.cfg.j2").render(**self.context)
        self.assertIn("hugepages=2048", rendered)
        self.assertIn("intel_iommu=on", rendered)


if __name__ == "__main__":
    unittest.main()
