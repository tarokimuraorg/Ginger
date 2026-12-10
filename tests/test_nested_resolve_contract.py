import unittest

from ginger.errors import TypecheckError
from ginger.pipeline import compile, run

OVERFLOW = "add<Int>(9007199254740991, 1)"


class NestedResolveContractTests(unittest.TestCase):
    def program(self, handler, contract="Never"):
        return (f"sig f(Int) -> Unit {{ failure {{ {contract} }} }} "
                f"func f(n: Int) {{ resolve add<Int>(n,1) {{ IntegerOverflow {{ {handler} }} }} }} "
                "f(1) f(9007199254740991)")

    def test_nested_statements_handle_their_own_causes(self):
        handler = f"resolve {OVERFLOW} {{ IntegerOverflow {{}} }}"
        result = run(self.program(handler, "IntegerOverflow"))
        original, nested = result.failure_history
        self.assertEqual(result.unresolved_events, ())
        self.assertEqual(nested.caused_by, original.event_id)
        self.assertEqual(result.value_recoveries, ())

    def test_required_value_failure_prevents_both_resolutions(self):
        handler = f"resolve {OVERFLOW} {{ IntegerOverflow {{ let value: Int = {OVERFLOW} }} }}"
        with self.assertRaisesRegex(TypecheckError, "undeclared failures: IntegerOverflow"):
            compile(self.program(handler))
        result = run(self.program(handler, "IntegerOverflow"))
        self.assertEqual([e.caused_by for e in result.unresolved_events], [None, 1, 2])
        self.assertEqual(result.missing_value_error.cause_event_id, 3)

    def test_nested_value_recovery_records_only_value_handler(self):
        handler = f"let inner: Int = resolve {OVERFLOW} {{ IntegerOverflow {{ return n }} }}"
        result = run(self.program(handler, "IntegerOverflow"))
        original, nested = result.failure_history
        self.assertEqual(nested.caused_by, original.event_id)
        recovery, = result.value_recoveries
        self.assertEqual(recovery.failure_event_id, nested.event_id)
        self.assertFalse(result.unresolved_events)

    def test_independent_failure_and_normal_path(self):
        with self.assertRaisesRegex(TypecheckError, "undeclared failures: IntegerOverflow"):
            compile(self.program(OVERFLOW))
        result = run(self.program(OVERFLOW, "IntegerOverflow"))
        original, independent = result.failure_history
        self.assertEqual(result.unresolved_events, (independent,))
        self.assertEqual(independent.caused_by, original.event_id)
        self.assertIsNone(result.missing_value_error)

    def test_independent_failure_from_call_in_handler(self):
        prefix = f"sig side() -> Int {{ failure {{IntegerOverflow}} }} func side() {{ {OVERFLOW} return 0 }} "
        with self.assertRaisesRegex(TypecheckError, "undeclared failures: IntegerOverflow"):
            compile(prefix + self.program("let unused: Int = side()"))
        result = run(prefix + self.program("let unused: Int = side()", "IntegerOverflow"))
        original, child = result.failure_history
        self.assertEqual(result.unresolved_events, (child,))
        self.assertEqual(child.caused_by, original.event_id)

    def test_parameter_used_as_fallback_requires_successful_actual(self):
        source = ("sig f(Int) -> Int { failure {IntegerOverflow} } "
                  f"func f(n: Int) {{ return resolve {OVERFLOW} {{ IntegerOverflow {{ return n }} }} }} ")
        result = run(source + f"var x: Int = f({OVERFLOW})")
        self.assertEqual(len(result.call_frames), 1)
        self.assertEqual(result.missing_value_error.cause_event_id, 1)
        self.assertFalse(result.value_recoveries)
        recovered = run(source + "var x: Int = f(5)")
        self.assertEqual(recovered.environment["x"].value, 5)
        self.assertFalse(recovered.unresolved_events)
