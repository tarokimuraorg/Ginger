import unittest

from ginger.ast import StringLit, TypeRef
from ginger.errors import TypecheckError
from ginger.parser import parse
from ginger.pipeline import run
from ginger.runtime.value_contract import ValueContractViolation, validate_runtime_value
from ginger.tokenizer import tokenize


class StringTests(unittest.TestCase):
    def test_literals(self):
        for spelling, value in [
            ("Hello", "Hello"), ("こんにちは", "こんにちは"), ("🍮", "🍮"),
            ("👩‍💻", "👩‍💻"), ("", ""), (" 　", " 　"),
            ("https://example.com", "https://example.com"),
            (r'\"\\\n\t\r', '"\\\n\t\r'),
        ]:
            with self.subTest(spelling=spelling):
                source = 'var x: String = "' + spelling + '" // コメント\n'
                token, newline, eof = tokenize(source)[-3:]
                self.assertEqual((token.kind, token.text, token.pos), ("STRING", value, 16))
                self.assertEqual((newline.pos, eof.pos), (len(source) - 1, len(source)))
                self.assertEqual(parse(source).items[0].expr, StringLit(value))
                cell = run(source).environment["x"]
                self.assertEqual((cell.typ, cell.value), (TypeRef("String"), value))

    def test_invalid_syntax(self):
        for literal in ['"open', '"end\\', "'a'", r'"\q"', r'"\u3042"', r'"\U00003042"',
                        r'"\x41"', *('"' + c + '"' for c in
                        '\n\t\r\0\x7f\x85\xa0\u2003\u2028\ud800\udfff')]:
            with self.subTest(literal=literal), self.assertRaises(SyntaxError):
                tokenize(literal)

    def test_decoded_length(self):
        for spelling, value in [("あ", "あ"), (r"\n", "\n")]:
            for length in (65534, 65535, 65536):
                source = 'var x: String = "' + spelling * length + '"'
                with self.subTest(spelling=spelling, length=length):
                    if length <= 65535:
                        self.assertEqual(run(source).environment["x"].value, value * length)
                    else:
                        with self.assertRaisesRegex(TypecheckError, "65535"):
                            run(source)

    def test_bindings_and_normalization(self):
        env = run('var a: String = "Hello"\na = "が"\nlet b: String = "が"').environment
        self.assertEqual(tuple(map(ord, env["a"].value)), (0x304C,))
        self.assertEqual(tuple(map(ord, env["b"].value)), (0x304B, 0x3099))
        for source in ['let a: String = "a"\na = "b"', 'var a: Int = "123"',
                       'var a: Float = "1.5"', 'var a: String = 123',
                       'var a: String = "a"\na = .5']:
            with self.subTest(source=source), self.assertRaises(TypecheckError):
                run(source)

    def test_runtime_contract(self):
        def validate(value):
            validate_runtime_value(value, TypeRef("String"), implementation="test", call_id=1)

        validate("\0\n\t\r\xa0" + "🍮" * 65530)
        for value in (None, b"text", type("Derived", (str,), {})("x"), "\ud800", "a" * 65536):
            with self.assertRaises(ValueContractViolation):
                validate(value)
