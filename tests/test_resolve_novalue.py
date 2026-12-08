import unittest

from ginger.errors import TypecheckError
from ginger.pipeline import compile, run
from ginger.runtime.failures import FailureStatus


class ResolveNoValueTests(unittest.TestCase):
    overflow = "add<Int>(9007199254740991, 1)"

    def program(self, handler="x = p", *, declared="", locals="", argument=None):
        return f"""
            sig f(Int) -> Int {{ {declared} }}
            func f(p: Int) {{
                {locals}
                var x: Int = {self.overflow}
                resolve x {{ IntegerOverflow {{ {handler} }} }}
                return 0
            }}
            var y: Int = f({argument or self.overflow})
        """

    def test_unproven_replacement(self):
        for handler, locals in (
            ("x = p", ""),
            ("x = replacement", "var replacement: Int = p"),
            ("x = replacement", "var replacement: Int = 0 replacement = p"),
            ("resolve x { IntegerOverflow { x = replacement } }", "var replacement: Int = p"),
            ("x = identity(p)", ""),
        ):
            source = "sig identity(Int) -> Int {} func identity(i: Int) { return i } " + self.program(
                handler, locals=locals)
            with self.subTest(handler=handler, locals=locals), self.assertRaisesRegex(
                    TypecheckError, "undeclared failures: IntegerOverflow"):
                compile(source)

    def test_parameter_write_depends_on_actual_value(self):
        for arg, statuses in (
            ("1", [FailureStatus.RESOLVED]),
            (self.overflow, [FailureStatus.UNRESOLVED, FailureStatus.UNRESOLVED]),
        ):
            with self.subTest(arg=arg):
                result = run(self.program(declared="failure { IntegerOverflow }", argument=arg))
                self.assertIsNone(result.contract_violation)
                self.assertEqual([e.status for e in result.failure_history], statuses)
                self.assertEqual(len({e.event_id for e in result.failure_history}), len(statuses))

    def test_snapshot_of_known_value(self):
        for rhs in ("0", "copy"):
            result = run(self.program("x = " + rhs, argument="1",
                locals="var a: Int = 0 let copy: Int = a a = p"))
            self.assertIsNone(result.contract_violation)
            self.assertFalse(result.unresolved_events)
            event, = result.failure_history
            self.assertEqual(event.status, FailureStatus.RESOLVED)

    def test_independent_handlers(self):
        source = """
            sig f(Float) -> Float { failure { FloatUnderflow } }
            func f(p: Float) {
                var x: Float = div(1.0, 0.0)
                resolve x { DivideByZero { x = 0.0 } FloatOverflow { x = p } }
                return 0.0
            }
        """
        with self.assertRaisesRegex(TypecheckError, "undeclared failures: FloatOverflow;"):
            compile(source)

    def test_force_with_latent_failure(self):
        source = "sigtype Deferred() -> Int { failure {IntegerOverflow} } " + self.program(
            "x = force(t)", locals=f"let t: Thunk<Deferred> = thunk({self.overflow})",
            declared="failure {IntegerOverflow}", argument="1")
        result = run(source)
        self.assertIsNone(result.contract_violation)
        original, forced = result.unresolved_events
        self.assertEqual(forced.caused_by, original.event_id)

    def test_force_keeps_original_failure_in_contract(self):
        source = """
            sigtype Deferred() -> Float { failure {FloatOverflow, FloatUnderflow} }
            sig f(Thunk<Deferred>) -> Float { failure {FloatOverflow, FloatUnderflow} }
            func f(t: Thunk<Deferred>) {
                var x: Float = div(1.0, 0.0)
                resolve x { DivideByZero { x = force(t) } }
                return 0.0
            }
        """
        with self.assertRaisesRegex(TypecheckError, "undeclared failures: DivideByZero;"):
            compile(source)
