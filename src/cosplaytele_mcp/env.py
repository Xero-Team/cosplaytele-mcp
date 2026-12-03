"""Minimal ``.env`` reader for the command-line entry point.

``python-dotenv`` is not a dependency of this package, so this module implements
only the syntax a deployment file needs: ``KEY=value``, ``export KEY=value``,
comments, blank lines, quoted values, and inline comments after unquoted values.
Values already present in the environment always win, so a stale ``.env`` cannot
shadow the real deployment environment.
"""

from __future__ import annotations

import os
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping, MutableMapping
    from pathlib import Path

_LINE = re.compile(r"^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$")
_ESCAPES = {"\\": "\\", '"': '"', "n": "\n", "r": "\r", "t": "\t"}


def _unquote(value: str) -> str:
    text = value.strip()
    if not text:
        return ""
    quote = text[0]
    if quote in {'"', "'"}:
        body = text[1:]
        if quote == "'":
            end = body.find("'")
            return body if end < 0 else body[:end]
        out: list[str] = []
        index = 0
        while index < len(body):
            char = body[index]
            if char == "\\" and index + 1 < len(body):
                index += 1
                out.append(_ESCAPES.get(body[index], body[index]))
            elif char == '"':
                break
            else:
                out.append(char)
            index += 1
        return "".join(out)
    comment = re.search(r"\s#", text)
    if comment is not None:
        text = text[: comment.start()]
    return text.strip()


def parse_dotenv(text: str) -> dict[str, str]:
    """Parse dotenv text into a mapping. Malformed lines are skipped."""
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = _LINE.match(line)
        if match is None:
            continue
        name, value = match.groups()
        values[name] = _unquote(value)
    return values


def load_dotenv(
    path: Path | str,
    environ: MutableMapping[str, str] | None = None,
) -> list[str]:
    """Load ``path`` into ``environ`` without overriding existing values.

    Returns the variable names that were actually set, so callers can log what
    came from the file without printing the secret values.
    """
    target = os.fspath(path)
    try:
        text = open(target, encoding="utf-8").read()  # noqa: PTH123, SIM115
    except FileNotFoundError, IsADirectoryError, PermissionError:
        return []
    target_env = os.environ if environ is None else environ
    applied: list[str] = []
    for name, value in parse_dotenv(text).items():
        if name in target_env:
            continue
        target_env[name] = value
        applied.append(name)
    return applied


def resolve(name: str, environ: Mapping[str, str] | None = None) -> str | None:
    """Return a stripped environment value, treating blanks as unset."""
    target_env = os.environ if environ is None else environ
    value = target_env.get(name)
    if value is None:
        return None
    text = value.strip()
    return text or None
