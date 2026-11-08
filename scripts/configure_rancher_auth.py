#!/usr/bin/env python3
import http.client
import ipaddress
import json
import secrets
import socket
import ssl
import sys
import time
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import quote


OWNER_LABEL = "ubuntu-lab.test-owner"
MANAGED_LABEL = "app.kubernetes.io/managed-by"


class APIError(RuntimeError):
    def __init__(self, method, path, status, code=""):
        super().__init__(f"{method} {path.split('?')[0]} returned HTTP {status} ({code or 'no code'})")
        self.status = status


class FixedAddressHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, hostname, address, context):
        super().__init__(hostname, timeout=30, context=context)
        self.address = address

    def connect(self):
        raw = socket.create_connection((self.address, self.port), self.timeout)
        try:
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except (OSError, ssl.SSLError):
            raw.close()
            raise


class RancherAPI:
    def __init__(self, hostname, address, ca_file):
        self.hostname = hostname
        self.address = str(ipaddress.IPv4Address(address))
        self.context = ssl.create_default_context(cafile=ca_file)

    def request(self, method, path, body=None, token=None):
        connection = FixedAddressHTTPSConnection(self.hostname, self.address, self.context)
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if body is not None:
            headers["Content-Type"] = "application/json"
        try:
            connection.request(method, path, json.dumps(body) if body is not None else None, headers)
            response = connection.getresponse()
            raw = response.read()
            if not 200 <= response.status < 300:
                try:
                    data = json.loads(raw) if raw else {}
                except json.JSONDecodeError:
                    raise APIError(method, path, response.status) from None
                raise APIError(method, path, response.status, str(data.get("code", "")))
            data = json.loads(raw) if raw else {}
            cookies = SimpleCookie()
            for value in response.headers.get_all("Set-Cookie", []):
                cookies.load(value)
            return data, cookies.get("R_SESS").value if "R_SESS" in cookies else None
        finally:
            connection.close()

    def login(self, username, password):
        data, _ = self.request(
            "POST",
            "/v3-public/localProviders/local?action=login",
            {"username": username, "password": password, "responseType": "token"},
        )
        token = data.get("token")
        if not token:
            raise RuntimeError("The local Rancher login returned no API token.")
        return token

    def logout(self, token):
        self.request("POST", "/v3/tokens?action=logout", {}, token)


def directory_config(config):
    root = Path(config["ca_file"]).read_text().strip()
    intermediate = Path(config["intermediate_ca_file"]).read_text().strip()
    return {
        "type": "activeDirectoryConfig",
        "accessMode": "unrestricted",
        "servers": config["directory_servers"],
        "port": 636,
        "tls": True,
        "starttls": False,
        "certificate": f"{intermediate}\n{root}\n",
        "defaultLoginDomain": config["netbios_domain"],
        "serviceAccountUsername": "rancher-ldap",
        "userSearchBase": config["domain_dn"],
        "groupSearchBase": config["domain_dn"],
        "userDisabledBitMask": 2,
        "userSearchAttribute": "sAMAccountName|sn|givenName",
        "userLoginAttribute": "sAMAccountName",
        "userObjectClass": "person",
        "userNameAttribute": "name",
        "userEnabledAttribute": "userAccountControl",
        "groupSearchAttribute": "sAMAccountName",
        "groupObjectClass": "group",
        "groupNameAttribute": "name",
        "groupDNAttribute": "distinguishedName",
        "groupMemberUserAttribute": "distinguishedName",
        "groupMemberMappingAttribute": "member",
        "connectionTimeout": 3000,
        "nestedGroupMembershipEnabled": True,
    }


def require_directory_config(actual, expected):
    mismatched = []
    for key, value in expected.items():
        actual_value = actual.get(key, False if isinstance(value, bool) else None)
        if key == "certificate" and isinstance(actual_value, str):
            actual_value = actual_value.strip()
            value = value.strip()
        if actual_value != value:
            mismatched.append(key)
    if not actual.get("enabled") or mismatched:
        raise RuntimeError("The existing Rancher AD configuration differs: " + ", ".join(mismatched))


def ensure_defaults(api, token, directory_enabled):
    roles, _ = api.request("GET", "/v3/globalroles?limit=1000", token=token)
    defaults = {role["id"] for role in roles["data"] if role.get("newUserDefault")}
    if directory_enabled:
        if defaults != {"user-base"}:
            raise RuntimeError("Existing Rancher default roles differ from the login-only policy.")
        return False
    if not defaults or not defaults <= {"user", "user-base"}:
        raise RuntimeError("Unexpected Rancher default roles require manual review.")
    changed = False
    if "user-base" not in defaults:
        api.request("PUT", "/v3/globalroles/user-base", {"newUserDefault": True}, token)
        changed = True
    if "user" in defaults:
        api.request("PUT", "/v3/globalroles/user", {"newUserDefault": False}, token)
        changed = True
    roles, _ = api.request("GET", "/v3/globalroles?limit=1000", token=token)
    if {role["id"] for role in roles["data"] if role.get("newUserDefault")} != {"user-base"}:
        raise RuntimeError("The login-only Rancher default role did not converge.")
    return changed


def ensure_server_url(api, token, hostname):
    setting, _ = api.request("GET", "/v3/settings/server-url", token=token)
    expected = f"https://{hostname}"
    value = setting.get("value") or ""
    if value and value != expected:
        raise RuntimeError("The existing Rancher server URL differs; refusing to replace it.")
    if value == expected:
        return False
    api.request("PUT", "/v3/settings/server-url", {"value": expected}, token)
    setting, _ = api.request("GET", "/v3/settings/server-url", token=token)
    if setting.get("value") != expected:
        raise RuntimeError("The Rancher server URL did not converge.")
    return True


def cleanup_setup_user(api, admin_token, username, owner):
    users, _ = api.request("GET", "/v3/users?limit=1000", token=admin_token)
    matches = [user for user in users["data"] if user.get("username") == username]
    if len(matches) > 1:
        raise RuntimeError("More than one temporary Rancher setup user exists.")
    if not matches:
        return
    user = matches[0]
    if user.get("labels", {}).get(OWNER_LABEL) != owner:
        raise RuntimeError("Refusing to delete an unowned Rancher setup user.")
    user_id = user["id"]
    for collection in ("tokens", "globalrolebindings"):
        items, _ = api.request("GET", f"/v3/{collection}?limit=1000", token=admin_token)
        for item in items["data"]:
            if item.get("userId") == user_id:
                api.request("DELETE", f"/v3/{collection}/{quote(item['id'], safe='')}", token=admin_token)
    api.request("DELETE", "/v3/users/" + quote(user_id, safe=""), token=admin_token)
    for _ in range(30):
        users, _ = api.request("GET", "/v3/users?limit=1000", token=admin_token)
        if not any(item.get("id") == user_id for item in users["data"]):
            return
        time.sleep(2)
    raise RuntimeError("The temporary Rancher setup user was not removed.")


def enable_directory(api, admin_token, config, expected):
    test_user = config.get("setup_directory_user")
    test_password = config.get("setup_directory_password")
    if not test_user or not test_password:
        raise RuntimeError("A disposable directory identity is required to enable Rancher AD.")
    username = test_user + "-local"
    owner = test_user
    users, _ = api.request("GET", "/v3/users?limit=1000", token=admin_token)
    if any(user.get("username") == username for user in users["data"]):
        raise RuntimeError("The temporary Rancher setup username already exists.")

    local_password = "A1z" + secrets.token_urlsafe(36)
    setup_token = None
    directory_token = None
    try:
        user, _ = api.request(
            "POST", "/v3/users",
            {
                "type": "user",
                "username": username,
                "name": "Ubuntu-Lab temporary Rancher setup",
                "description": "Disposable directory configuration administrator",
                "password": local_password,
                "enabled": True,
                "mustChangePassword": False,
                "labels": {OWNER_LABEL: owner},
            },
            admin_token,
        )
        api.request(
            "POST", "/v3/globalrolebindings",
            {"type": "globalRoleBinding", "userId": user["id"], "globalRoleId": "admin",
             "labels": {OWNER_LABEL: owner}},
            admin_token,
        )
        setup_token = api.login(username, local_password)
        for attempt in range(30):
            try:
                api.request("GET", "/v3/authConfigs/activedirectory", token=setup_token)
                break
            except APIError as error:
                if error.status not in (401, 403) or attempt == 29:
                    raise
                time.sleep(2)
        _, directory_token = api.request(
            "POST", "/v3/activeDirectoryConfigs/activedirectory?action=testAndApply",
            {
                "activeDirectoryConfig": expected | {"serviceAccountPassword": config["directory_password"]},
                "username": test_user,
                "password": test_password,
                "enabled": True,
            },
            setup_token,
        )
        if not directory_token:
            raise RuntimeError("Rancher did not return the temporary AD setup session.")
    finally:
        logout_errors = []
        for token in (directory_token, setup_token):
            if token:
                try:
                    api.logout(token)
                except (APIError, OSError, http.client.HTTPException) as error:
                    logout_errors.append(str(error))
        cleanup_setup_user(api, admin_token, username, owner)
        if logout_errors:
            raise RuntimeError("Temporary Rancher session cleanup failed: " + "; ".join(logout_errors))


def ensure_admin_group(api, token, domain_dn):
    expected = "activedirectory_group://CN=Domain Admins,CN=Users," + domain_dn
    bindings, _ = api.request("GET", "/v3/globalrolebindings?limit=1000", token=token)
    matches = [
        binding for binding in bindings["data"]
        if binding.get("groupPrincipalId") == expected and binding.get("globalRoleId") == "admin"
    ]
    if len(matches) > 1:
        raise RuntimeError("Multiple Domain Admins Rancher bindings require manual review.")
    if matches:
        if matches[0].get("labels", {}).get(MANAGED_LABEL) != "ubuntu-lab":
            raise RuntimeError("Refusing to adopt an unowned Domain Admins Rancher binding.")
        return False
    api.request(
        "POST", "/v3/globalrolebindings",
        {"type": "globalRoleBinding", "groupPrincipalId": expected, "globalRoleId": "admin",
         "labels": {MANAGED_LABEL: "ubuntu-lab"}},
        token,
    )
    return True


def configure(config):
    api = RancherAPI(config["hostname"], config["address"], config["ca_file"])
    admin_token = api.login("admin", config["admin_password"])
    try:
        actual, _ = api.request("GET", "/v3/authConfigs/activedirectory", token=admin_token)
        enabled = actual.get("enabled", False)
        expected = directory_config(config)
        if enabled:
            require_directory_config(actual, expected)
        changed = ensure_defaults(api, admin_token, enabled)
        changed = ensure_server_url(api, admin_token, config["hostname"]) or changed
        if not enabled:
            enable_directory(api, admin_token, config, expected)
            changed = True
        actual, _ = api.request("GET", "/v3/authConfigs/activedirectory", token=admin_token)
        require_directory_config(actual, expected)
        changed = ensure_admin_group(api, admin_token, config["domain_dn"]) or changed
        return changed
    finally:
        api.logout(admin_token)


def main():
    config = json.load(sys.stdin)
    changed = configure(config)
    print("changed" if changed else "unchanged")


if __name__ == "__main__":
    try:
        main()
    except (APIError, RuntimeError, OSError, ValueError, KeyError, http.client.HTTPException) as error:
        print(f"Rancher configuration failed: {error}", file=sys.stderr)
        sys.exit(1)
