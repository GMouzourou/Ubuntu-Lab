import argparse
import sys
import warnings
from datetime import datetime, timezone
from getpass import GetPassWarning, getpass
from pathlib import Path

import yaml
from ansible.errors import AnsibleError
from ansible.parsing.vault import VaultLib, VaultSecret, parse_vaulttext_envelope
from cryptography import x509
from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization

from action_plugins.lab_rke2_token import locked_vault, write_encrypted_vault


PROJECT = Path(__file__).resolve().parents[1]


class VaultMappingLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        mapping = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str) or key in mapping:
                raise yaml.YAMLError("Expected unique string keys")
            mapping[key] = self.construct_object(value_node, deep=deep)
        return mapping


def prompt_secret(prompt):
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        return getpass(prompt).encode()


def check_ca(cert, path_length, now):
    constraints = cert.extensions.get_extension_for_class(x509.BasicConstraints)
    usage = cert.extensions.get_extension_for_class(x509.KeyUsage)
    if not (constraints.critical and constraints.value.ca
            and constraints.value.path_length == path_length
            and usage.critical and usage.value.key_cert_sign and usage.value.crl_sign
            and cert.not_valid_before_utc <= now < cert.not_valid_after_utc):
        raise ValueError("Unexpected CA profile")


def read_intermediate(role, source, cert, prompt):
    try:
        key = serialization.load_pem_private_key(source.read_bytes(), prompt(f"{role} key passphrase: "))
        if key.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        ) != cert.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        ):
            raise ValueError("Key mismatch")
        return key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        ).decode("ascii")
    except (OSError, ValueError, TypeError, UnsupportedAlgorithm):
        raise AnsibleError(f"Cannot unlock the {role} intermediate or it does not match its certificate.") from None


def import_intermediates(vault_path, cert_dir, rke2_key, workload_key, prompt=prompt_secret):
    with locked_vault(vault_path):
        if not vault_path.is_file():
            raise AnsibleError("Create the whole-file encrypted application Vault before importing keys.")
        encrypted = vault_path.read_bytes()
        if not encrypted.startswith(b"$ANSIBLE_VAULT;"):
            raise AnsibleError("The destination must be a whole-file encrypted Ansible Vault.")
        try:
            _, _, _, vault_id = parse_vaulttext_envelope(encrypted)
            vault = VaultLib([(vault_id, VaultSecret(prompt("Vault password: ")))])
            data = yaml.load(vault.decrypt(encrypted), Loader=VaultMappingLoader)
        except (AnsibleError, yaml.YAMLError, ValueError):
            raise AnsibleError("Cannot unlock or parse the Vault. Check the password and YAML mappings.") from None
        if not isinstance(data, dict) or not isinstance(data.get("applications"), dict):
            raise AnsibleError("The Vault must contain an applications mapping.")
        pki = data.get("pki", {})
        if not isinstance(pki, dict):
            raise AnsibleError("The Vault pki section must be a mapping.")

        try:
            now = datetime.now(timezone.utc)
            root = x509.load_pem_x509_certificate((cert_dir / "root-ca.pem").read_bytes())
            check_ca(root, 2, now)
            root.verify_directly_issued_by(root)
            certificates = {}
            for role, length in (("rke2", 1), ("workload", 0)):
                cert = x509.load_pem_x509_certificate((cert_dir / f"{role}-intermediate-ca.pem").read_bytes())
                check_ca(cert, length, now)
                cert.verify_directly_issued_by(root)
                certificates[role] = cert
        except (OSError, ValueError, TypeError, InvalidSignature, UnsupportedAlgorithm,
                x509.ExtensionNotFound, x509.DuplicateExtension):
            raise AnsibleError("Cannot verify the staged public CA certificates against the lab CA profile.") from None

        updates = {}
        for role, source in (("rke2", rke2_key), ("workload", workload_key)):
            field = f"{role}_intermediate_ca_key"
            pem = read_intermediate(role, source, certificates[role], prompt)
            if field not in pki:
                updates[field] = pem
                continue
            try:
                original = serialization.load_pem_private_key(pki[field].encode("ascii"), None)
            except (AttributeError, ValueError, TypeError, UnsupportedAlgorithm):
                raise AnsibleError(f"Refusing to replace the existing {role} signing-key value.") from None
            if original.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            ).decode("ascii") != pem:
                raise AnsibleError(f"Refusing to replace the existing {role} signing key.")
        if not updates:
            return False
        data["pki"] = {**pki, **updates}
        write_encrypted_vault(vault_path, vault, data, vault_id)
        return True


def main():
    parser = argparse.ArgumentParser(description="Import only the two encrypted intermediate keys into inventory/vault.yml.")
    parser.add_argument("--rke2-key", type=Path, required=True)
    parser.add_argument("--workload-key", type=Path, required=True)
    args = parser.parse_args()
    try:
        changed = import_intermediates(
            PROJECT / "inventory/vault.yml", PROJECT / "inventory/pki", args.rke2_key, args.workload_key
        )
    except AnsibleError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except (EOFError, GetPassWarning, KeyboardInterrupt):
        print("Error: import stopped; use an interactive terminal with hidden input.", file=sys.stderr)
        return 1
    except OSError:
        print("Error: cannot access or persist the encrypted Vault. Check local files and permissions.", file=sys.stderr)
        return 1
    print("Both intermediate keys are in the encrypted Vault." if changed else "Both intermediate keys already match.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
