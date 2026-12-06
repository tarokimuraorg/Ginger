from dataclasses import dataclass
from typing import List

@dataclass(frozen=True)
class Token:
    kind: str   # KW, IDENT, SYM, INT, INT64, FLOAT, EOF, NEWLINE
    text: str
    pos: int

KEYWORDS = {
    "guarantee", "type", "typegroup", "register", "impl",
    "failureset", "func", "sig", "require","failure", "return",
    "guarantees", "in", "when",
    "builtin",
    "resolve",
    "try", "catch",  # Reserved so removed syntax cannot become identifiers.
    "let","var",
}

SYMBOLS_1 = set("{}():,=.+-*/<>")  # one-char
# special: "->" and "|"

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

        # one-char symbols
        if c in SYMBOLS_1:
            toks.append(Token("SYM", c, i))
            i += 1
            continue

        # number: Int, Int64, or Float
        # rule:
        #   - default Int; integer suffix 'i64' selects Int64
        #   - digits exponent or digits '.' digits exponent? => Float
        #   - exponent: ('e' | 'E') ('+' | '-')? digits
        #   - disallow "1." (enforce "1.0" style)
        if c.isdigit():
            start = i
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

            if kind == "FLOAT":
                if src.startswith("i64", i):
                    raise SyntaxError(f"i64 suffix requires an integer literal at {start}")
                toks.append(Token("FLOAT", src[start:i], start))
                continue

            if src.startswith("i64", i):
                i += 3
                kind = "INT64"
                if peek().isalnum() or peek() == "_":
                    raise SyntaxError(f"invalid i64 literal suffix at {start}")
            toks.append(Token(kind, src[start:i], start))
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
