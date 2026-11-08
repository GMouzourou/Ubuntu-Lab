import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "configure_rancher_auth", ROOT / "scripts/configure_rancher_auth.py"
)
rancher = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(rancher)


class FakeAPI:
    def __init__(self):
        self.users = []
        self.bindings = []
        self.roles = {"user": True, "user-base": False}
        self.calls = []
        self.fail_directory_setup = False

    def request(self, method, path, body=None, token=None):
        self.calls.append((method, path, token))
        if method == "GET" and path.startswith("/v3/users?"):
            return {"data": list(self.users)}, None
        if method == "POST" and path == "/v3/users":
            user = dict(body, id="temporary-user")
            self.users.append(user)
            return user, None
        if method == "DELETE" and path == "/v3/users/temporary-user":
            self.users.clear()
            return {}, None
        if method == "GET" and path.startswith("/v3/globalroles?"):
            return {"data": [
                {"id": name, "newUserDefault": default}
                for name, default in self.roles.items()
            ]}, None
        if method == "PUT" and path.startswith("/v3/globalroles/"):
            self.roles[path.rsplit("/", 1)[-1]] = body["newUserDefault"]
            return {}, None
        if method == "GET" and path.startswith("/v3/globalrolebindings?"):
            return {"data": list(self.bindings)}, None
        if method == "POST" and path == "/v3/globalrolebindings":
            binding = dict(body, id="binding")
            self.bindings.append(binding)
            return binding, None
        if method == "DELETE" and path == "/v3/globalrolebindings/binding":
            self.bindings.clear()
            return {}, None
        if method == "GET" and path.startswith("/v3/tokens?"):
            return {"data": []}, None
        if method == "GET" and path == "/v3/authConfigs/activedirectory":
            return {}, None
        if method == "POST" and path == "/v3/activeDirectoryConfigs/activedirectory?action=testAndApply":
            if self.fail_directory_setup:
                raise rancher.APIError(method, path, 500)
            return {}, "directory-session"
        raise AssertionError((method, path))

    def login(self, username, password):
        self.calls.append(("login", username, None))
        return "setup-session"

    def logout(self, token):
        self.calls.append(("logout", token, None))


class RancherAuthTests(unittest.TestCase):
    def test_existing_directory_configuration_rejects_unverified_tls_or_changed_servers(self):
        expected = {
            "tls": True,
            "servers": ["192.0.2.8", "192.0.2.9"],
            "accessMode": "unrestricted",
            "certificate": "public-chain\n",
        }
        rancher.require_directory_config(dict(expected, enabled=True, certificate="public-chain"), expected)
        for change in (
            {"tls": False},
            {"servers": ["192.0.2.8"]},
            {"enabled": False},
            {"certificate": "different-chain"},
            {"certificate": None},
        ):
            with self.subTest(change=change):
                with self.assertRaises(RuntimeError):
                    rancher.require_directory_config(dict(expected, enabled=True) | change, expected)

    def test_new_users_get_only_the_login_role_and_unexpected_defaults_fail_closed(self):
        api = FakeAPI()
        self.assertTrue(rancher.ensure_defaults(api, "admin", False))
        self.assertEqual({"user": False, "user-base": True}, api.roles)
        self.assertFalse(rancher.ensure_defaults(api, "admin", True))
        api.roles["admin"] = True
        with self.assertRaises(RuntimeError):
            rancher.ensure_defaults(api, "admin", True)

    def test_setup_admin_and_sessions_are_removed_on_success_and_failure(self):
        for fail in (False, True):
            with self.subTest(fail=fail):
                api = FakeAPI()
                api.fail_directory_setup = fail
                context = {
                    "setup_directory_user": "ulabrntest",
                    "setup_directory_password": "test-password",
                    "directory_password": "bind-password",
                }
                with patch.object(rancher.time, "sleep"):
                    if fail:
                        with self.assertRaises(rancher.APIError):
                            rancher.enable_directory(api, "admin", context, {"tls": True})
                    else:
                        rancher.enable_directory(api, "admin", context, {"tls": True})
                self.assertEqual([], api.users)
                self.assertEqual([], api.bindings)
                self.assertIn(
                    ("POST", "/v3/activeDirectoryConfigs/activedirectory?action=testAndApply", "setup-session"),
                    api.calls,
                )
                self.assertIn(("logout", "setup-session", None), api.calls)
                if not fail:
                    self.assertIn(("logout", "directory-session", None), api.calls)

    def test_unowned_domain_admin_binding_is_not_adopted(self):
        api = FakeAPI()
        domain = "DC=example,DC=home,DC=arpa"
        principal = "activedirectory_group://CN=Domain Admins,CN=Users," + domain
        self.assertTrue(rancher.ensure_admin_group(api, "admin", domain))
        self.assertEqual(principal, api.bindings[0]["groupPrincipalId"])
        self.assertFalse(rancher.ensure_admin_group(api, "admin", domain))
        api.bindings[0]["labels"] = {}
        with self.assertRaises(RuntimeError):
            rancher.ensure_admin_group(api, "admin", domain)


if __name__ == "__main__":
    unittest.main()
