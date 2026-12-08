"""A reader of TOML 1.1, for `.codex/config.toml`: Python 3.10 has none and planmap has no dependencies.

It answers two questions of `setup`: is the file TOML at all, and what does it already say
about `mcp_servers`. Strings, arrays and inline tables are returned as they read; numbers,
booleans and dates are only checked for their shape and come back as `Scalar`.
"""

from __future__ import annotations

import re

MAX_DEPTH = 100
_BARE = re.compile(r"[A-Za-z0-9_-]+")
_DIGITS = r"[0-9](?:_?[0-9])*"
_TIME = r"[0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]+)?)?"  # seconds may be left out
_SCALAR = re.compile(
    r"(?:true|false"
    rf"|[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}(?:[Tt ]{_TIME}(?:[Zz]|[+-][0-9]{{2}}:[0-9]{{2}})?)?"
    rf"|{_TIME}"
    r"|0x[0-9A-Fa-f](?:_?[0-9A-Fa-f])*|0o[0-7](?:_?[0-7])*|0b[01](?:_?[01])*"
    r"|[+-]?(?:inf|nan)"
    rf"|[+-]?(?:0|[1-9](?:_?[0-9])*)(?:\.{_DIGITS})?(?:[eE][+-]?{_DIGITS})?"
    r")(?=[ \t\r\n#,\]}]|\Z)"
)
_ESCAPES = {"b": "\b", "e": "\x1b", "t": "\t", "n": "\n", "f": "\f", "r": "\r", '"': '"', "\\": "\\"}


class Invalid(Exception):
    """The text is not TOML. The message names a line, never what stands on it."""


class Scalar:
    """A number, boolean or date."""


class Inline(dict):
    """A table written as {...}: nothing may be added to it later."""


class Tables(list):
    """An array of tables, [[name]]."""


def parse(text: str) -> dict:
    """The top table of `text` (without a byte order mark)."""
    return _Reader(text).document()


class _Reader:
    def __init__(self, text: str):
        self.text = text.replace("\r\n", "\n")
        self.at = 0
        self.headed: set[int] = set()  # tables a header has named
        self.dotted: set[int] = set()  # tables made by dotted keys

    def fail(self):
        line = self.text.count("\n", 0, self.at) + 1
        raise Invalid(f"not valid TOML at line {line}")

    # characters

    def peek(self, count: int = 1) -> str:
        return self.text[self.at:self.at + count]

    def take(self, expected: str) -> bool:
        if not self.text.startswith(expected, self.at):
            return False
        self.at += len(expected)
        return True

    def need(self, expected: str) -> None:
        if not self.take(expected):
            self.fail()

    def blanks(self) -> None:
        while self.peek() in (" ", "\t"):
            self.at += 1

    def comment(self) -> None:
        if self.peek() == "#":
            end = self.text.find("\n", self.at)
            self.at = len(self.text) if end < 0 else end

    def space(self) -> None:
        """Blanks, comments and line ends, as allowed inside an array or an inline table."""
        while True:
            self.blanks()
            self.comment()
            if not self.take("\n"):
                return

    def end_of_line(self) -> None:
        self.blanks()
        self.comment()
        if self.at < len(self.text):
            self.need("\n")

    # structure

    def document(self) -> dict:
        top: dict = {}
        current = top
        while True:
            self.space()
            if self.at >= len(self.text):
                return top
            if self.take("[["):
                current = self.header(top, array=True)
            elif self.take("["):
                current = self.header(top, array=False)
            else:
                self.assign(current, 0)
            self.end_of_line()

    def header(self, top: dict, array: bool) -> dict:
        names = self.key()
        self.need("]]" if array else "]")
        table = top
        for name in names[:-1]:
            table = table.setdefault(name, {})
            if isinstance(table, Tables):
                table = table[-1]
            if type(table) is not dict:
                self.fail()
        last, found = names[-1], table.get(names[-1])
        if array:
            if found is None:
                found = table[last] = Tables()
            if not isinstance(found, Tables):
                self.fail()
            found.append({})
            return found[-1]
        if found is None:
            found = table[last] = {}
        if type(found) is not dict or id(found) in self.headed or id(found) in self.dotted:
            self.fail()
        self.headed.add(id(found))
        return found

    def assign(self, table: dict, depth: int) -> None:
        """`key = value` into `table`."""
        names = self.key()
        self.need("=")
        self.blanks()
        for name in names[:-1]:
            table = table.setdefault(name, {})
            if type(table) is not dict or id(table) in self.headed:
                self.fail()
            self.dotted.add(id(table))
        if names[-1] in table:
            self.fail()
        table[names[-1]] = self.value(depth)

    def key(self) -> list[str]:
        names = []
        while True:
            self.blanks()
            if self.peek() == '"':
                names.append(self.basic())
            elif self.peek() == "'":
                names.append(self.literal())
            else:
                found = _BARE.match(self.text, self.at)
                if not found:
                    self.fail()
                names.append(found.group())
                self.at = found.end()
            self.blanks()
            if not self.take("."):
                return names

    # values

    def value(self, depth: int):
        if depth > MAX_DEPTH:
            self.fail()
        if self.peek(3) == '"""':
            return self.basic_lines()
        if self.peek(3) == "'''":
            return self.literal_lines()
        if self.peek() == '"':
            return self.basic()
        if self.peek() == "'":
            return self.literal()
        if self.take("["):
            return self.array(depth + 1)
        if self.take("{"):
            return self.inline(depth + 1)
        found = _SCALAR.match(self.text, self.at)
        if not found:
            self.fail()
        self.at = found.end()
        return Scalar()

    def array(self, depth: int) -> list:
        items = []
        while True:
            self.space()
            if self.take("]"):
                return items
            items.append(self.value(depth))
            self.space()
            if not self.take(","):
                self.need("]")
                return items

    def inline(self, depth: int) -> Inline:
        table: dict = {}
        while True:
            self.space()
            if self.take("}"):
                return Inline(table)
            self.assign(table, depth)  # no line end between the key, "=" and the value
            self.space()
            if not self.take(","):
                self.need("}")
                return Inline(table)

    # strings

    def literal(self) -> str:
        self.need("'")
        end = self.text.find("'", self.at)
        if end < 0 or "\n" in self.text[self.at:end]:
            self.fail()
        found, self.at = self.text[self.at:end], end + 1
        return found

    def literal_lines(self) -> str:
        self.need("'''")
        self.take("\n")
        end = self.text.find("'''", self.at)
        if end < 0:
            self.fail()
        while self.text.startswith("'", end + 3):  # quotes right before the closing ones belong to the string
            end += 1
        found, self.at = self.text[self.at:end], end + 3
        return found

    def basic(self) -> str:
        self.need('"')
        parts = []
        while True:
            char = self.peek()
            if char in ("", "\n"):
                self.fail()
            self.at += 1
            if char == '"':
                return "".join(parts)
            parts.append(self.escape() if char == "\\" else char)

    def basic_lines(self) -> str:
        self.need('"""')
        self.take("\n")
        parts = []
        while True:
            if self.peek(3) == '"""':
                while self.peek(4) == '""""':
                    parts.append('"')
                    self.at += 1
                self.at += 3
                return "".join(parts)
            char = self.peek()
            if char == "":
                self.fail()
            self.at += 1
            if char != "\\":
                parts.append(char)
                continue
            rest = self.at
            self.blanks()
            if self.take("\n"):  # a backslash at the end of a line eats the white space that follows
                while self.peek() in (" ", "\t", "\n"):
                    self.at += 1
                continue
            self.at = rest
            parts.append(self.escape())

    def escape(self) -> str:
        char = self.peek()
        self.at += 1
        if char in _ESCAPES:
            return _ESCAPES[char]
        size = {"x": 2, "u": 4, "U": 8}.get(char)
        digits = self.peek(size) if size else ""
        if not size or len(digits) != size or not re.fullmatch(r"[0-9A-Fa-f]+", digits):
            self.fail()
        code = int(digits, 16)
        if code > 0x10FFFF or 0xD800 <= code <= 0xDFFF:
            self.fail()
        self.at += size
        return chr(code)
