import io
import unittest
from contextlib import redirect_stdout

from ginger.ast import StringLit
from ginger.parser import parse
from ginger.pipeline import run


class ParserTokenDiagnosticTests(unittest.TestCase):
    def diagnostic(self, source):
        with self.assertRaises(SyntaxError) as error:
            parse(source)
        return str(error.exception)

    def test_long_string(self):
        value = "a" * 65535
        message = self.diagnostic(f'var "{value}"')
        self.assertLessEqual(len(message), 256)
        self.assertNotIn(value, message)
        self.assertEqual(message, f"Expected IDENT but got STRING('{'a' * 80}...') at 4")

    def test_escaped_unicode_diagnostic_limit(self):
        message = self.diagnostic('var "' + '\u200d' * 1000 + '"')
        self.assertLessEqual(len(message), 256)
        self.assertEqual(message, "Expected IDENT but got STRING('" + r"\u200d" * 25 + "...') at 4")

    def test_escaped_unicode_within_scalar_limit(self):
        # LANGUAGE TAG uses a ten-character escape even though it is one scalar.
        message = self.diagnostic('var "' + '\U000e0001' * 16 + '"')
        self.assertEqual(message, "Expected IDENT but got STRING('" + r"\U000e0001" * 15 + "...') at 4")

    def test_control_characters(self):
        for escape in (r"\n", r"\t", r"\r"):
            with self.subTest(escape=escape):
                message = self.diagnostic(f'var "a{escape}b"')
                self.assertEqual(message, f"Expected IDENT but got STRING('a{escape}b') at 4")

    def test_unicode_strings(self):
        prefix = 'var x: String = "🍮"\nvar '
        for count in (1, 1000):
            with self.subTest(count=count):
                value = "こんにちは🍮" * count
                message = self.diagnostic(f'{prefix}"{value}"')
                display = value if count == 1 else value[:80] + "..."
                self.assertEqual(message, f"Expected IDENT but got STRING('{display}') at {len(prefix)}")
                self.assertLessEqual(len(message), 256)

    def test_non_string_tokens(self):
        for source, expected in (
            ("var let", "Expected IDENT but got KW('let') at 4"),
            ("var +", "Expected IDENT but got SYM('+') at 4"),
            ("var x y", "Expected SYM(':') but got IDENT('y') at 6"),
        ):
            with self.subTest(source=source):
                self.assertEqual(self.diagnostic(source), expected)

    def test_valid_strings(self):
        for value in ("Hello, Ginger!", "a" * 65535):
            with self.subTest(length=len(value)):
                source = f'var text: String = "{value}"\nprint<String>(text)'
                self.assertEqual(parse(source).items[0].expr, StringLit(value))
                with redirect_stdout(io.StringIO()) as output:
                    result = run(source)
                self.assertEqual(result.environment["text"].value, value)
                self.assertEqual(output.getvalue(), value + "\n")
