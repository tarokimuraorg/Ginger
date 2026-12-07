from dataclasses import dataclass
from typing import List
from unicodedata import category

@dataclass(frozen=True)
class Token:
    kind: str   # KW, IDENT, SYM, INT, INT64, FLOAT, STRING, EOF, NEWLINE
    text: str
    pos: int

KEYWORDS = {
    "guarantee", "type", "typegroup", "register", "impl",
    "failureset", "func", "sig", "require","failure", "return",
    "guarantees", "in", "when", "extends",
    "builtin",
    "resolve",
    "try", "catch",  # Reserved so removed syntax cannot become identifiers.
    "let","var",
}

SYMBOLS_1 = set("{}():,=.+-*/<>")  # one-char
# special: "->" and "|"

_ESCAPES = {'"': '"', '\\': '\\', 'n': '\n', 't': '\t', 'r': '\r'}


def _read_string(src: str, start: int) -> tuple[str, int]:
    chars = []
    i = start + 1
    while i < len(src):
        char = src[i]
        if char == '"':
            return ''.join(chars), i + 1
        if char == '\\':
            i += 1
            if i == len(src) or src[i] not in _ESCAPES:
                raise SyntaxError(f"Invalid String escape at {i - 1}")
            char = _ESCAPES[src[i]]
        # isspace also includes four extra Cc characters, all forbidden here.
        elif category(char) in ('Cc', 'Cs') or (char.isspace() and char not in (' ', '\u3000')):
            raise SyntaxError(f"Invalid String character U+{ord(char):04X} at {i}")
        chars.append(char)
        i += 1
    raise SyntaxError(f"Unterminated String literal at {start}")


def tokenize(src: str) -> List[Token]:

    toks: List[Token] = []
    i, n = 0, len(src)

    def peek(k: int = 0) -> str:
        pos = i + k
        if pos >= n:
            return "\0"
        char = src[pos]
        if not char.isascii():
            raise SyntaxError(f"Non-ASCII character {char!r} (U+{ord(char):04X}) at {pos}")
        return char

    while i < n:
        c = peek()

        # newline
        if c == "\n":
            toks.append(Token("NEWLINE", "\\n", i))
            i += 1
            continue

        # whitespace
        if c in " \t\r\v\f":
            i += 1
            continue

        if c == '"':
            start = i
            value, i = _read_string(src, start)
            toks.append(Token("STRING", value, start))
            continue

        # line comment //
        if c == "/" and peek(1) == "/":
            # Comment contents are raw Unicode up to the next newline.
            while i < n and src[i] != "\n":
                i += 1
            continue

        # two-char symbol ->
        if c == "-" and peek(1) == ">":
            toks.append(Token("SYM", "->", i))
            i += 2
            continue

        # union pipe |
        if c == "|":
            toks.append(Token("SYM", "|", i))
            i += 1
            continue

        if c in "[]":
            raise SyntaxError(f"Use <...> for type parameters and arguments at {i}")

        # A dot introduces a Float only when followed by a digit.
        if c.isdigit() or (c == "." and peek(1).isdigit()):
            start = i
            if c == "0" and peek(1).isdigit():
                raise SyntaxError(f"Numeric literal has a leading zero at {start}")
            while peek().isdigit():
                i += 1

            kind = "INT"
            if peek() == ".":
                # enforce at least one digit after '.'
                if not peek(1).isdigit():
                    # e.g. "1." -> error (don't let it become INT + '.')
                    raise SyntaxError(
                        f"Float literal requires digits after '.' (use '{src[start:i]}.0') at {start}"
                    )

                i += 1  # consume '.'
                while peek().isdigit():
                    i += 1
                kind = "FLOAT"

            if peek() in ("e", "E"):
                i += 1
                if peek() in ("+", "-"):
                    i += 1
                if not peek().isdigit():
                    raise SyntaxError(f"Float exponent requires digits at {start}")
                while peek().isdigit():
                    i += 1
                kind = "FLOAT"

            if src.startswith("i64", i):
                if kind == "FLOAT":
                    raise SyntaxError(f"i64 suffix requires an integer literal at {start}")
                i += 3
                kind = "INT64"
            if peek().isalnum() or peek() in ("_", "."):
                raise SyntaxError(f"Invalid numeric literal at {start}")
            toks.append(Token(kind, src[start:i], start))
            continue

        # one-char symbols
        if c in SYMBOLS_1:
            toks.append(Token("SYM", c, i))
            i += 1
            continue

        # identifier / keyword
        if c.isalpha() or c == "_":
            start = i
            i += 1
            while peek().isalnum() or peek() in "_":
                i += 1
            text = src[start:i]
            kind = "KW" if text in KEYWORDS else "IDENT"
            toks.append(Token(kind, text, start))
            continue

        raise SyntaxError(f"Unexpected character '{c}' at {i}")

    toks.append(Token("EOF", "", n))
    return toks
