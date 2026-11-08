import fcntl
import os
import re
import secrets
import tempfile
from contextlib import contextmanager
from pathlib import Path

import yaml
from ansible.errors import AnsibleError
from ansible.parsing.vault import match_encrypt_secret, parse_vaulttext_envelope
from ansible.plugins.action import ActionBase


@contextmanager
def locked_vault(path):
    lock = os.open(str(path) + ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if path.is_symlink():
            raise AnsibleError("Refusing a symlink as the Vault destination")
        yield
    finally:
        os.close(lock)


def write_encrypted_vault(path, vault, data, vault_id):
    matching = [(name, secret) for name, secret in (vault.secrets or []) if name == vault_id]
    if not matching:
        raise AnsibleError("Supply the matching Vault password before updating the Vault")
    vault_id, secret = match_encrypt_secret(matching)
    encrypted = vault.encrypt(yaml.safe_dump(data).encode(), secret=secret, vault_id=vault_id)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".rke2-vault-", delete=False) as output:
            temporary = Path(output.name)
            os.fchmod(output.fileno(), 0o600)
            output.write(encrypted)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        temporary = None
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if temporary is not None:
            temporary.unlink()


def ensure_token(path, vault):
    path = Path(path)
    with locked_vault(path):
        data = {}
        available = vault.secrets or []
        vault_id = available[0][0] if available else "default"
        if path.exists():
            encrypted = path.read_bytes()
            if not encrypted.startswith(b"$ANSIBLE_VAULT;"):
                raise AnsibleError("Token generation requires a whole-file encrypted consolidated Vault")
            _, _, _, vault_id = parse_vaulttext_envelope(encrypted)
            data = yaml.safe_load(vault.decrypt(encrypted))
            if not isinstance(data, dict):
                raise AnsibleError("The consolidated Vault must contain a mapping")
        rke2 = data.get("rke2", {})
        if not isinstance(rke2, dict):
            raise AnsibleError("The rke2 Vault section must contain a mapping")
        if "rke2_token" in rke2:
            token = rke2["rke2_token"]
            if not isinstance(token, str) or not re.fullmatch(r"[A-Fa-f0-9]{64,}", token):
                raise AnsibleError("The existing token is invalid; refusing to replace it")
            return False

        data["rke2"] = {**rke2, "rke2_token": secrets.token_hex(48)}
        write_encrypted_vault(path, vault, data, vault_id)
        return True


class ActionModule(ActionBase):
    def run(self, tmp=None, task_vars=None):
        result = super().run(tmp, task_vars)
        if set(self._task.args) != {"path"}:
            raise AnsibleError("lab_rke2_token requires only the consolidated Vault path")
        path = self._task.args["path"]
        if not isinstance(path, str) or not Path(path).is_absolute():
            raise AnsibleError("The consolidated token Vault path must be an absolute path")
        if self._task.check_mode:
            raise AnsibleError("Token generation must run explicitly, not in check mode")
        try:
            result["changed"] = ensure_token(path, self._loader._vault)
        except (OSError, yaml.YAMLError):
            raise AnsibleError("Cannot persist the encrypted token Vault; no cluster credentials were changed") from None
        return result
