"""The secrets inventory matches the code and the manifests (SR-05, #30).

`docs/architecture/secrets.md` must name every variable `config.py` requires, every key the
Kubernetes manifests read from a Secret, and nothing that does not exist any more; the
`.env.example` must cover the required variables with placeholders only.
"""

import re
from pathlib import Path

from doctorholiday.config import Settings

ROOT = Path(__file__).resolve().parents[2]
SECRETS_DOC = (ROOT / "docs/architecture/secrets.md").read_text(encoding="utf-8")
ENV_EXAMPLE = (ROOT / "backend/.env.example").read_text(encoding="utf-8")


def _required_variables() -> set[str]:
    return {name.upper() for name, field in Settings.model_fields.items() if field.is_required()}


def test_the_doc_names_every_variable_config_requires() -> None:
    required = _required_variables()

    assert required == {"DATABASE_URL", "MFA_ENCRYPTION_KEY", "ALLOWED_ORIGINS"}
    for name in sorted(required):
        assert f"`{name}`" in SECRETS_DOC, f"{name} is required by config.py but not in secrets.md"


def test_the_doc_names_every_key_the_manifests_read_from_a_secret() -> None:
    keys: set[str] = set()
    for manifest in (ROOT / "infrastructure/k8s").glob("*.yaml"):
        text = manifest.read_text(encoding="utf-8")
        keys |= set(re.findall(r"secretKeyRef:\s+name: [\w-]+\s+key: (\w+)", text))

    assert keys, "no secretKeyRef found, the pattern is out of date"
    for key in sorted(keys):
        assert f"`{key}`" in SECRETS_DOC, f"{key} is read from a Secret but not in secrets.md"


def test_a_removed_secret_is_only_mentioned_as_removed() -> None:
    # SESSION_SECRET was removed in #59; the doc may say so, but must not list it as a secret.
    rows = [line for line in SECRETS_DOC.splitlines() if line.startswith("| `")]

    assert not [line for line in rows if "SESSION_SECRET" in line]


def test_env_example_has_every_required_variable_with_a_placeholder() -> None:
    values = dict(
        line.split("=", 1)
        for line in ENV_EXAMPLE.splitlines()
        if "=" in line and not line.startswith("#")
    )

    for name in ("DATABASE_URL", "MFA_ENCRYPTION_KEY"):
        assert "CHANGE_ME" in values[name], f"{name} in .env.example must be a placeholder"
    assert "ALLOWED_ORIGINS" in values


def test_manifests_never_give_a_secret_as_a_value() -> None:
    secret_names = {"DATABASE_URL", "MFA_ENCRYPTION_KEY"}
    seen = 0
    for manifest in (ROOT / "infrastructure/k8s").glob("*.yaml"):
        text = manifest.read_text(encoding="utf-8")
        for name, next_key in re.findall(r"- name: (\w+)\n\s+(\w+):", text):
            if name in secret_names or re.search(r"(PASSWORD|SECRET|TOKEN|KEY)$", name):
                seen += 1
                assert next_key == "valueFrom", f"{manifest.name}: {name} is set as a value"

    assert seen >= len(secret_names)
