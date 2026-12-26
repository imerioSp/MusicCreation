"""Mask channel names, aliases and IDs from CHANNELS_CONFIG in GitHub Actions logs.

GitHub masks a secret's full value, not the substrings inside it. This helper
prints one ``::add-mask::`` command per sensitive string so later log lines
cannot reveal channel names, aliases, slugs or IDs. It never prints the values
outside those mask commands.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

_SKIP_KEYS = {"env_suffix"}


def _walk(value: object, key: str = "") -> list[str]:
    found: list[str] = []
    if isinstance(value, dict):
        for child_key, child in value.items():
            found.extend(_walk(child, str(child_key)))
    elif isinstance(value, list):
        for child in value:
            found.extend(_walk(child, key))
    elif isinstance(value, (str, int)) and key not in _SKIP_KEYS:
        text = str(value).strip()
        if len(text) >= 3:
            found.append(text)
    return found


def mask_values() -> list[str]:
    values: list[str] = []
    raw = str(os.environ.get("CHANNELS_CONFIG") or "").strip()
    if raw:
        try:
            text = raw if raw.startswith("{") else Path(raw).read_text(encoding="utf-8")
            data = json.loads(text)
        except (OSError, ValueError):
            data = None
        if data is not None:
            values.extend(_walk(data))
    state_repo = str(os.environ.get("STATE_REPO") or "").strip()
    if len(state_repo) >= 3:
        values.append(state_repo)
        if "/" in state_repo:
            repo_name = state_repo.split("/", 1)[1].strip()
            if len(repo_name) >= 3:
                values.append(repo_name)
    # Longest first so a longer alias is masked before a shorter substring.
    return sorted(dict.fromkeys(values), key=len, reverse=True)


def main() -> int:
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return 0
    for value in mask_values():
        # Mask commands are consumed by the runner and are not echoed as plain text.
        sys.stdout.write(f"::add-mask::{value}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
