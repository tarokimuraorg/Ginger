import io
import unittest
from contextlib import redirect_stderr, redirect_stdout

from ginger.ast import TypeRef
from ginger.errors import TypecheckError
from ginger.pipeline import run


class StringPrintTests(unittest.TestCase):
    def test_literal_stdout(self):
        for spelling, expected in [
            ("Hello", "Hello\n"), ("こんにちは", "こんにちは\n"), ("🍮", "🍮\n"),
            ("👩‍💻", "👩‍💻\n"), ("", "\n"), (" 　", " 　\n"),
            (r"A\nB", "A\nB\n"), (r"A\tB", "A\tB\n"),
            (r"\\", "\\\n"), (r'\"', '"\n'),
            ("が", "\u304c\n"), ("が", "\u304b\u3099\n"),
        ]:
            with self.subTest(spelling=spelling), redirect_stdout(io.StringIO()) as out:
                run(f'print<String>("{spelling}")')
                self.assertEqual(out.getvalue(), expected)

    def test_variable_unit_and_failure_contract(self):
        source = 'var message: String = "Hello, Ginger!"\nlet result: Unit = print<String>(message)'
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            result = run(source)
        self.assertEqual(out.getvalue(), "Hello, Ginger!\n")
        self.assertEqual(err.getvalue(), "")
        self.assertEqual(result.environment["message"].value, "Hello, Ginger!")
        cell = result.environment["result"]
        self.assertEqual((cell.typ, cell.value), (TypeRef("Unit"), None))
        self.assertEqual(result.failure_history, ())
        frames = [f for f in result.call_frames.values() if f.function_name == "print"]
        self.assertEqual([f.declared_failure_contract for f in frames], [frozenset()])

    def test_type_mismatch(self):
        for source in ['print<String>(123)', 'print<Int>("123")']:
            with self.subTest(source=source), self.assertRaises(TypecheckError):
                run(source)

    def test_numeric_print(self):
        with redirect_stdout(io.StringIO()) as out:
            run("print<Int>(123)\nprint<Float>(1.5)")
        self.assertEqual(out.getvalue(), "123\n1.5\n")
