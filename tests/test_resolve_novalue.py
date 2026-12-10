import unittest

from ginger.errors import TypecheckError
from ginger.pipeline import compile, run
from ginger.runtime.failures import FailureStatus


class ResolveNoValueTests(unittest.TestCase):
    overflow = "add<Int>(9007199254740991, 1)"

    def function(self, handler, *, contract="IntegerOverflow", prefix=""):
        return ("sigtype D() -> Int {} sig identity(Int) -> Int {} func identity(i: Int) { return i } "
                f"sig f(Int) -> Int {{ failure {{ {contract} }} }} func f(p: Int) {{ {prefix} "
                f"return resolve add<Int>(p,1) {{ IntegerOverflow {{ {handler} }} }} }} ")

    def test_replacement_values_from_parameters_copies_and_captured_snapshots(self):
        for handler in ("return p", "let copy: Int = p return copy", "return identity(p)",
                        "var a: Int = p let saved: Thunk<D> = thunk(a) a = 0 return force(saved)"):
            with self.subTest(handler=handler):
                source = self.function(handler)
                recovered = run(source + "var y: Int = f(9007199254740991)")
                self.assertEqual(recovered.environment["y"].value, 9007199254740991)
                self.assertEqual(len(recovered.value_recoveries), 1)
                stopped = run(source + f"var y: Int = f({self.overflow})")
                self.assertEqual(len(stopped.call_frames), 1)
                self.assertEqual(stopped.missing_value_error.cause_event_id, 1)
                self.assertFalse(stopped.value_recoveries)
                self.assertNotIn("y", stopped.environment)

    def test_even_normal_replacement_does_not_erase_static_expression_contract(self):
        for handler in ("return 0", "return p", "return identity(p)"):
            with self.subTest(handler=handler), self.assertRaisesRegex(TypecheckError, "IntegerOverflow"):
                compile(self.function(handler, contract="Never"))

    def test_forcing_failed_replacement_retains_direct_cause(self):
        source = ("sigtype Deferred() -> Int { failure {IntegerOverflow} } "
                  + self.function("return force(t)", prefix=f"let t: Thunk<Deferred> = thunk({self.overflow})")
                  + "var y: Int = f(9007199254740991)")
        result = run(source)
        original, forced = result.unresolved_events
        self.assertEqual(forced.caused_by, original.event_id)
        self.assertEqual(result.missing_value_error.cause_event_id, forced.event_id)
        self.assertFalse(result.value_recoveries)

    def test_independent_handler_failures_survive_successful_replacement(self):
        source = self.function(f"{self.overflow} {self.overflow} return 0")
        result = run(source + "var y: Int = f(9007199254740991)")
        self.assertEqual(result.environment["y"].value, 0)
        original, first, second = result.failure_history
        self.assertEqual(original.status, FailureStatus.RESOLVED)
        self.assertEqual(result.unresolved_events, (first, second))
        self.assertEqual([first.caused_by, second.caused_by], [original.event_id] * 2)

    def test_undefined_replacement_checked_even_when_target_succeeds(self):
        with self.assertRaisesRegex(TypecheckError, "unknown identifier 'missing'"):
            compile(self.function("return missing") + "f(1)")

    def test_alternative_handlers_generate_their_own_values(self):
        source = ("sig f(Float,Float) -> Float {failure {DivideByZero,FloatOverflow,FloatUnderflow}} "
                  "func f(d: Float, p: Float) { return resolve div(1e308,d) { "
                  "DivideByZero { return 1.0 } FloatOverflow { return p } } }")
        for divisor, expected in (("0.0", 1.0), ("1e-308", 7.0)):
            with self.subTest(divisor=divisor):
                result = run(source + f" var y: Float = f({divisor},7.0)")
                self.assertEqual(result.environment["y"].value, expected)
                self.assertEqual(result.failure_history[0].status, FailureStatus.RESOLVED)
                self.assertEqual(len(result.value_recoveries), 1)

    def test_failing_nested_write_never_completes_outer_handler(self):
        result = run(self.function(f"let other: Int = {self.overflow} return p")
                     + "var y: Int = f(9007199254740991)")
        self.assertEqual([e.caused_by for e in result.unresolved_events], [None, 1])
        self.assertEqual(result.missing_value_error.cause_event_id, 2)
        self.assertFalse(result.value_recoveries)
