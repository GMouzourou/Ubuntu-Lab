import base64
import binascii
import secrets

import yaml


def lab_vault_encrypted(content):
    if content.startswith("$ANSIBLE_VAULT;"):
        return True
    try:
        node = yaml.compose(content)
    except yaml.YAMLError:
        raise ValueError("invalid Vault document") from None

    def encrypted_values(value):
        if isinstance(value, yaml.MappingNode):
            return bool(value.value) and all(encrypted_values(item) for _, item in value.value)
        return (
            isinstance(value, yaml.ScalarNode)
            and value.tag == "!vault"
            and value.value.startswith("$ANSIBLE_VAULT;")
        )

    return encrypted_values(node)


def lab_resolve_credential(secret, source, overrides):
    name = source["credential"]
    if not isinstance(overrides, dict):
        raise ValueError("credential overrides must be a mapping")
    if name in overrides and (not isinstance(overrides[name], str) or not overrides[name]):
        raise ValueError(f"{name}: the explicit override must be a nonempty string")

    if secret is not None:
        if not isinstance(secret, dict):
            raise ValueError(f"{name}: invalid credential Secret")
        metadata = secret.get("metadata")
        data = secret.get("data")
        if not isinstance(metadata, dict) or not isinstance(data, dict):
            raise ValueError(f"{name}: invalid credential Secret metadata or data")
        labels = metadata.get("labels", {})
        if (
            secret.get("type") != "Opaque"
            or not isinstance(labels, dict)
            or labels.get("app.kubernetes.io/managed-by") != "ubuntu-lab"
        ):
            raise ValueError(f"{name}: refusing an unrelated credential Secret")
        encoded = data.get(source["data_key"])
        if not isinstance(encoded, str):
            raise ValueError(f"{name}: the existing Secret is missing its credential key")
        try:
            value = base64.b64decode(encoded, validate=True).decode("utf-8")
        except (ValueError, binascii.Error, UnicodeError):
            raise ValueError(f"{name}: the existing credential encoding is invalid") from None
        if not value:
            raise ValueError(f"{name}: the existing credential is empty")
        if name in overrides and overrides[name] != value:
            raise ValueError(f"{name}: the override differs from the existing Secret; refusing rotation")
        return value

    if source.get("persistent_data", False):
        raise ValueError(f"{name}: credentials are missing for existing data; use an explicit recovery procedure")
    if source.get("required", False):
        raise ValueError(f"{name}: the dependency credential Secret must already exist")
    if name in overrides:
        return overrides[name]
    if not source.get("generate", False):
        raise ValueError(f"{name}: supply this human-login credential in the encrypted Vault")
    return secrets.token_urlsafe(48)


class FilterModule:
    def filters(self):
        return {
            "lab_resolve_credential": lab_resolve_credential,
            "lab_vault_encrypted": lab_vault_encrypted,
        }
