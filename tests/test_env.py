from __future__ import annotations

from typing import TYPE_CHECKING

from cosplaytele_mcp.env import load_dotenv, parse_dotenv, resolve

if TYPE_CHECKING:
    from pathlib import Path


def test_parse_plain_pairs() -> None:
    assert parse_dotenv("A=1\nB=two\n") == {"A": "1", "B": "two"}


def test_parse_skips_comments_and_blank_lines() -> None:
    text = """
    # comment
    A=1

    export B=2
    """
    assert parse_dotenv(text) == {"A": "1", "B": "2"}


def test_parse_quotes_and_inline_comments() -> None:
    text = """
    A="quoted value" # trailing
    B='literal $value'
    C=plain # comment
    D="line\\nbreak"
    E=
    """
    assert parse_dotenv(text) == {
        "A": "quoted value",
        "B": "literal $value",
        "C": "plain",
        "D": "line\nbreak",
        "E": "",
    }


def test_parse_ignores_malformed_lines() -> None:
    assert parse_dotenv("not a pair\n=novalue\n1A=x\n") == {}


def test_load_dotenv_does_not_override(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text("A=from-file\nB=from-file\n", encoding="utf-8")
    environ = {"B": "from-process"}
    applied = load_dotenv(path, environ)
    assert applied == ["A"]
    assert environ == {"A": "from-file", "B": "from-process"}


def test_load_dotenv_ignores_a_missing_file(tmp_path: Path) -> None:
    environ: dict[str, str] = {}
    assert load_dotenv(tmp_path / "missing.env", environ) == []
    assert environ == {}


def test_resolve_treats_blank_as_unset() -> None:
    assert resolve("TOKEN", {"TOKEN": "  "}) is None
    assert resolve("TOKEN", {"TOKEN": " key "}) == "key"
    assert resolve("TOKEN", {}) is None
