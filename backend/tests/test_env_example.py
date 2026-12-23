"""Contract tests for backend/.env.example.

The example file is what a new user copies to `.env` before the first run, so
whatever it ships becomes a live credential the app sends on every request.
A placeholder token is not a harmless default: GitHub answers 401 Bad
credentials for *any* token it does not recognise, on public endpoints too, so
the placeholder turns every route into a 404 while a blank line would have
worked (60 req/hr unauthenticated).

These tests pin that contract. Deliberately stdlib-only and free of any
`app.*` import so the module runs standalone under plain `pytest` regardless
of which other test modules or conftest.py files are present.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ENV_EXAMPLE = Path(__file__).resolve().parents[1] / ".env.example"

# Values that look like a credential GitHub/OpenAI would reject. Kept as
# patterns rather than literals so a renamed placeholder is still caught.
CREDENTIAL_SHAPED = re.compile(
    r"""^(
          gh[pousr]_[A-Za-z0-9]{8,}        # GitHub classic PAT / OAuth / app tokens
        | github_pat_[A-Za-z0-9_]{8,}      # GitHub fine-grained PAT
        | sk-[A-Za-z0-9_-]{8,}             # OpenAI-style secret key
    )$""",
    re.VERBOSE,
)


def parse_env_file(path: Path) -> dict[str, str]:
    """Parse a dotenv file the way pydantic-settings / python-dotenv would."""
    values: dict[str, str] = {}
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip()
    return values


@pytest.fixture(scope="module")
def env_values() -> dict[str, str]:
    return parse_env_file(ENV_EXAMPLE)


def test_env_example_exists():
    assert ENV_EXAMPLE.is_file(), f"missing {ENV_EXAMPLE}"


def test_github_token_is_blank(env_values):
    """A blank GITHUB_TOKEN is the only safe default.

    GitHub 401s an unrecognised token on every endpoint, including public
    ones, so a placeholder is strictly worse than no token at all.
    """
    assert "GITHUB_TOKEN" in env_values, "GITHUB_TOKEN must stay documented"
    assert env_values["GITHUB_TOKEN"] == "", (
        "GITHUB_TOKEN must ship blank, not with a placeholder: a bogus token "
        f"makes GitHub 401 every request, got {env_values['GITHUB_TOKEN']!r}"
    )


def test_no_value_is_a_credential_shaped_placeholder(env_values):
    """No shipped value may parse as a token a provider would reject."""
    offenders = {
        key: value
        for key, value in env_values.items()
        if CREDENTIAL_SHAPED.match(value)
    }
    assert not offenders, (
        "these keys ship a credential-shaped placeholder that the provider "
        f"will reject: {sorted(offenders)}"
    )


def test_openai_key_is_documented_and_non_empty(env_values):
    """OPENAI_API_KEY must stay non-empty.

    readme_analyzer builds the OpenAI client at import time, so an empty
    value raises before the app can serve /health.
    """
    assert "OPENAI_API_KEY" in env_values, "OPENAI_API_KEY must stay documented"
    assert env_values["OPENAI_API_KEY"] != "", (
        "OPENAI_API_KEY must not ship empty — the client is constructed at "
        "import time and an empty value stops the server from booting"
    )


def test_both_keys_are_documented(env_values):
    assert set(env_values) == {"GITHUB_TOKEN", "OPENAI_API_KEY"}, (
        f"unexpected key set: {sorted(env_values)}"
    )


def test_placeholder_warning_is_present():
    """The file must say why a placeholder token breaks the app."""
    text = ENV_EXAMPLE.read_text()
    assert "placeholder" in text.lower(), (
        "the example should warn that a placeholder token 401s every request"
    )
    assert "401" in text, "the example should name the failure it prevents"
