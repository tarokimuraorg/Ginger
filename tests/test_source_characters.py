import io
import unittest
from contextlib import redirect_stdout

from ginger.errors import TypecheckError
from ginger.pipeline import run
from ginger.tokenizer import tokenize


class SourceCharacterTests(unittest.TestCase):
    def test_ascii_syntax_and_unicode_comments(self):
        source = (
            "// 日本語と絵文字 🌱\r\n"
            "var\t_x2: Int = 42 // 後置コメント\n"
            "print<Int>(_x2)\v\f\n"
            "print<Float>(1.25e+1)// 🌱"
        )
        out = io.StringIO()
        with redirect_stdout(out):
            run(source)
        self.assertEqual(out.getvalue(), "42\n12.5\n")

    def test_non_ascii_syntax_is_rejected_at_its_position(self):
        for source in (
            "１", "1２", "１.0", "1.２", "1e+２", "12i64ｱ",
            "Ａbc", "xＦ", "var　x", "1＋2", "f（1)", "日本語", "🌱", "ｱ",
            "// 日本語🌱\nx\u00a0", "x\u0301",
        ):
            with self.subTest(source=source):
                start = source.rfind("\n") + 1
                pos = next(i for i in range(start, len(source)) if not source[i].isascii())
                with self.assertRaises(SyntaxError) as caught:
                    tokenize(source)
                self.assertIn(f"U+{ord(source[pos]):04X}", str(caught.exception))
                self.assertTrue(str(caught.exception).endswith(f" at {pos}"))

    def test_non_whitespace_ascii_controls(self):
        for char in ("\x00", "\x1c", "\x1d", "\x1e", "\x1f", "\x7f"):
            with self.subTest(char=char), self.assertRaises(SyntaxError):
                tokenize("x" + char + "y")

    def test_issue_65_underflow_and_non_ascii_digit(self):
        out = io.StringIO()
        with redirect_stdout(out):
            with self.assertRaisesRegex(TypecheckError, "must not round to zero"):
                run("print<Float>(1e-400)")
            with self.assertRaisesRegex(SyntaxError, "U\\+FF11"):
                run("print<Float>(１e-400)")
        self.assertEqual(out.getvalue(), "")
