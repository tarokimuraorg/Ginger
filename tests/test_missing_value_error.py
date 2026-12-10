import contextlib
import io
import unittest

from ginger.errors import MissingValueError, TypecheckError
from ginger.pipeline import run

OVERFLOW = "add<Int>(9007199254740991, 1)"
DIV = "div(1.0, 0.0)"


class MissingValueTests(unittest.TestCase):
    def execute(self, source):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
            result = run(source)
        return result, output.getvalue()

    def test_expression_recovery(self):
        result, _ = self.execute(f"var x: Float = resolve {DIV} {{ DivideByZero {{ return 1.0 }} }}")
        self.assertEqual(result.environment["x"].value, 1.0)
        self.assertEqual(result.failure_history[0].status.value, "resolved")
        self.assertEqual(len(result.value_recoveries), 1)

    def test_statement_handles_one_direct_event(self):
        result, out = self.execute(f"{OVERFLOW}\nresolve {OVERFLOW} {{ IntegerOverflow {{ print<Int>(1) }} }}")
        self.assertEqual(out, "1\n")
        self.assertEqual([e.status.value for e in result.failure_history], ["unresolved", "resolved"])
        self.assertFalse(result.value_recoveries)

    def test_success_skips_handler(self):
        result, out = self.execute("resolve add<Int>(1, 2) { IntegerOverflow { print<Int>(0) } }")
        self.assertEqual(out, "")
        self.assertFalse(result.failure_history)

    def test_unmatched_continues(self):
        result, out = self.execute(f"resolve {OVERFLOW} {{ }}\nprint<Int>(2)")
        self.assertEqual(out, "2\n")
        self.assertEqual(len(result.unresolved_events), 1)

    def test_handler_failure_is_independent(self):
        result, _ = self.execute(f"resolve {OVERFLOW} {{ IntegerOverflow {{ {OVERFLOW} }} }}")
        original, new = result.failure_history
        self.assertEqual(original.status.value, "resolved")
        self.assertEqual(result.unresolved_events, (new,))
        self.assertEqual(new.caused_by, original.event_id)

    def test_fatal_handler_preserves_original(self):
        result, _ = self.execute(f"resolve {OVERFLOW} {{ IntegerOverflow {{ var x: Int = {OVERFLOW} }} }}")
        self.assertEqual(len(result.unresolved_events), 2)
        self.assertEqual(result.missing_value_error.cause_event_id, result.failure_history[1].event_id)

    def test_failed_initialization_prevents_copy(self):
        result, _ = self.execute(f"var x: Float = {DIV}\nvar y: Float = x")
        self.assertFalse(result.environment)
        self.assertIsInstance(result.missing_value_error, MissingValueError)
        self.assertEqual(len(result.failure_history), 1)

    def test_failed_assignment_keeps_value(self):
        result, _ = self.execute(f"var x: Float = 4.0\nx = {DIV}")
        self.assertEqual(result.environment["x"].value, 4.0)
        self.assertIsInstance(result.missing_value_error, MissingValueError)

    def test_arguments_stop_at_first_failure(self):
        result, _ = self.execute(f"add<Float>({DIV}, {DIV})")
        self.assertEqual(len(result.failure_history), 1)
        self.assertEqual(result.failure_history[0].source_pos, len("add<Float>("))
        self.assertIsInstance(result.missing_value_error, MissingValueError)

    def test_old_statement_is_rejected(self):
        with self.assertRaisesRegex(SyntaxError, "binding resolve"):
            self.execute("var x: Int = 1\nresolve x { }")

    def test_bare_binding_in_expression_resolve_is_rejected(self):
        with self.assertRaisesRegex(SyntaxError, "binding resolve"):
            self.execute("var x: Int = 1\nvar y: Int = resolve x {}")

    def test_public_missing_value_diagnostic_releases_evaluator_frames(self):
        result, _ = self.execute(f"sig f() -> Int {{ failure {{ IntegerOverflow }} }} "
                                 f"func f() {{ return {OVERFLOW} }} f()")
        error = result.missing_value_error
        self.assertEqual(error.cause_event_id, result.failure_history[0].event_id)
        self.assertIsNone(error.__traceback__)
        self.assertIsNone(error.__context__)

    def test_never_contract_rejects_discarded_overflow(self):
        with self.assertRaises(TypecheckError):
            self.execute(f"sig f() -> Unit {{ failure {{ Never }} }} func f() {{ {OVERFLOW} }}")

    def test_force_uses_captured_value_and_current_event(self):
        result, out = self.execute("""
            sigtype Later() -> Int { failure { IntegerOverflow } }
            var n: Int = 9007199254740991
            var t: Thunk<Later> = thunk(add<Int>(n, 1))
            n = 0
            force(t)
            resolve force(t) { IntegerOverflow { print<Int>(3) } }
        """)
        self.assertEqual(out, "3\n")
        self.assertEqual([e.status.value for e in result.failure_history], ["unresolved", "resolved"])

    def test_return_requires_value(self):
        result, out = self.execute(f"sig f() -> Int {{ failure {{ IntegerOverflow }} }} "
                                   f"func f() {{ return {OVERFLOW} }} f() print<Int>(2)")
        self.assertEqual(out, "")
        self.assertEqual(result.missing_value_error.cause_event_id, 1)

    def test_value_with_independent_failure_skips_handler(self):
        result, out = self.execute(f"sig f() -> Int {{ failure {{ IntegerOverflow }} }} "
                                   f"func f() {{ {OVERFLOW} return 1 }} "
                                   "resolve f() { IntegerOverflow { print<Int>(0) } }")
        self.assertEqual(out, "")
        self.assertEqual(len(result.unresolved_events), 1)

    def test_nested_statement_handlers_complete_under_never_contract(self):
        nested = f"resolve {OVERFLOW} {{ IntegerOverflow {{ print<Int>(42) }} }}"
        result, out = self.execute("sig f() -> Unit { failure { Never } } "
                                   f"func f() {{ resolve {OVERFLOW} {{ IntegerOverflow {{ {nested} }} }} }} f()")
        self.assertEqual(out, "42\n")
        self.assertEqual([e.status.value for e in result.failure_history], ["resolved", "resolved"])
        self.assertFalse(result.value_recoveries)

    def test_handler_required_value_retains_original_contract(self):
        handler = "IntegerOverflow { let value: Float = div(1.0,0.0) }"
        sig = "sig f() -> Unit { failure { DivideByZero, FloatOverflow, FloatUnderflow } }"
        with self.assertRaisesRegex(TypecheckError, "undeclared failures: IntegerOverflow"):
            self.execute(f"{sig} func f() {{ resolve {OVERFLOW} {{ {handler} }} }}")
