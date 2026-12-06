import unittest

from ginger.errors import TypecheckError
from ginger.pipeline import run
from ginger.tokenizer import tokenize


class NumericLiteralSpellingTests(unittest.TestCase):
    def test_integer_spellings_and_qualified_name(self):
        for typ, suffix, kind in (("Int", "", "INT"), ("Int64", "i64", "INT64")):
            for value in (0, 1, 123):
                text = str(value) + suffix
                with self.subTest(text=text):
                    self.assertEqual(tokenize(text)[0].kind, kind)
                    cell = run(f"var x: {typ} = {text} // 数値").environment["x"]
                    self.assertEqual((cell.typ.name, cell.value), (typ, value))
        self.assertEqual([t.kind for t in tokenize("core.int.add")[:-1]],
                         ["IDENT", "SYM", "IDENT", "SYM", "IDENT"])

    def test_leading_dot_and_exponent(self):
        for text in (".5", ".001", ".0", ".5e2", ".5E-02", "1e03"):
            with self.subTest(text=text):
                token, eof = tokenize(text)
                self.assertEqual((token.kind, token.text, eof.kind), ("FLOAT", text, "EOF"))
                self.assertEqual(run("var x: Float = " + text).environment["x"].value, float(text))
        self.assertEqual(run("var x: Float = -.5").environment["x"].value, -0.5)
        with self.assertRaisesRegex(TypecheckError, "must not round to zero"):
            run("var x: Float = .1e-5000")

    def test_invalid_spelling(self):
        for text in ("01", "000", "01i64", "01.0", "00.5", "000.0", "001.25",
                     "01e3", "001.5e2", "-01", "-00.5"):
            with self.subTest(text=text), self.assertRaisesRegex(SyntaxError, "leading zero"):
                tokenize(text)
        for text in ("1.5.2", ".5.0", "1i64.5", "123abc"):
            with self.subTest(text=text), self.assertRaises(SyntaxError):
                tokenize(text)
        for text in ("1.", "0.", ".", ".e3", "1.e2", ".5e+", ".5i64"):
            with self.subTest(text=text), self.assertRaises(SyntaxError):
                run("var x: Float = " + text)

    def test_huge_integer_diagnostics(self):
        for typ, suffix in (("Int", ""), ("Int64", "i64")):
            prefix = f"var x: {typ} = "
            with self.subTest(typ=typ):
                with self.assertRaisesRegex(SyntaxError, "leading zero"):
                    run(prefix + "0" * 4300 + "1" + suffix)
                with self.assertRaisesRegex(TypecheckError, typ + " literal out of range"):
                    run(prefix + "9" * 5000 + suffix)
