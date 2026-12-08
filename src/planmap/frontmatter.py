"""A deliberately small subset of YAML frontmatter.

Only what planmap writes (plus harmless hand edits) is understood. Anything
planmap does not know is kept verbatim, and anything it cannot read raises
ParseError, so a file is never rewritten with parts silently missing.
"""

from __future__ import annotations

import json
import re

from .errors import ParseError

KEY_LINE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*):(?:[ \t]+(.*?))?[ \t]*$")
_NEEDS_QUOTES_START = tuple("-?:,[]{}#&*!|>'\"%@`")
_YAML_WORDS = {"null", "~", "true", "false", "yes", "no", "on", "off"}
# What a YAML reader would turn into a number or a date: written plain, it would change type.
_NUMBERISH = re.compile(
    r"^[+-]?(\d[\d_]*(\.[\d_]*)?([eE][+-]?\d+)?|\.\d[\d_]*([eE][+-]?\d+)?|0[xX][0-9a-fA-F_]+"
    r"|0[oO][0-7_]+|0[bB][01_]+|\d[\d_]*(:[0-5]?\d)+(\.\d*)?|\.(inf|nan))$"
    r"|^\d{4}-\d{1,2}-\d{1,2}([Tt ][ \t]*\d.*)?$",
    re.IGNORECASE)


def split_document(text: str) -> tuple[list[str], str, str]:
    """Return (frontmatter lines, body, what was cut off the end of the body)."""
    text = text.removeprefix("\ufeff").replace("\r\n", "\n")
    lines = text.split("\n")
    if has_conflict_markers(lines):
        raise ParseError("unresolved git conflict markers")
    if not lines or lines[0].rstrip() != "---":
        raise ParseError("file does not start with '---' frontmatter")
    for index in range(1, len(lines)):
        if lines[index].rstrip() == "---":
            rest = "\n".join(lines[index + 1 :])
            kept = rest.rstrip()
            return lines[1:index], kept.lstrip("\n"), rest[len(kept) :]
    raise ParseError("frontmatter is not closed with '---'")


def has_conflict_markers(lines: list[str]) -> bool:
    opened = any(line.startswith("<<<<<<< ") for line in lines)
    return opened and any(line.startswith(">>>>>>> ") for line in lines)


def group_entries(lines: list[str]) -> list[tuple[str | None, str, list[str]]]:
    """Group lines into (key, inline value, following lines).

    Entries with key None are comments written at the left edge. They do not
    end the block of the key above them.
    """
    entries: list[tuple[str | None, str, list[str]]] = []
    block: list[str] | None = None  # lines of the latest key
    for line in lines:
        match = KEY_LINE.match(line)
        if match:
            block = []
            entries.append((match.group(1), match.group(2) or "", block))
        elif not line.strip() or line[0] in " \t" or line.startswith("- ") or line == "-":
            if block is not None:
                block.append(line)
            elif line.strip():
                raise ParseError(f"unexpected frontmatter line: {line.strip()[:60]!r}")
        elif line.startswith("#"):
            entries.append((None, line, []))
        else:
            raise ParseError(f"unexpected frontmatter line: {line.strip()[:60]!r}")
    return entries


def decode_scalar(raw: str) -> str | None:
    raw = raw.strip()
    if raw in ("", "null", "~"):
        return None
    if raw.startswith('"'):
        try:
            value = json.loads(raw)
        except ValueError:
            raise ParseError(f"bad double-quoted value: {raw[:60]}") from None
        if not isinstance(value, str):
            raise ParseError(f"bad double-quoted value: {raw[:60]}")
        return value
    if raw.startswith("'"):
        if len(raw) < 2 or not raw.endswith("'"):
            raise ParseError(f"bad single-quoted value: {raw[:60]}")
        return raw[1:-1].replace("''", "'")
    if raw in ("|", ">", "|-", ">-", "|+", ">+"):
        raise ParseError("multi-line YAML values are not supported for this field")
    # A '#' stays part of the value: dropping it as a comment would lose text.
    return raw


def encode_scalar(value: str | None) -> str:
    if value is None:
        return ""
    plain_is_safe = (
        value != ""
        and value == value.strip()
        and not value.startswith(_NEEDS_QUOTES_START)
        and ": " not in value
        and " #" not in value
        and not value.endswith(":")
        and value.lower() not in _YAML_WORDS
        and not _NUMBERISH.match(value)
        and value.isprintable()
    )
    if plain_is_safe:
        return value
    encoded = json.dumps(value, ensure_ascii=False)
    # Characters YAML treats as line breaks but JSON leaves unescaped.
    return re.sub("[\u007f-\u009f\u2028\u2029]", lambda m: f"\\u{ord(m.group()):04x}", encoded)


def decode_list(inline: str, block: list[str]) -> list[str]:
    inline = inline.strip()
    rows = [line.strip() for line in block if line.strip() and not line.strip().startswith("#")]
    if inline:
        if rows:
            raise ParseError("list has both an inline value and indented lines")
        if inline in ("null", "~"):
            return []
        if not (inline.startswith("[") and inline.endswith("]")):
            raise ParseError(f"expected a list like [A, B], got: {inline[:60]}")
        parts = [part.strip() for part in inline[1:-1].split(",")]
        items = [decode_scalar(part) for part in parts if part]
    else:
        items = []
        for row in rows:
            if not row.startswith("- "):
                raise ParseError(f"expected '- item', got: {row[:60]}")
            items.append(decode_scalar(row[2:]))
    if any(item is None for item in items):
        raise ParseError("empty item in list")
    return items  # type: ignore[return-value]


def decode_maps(inline: str, block: list[str]) -> list[list[tuple[str, str]]]:
    """Decode a block list of flat maps into lists of (key, raw value)."""
    inline = inline.strip()
    rows = [line for line in block if line.strip() and not line.strip().startswith("#")]
    if inline:
        if inline in ("[]", "null", "~") and not rows:
            return []
        raise ParseError("expected an indented list of '- key: value' blocks")
    maps: list[list[tuple[str, str]]] = []
    for row in rows:
        text = row.strip()
        if text.startswith("- "):
            maps.append([])
            text = text[2:].strip()
        if not maps:
            raise ParseError(f"expected '- key: value', got: {text[:60]}")
        match = KEY_LINE.match(text)
        if not match:
            raise ParseError(f"expected 'key: value', got: {text[:60]}")
        if any(key == match.group(1) for key, _ in maps[-1]):
            raise ParseError(f"duplicate key '{match.group(1)}' in list item")
        maps[-1].append((match.group(1), match.group(2) or ""))
    return maps
