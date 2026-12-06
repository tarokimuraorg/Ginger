import io
import unittest
from contextlib import redirect_stdout

from ginger.core.failure_spec import FailureId
from ginger.errors import TypecheckError
from ginger.pipeline import compile, run
from ginger.runtime.failures import FailureStatus


class NestedResolveContractTests(unittest.TestCase):
    def program(self, handler, *, contract="Never", returned="x", common=""):
        return f"""
            sig f(Int) -> Int {{ failure {{ {contract} }} }}
            func f(n: Int) {{
                var x: Int = add<Int>(n, 1)
                resolve x {{ {common} IntegerOverflow {{ {handler} }} }}
                return {returned}
            }}
            print<Int>(f(9007199254740991))
            print<Int>(f(1))
        """

    def execute(self, source):
        out = io.StringIO()
        with redirect_stdout(out):
            result = run(source)
        self.assertIsNone(result.contract_violation)
        return result, out.getvalue()

    def nested(self, body):
        return "resolve x { IntegerOverflow { " + body + " } }"

    def test_direct_and_nested_recovery(self):
        for handler in ("x = 1", self.nested("x = 1")):
            with self.subTest(handler=handler):
                result, stdout = self.execute(self.program(handler))
                self.assertEqual(stdout, "1\n2\n")
                self.assertEqual(result.unresolved_events, ())
                event, = result.failure_history
                self.assertEqual((event.failure_id, event.status, event.caused_by),
                                 (FailureId.IntegerOverflow, FailureStatus.RESOLVED, None))

    def test_unrecovered_or_failed_replacement(self):
        for replacement, causes in (("print<Int>(1)", [None]), ("x = add<Int>(n,1)", [None, 1])):
            handler = self.nested(replacement)
            with self.subTest(handler=handler):
                with self.assertRaisesRegex(TypecheckError, "undeclared failures: IntegerOverflow"):
                    compile(self.program(handler, returned="0"))
                result, _ = self.execute(self.program(handler, contract="IntegerOverflow", returned="0"))
                self.assertEqual(result.failure_history, result.unresolved_events)
                self.assertEqual([e.caused_by for e in result.failure_history], causes)

    def test_new_latest_write_is_a_different_cause(self):
        handler = "x = add<Int>(n,1) " + self.nested("x = 1")
        with self.assertRaisesRegex(TypecheckError, "undeclared failures: IntegerOverflow"):
            compile(self.program(handler))
        result, stdout = self.execute(self.program(handler, contract="IntegerOverflow"))
        self.assertEqual(stdout, "1\n2\n")
        first, second = result.failure_history
        self.assertEqual(second.caused_by, first.event_id)
        # Both handler activations see a successful write at runtime. Static
        # analysis does not assume a transfer of proof between distinct writes.
        self.assertEqual([first.status, second.status], [FailureStatus.RESOLVED] * 2)

    def test_independent_common_failure_and_normal_path(self):
        handler = self.nested("x = 1")
        common = "let a: Int = add<Int>(9007199254740991,1)"
        with self.assertRaisesRegex(TypecheckError, "undeclared failures: IntegerOverflow"):
            compile(self.program(handler, common=common))
        result, stdout = self.execute(self.program(handler, common=common, contract="IntegerOverflow"))
        self.assertEqual(stdout, "1\n2\n")
        original, independent = result.failure_history
        self.assertEqual(original.status, FailureStatus.RESOLVED)
        self.assertEqual(independent.caused_by, original.event_id)
        self.assertEqual(result.unresolved_events, (independent,))

    def test_independent_failure_from_call_in_handler(self):
        prefix = ("sig side() -> Int {failure {IntegerOverflow}} "
                  "func side() {let ignored: Int = add<Int>(9007199254740991,1) return 0} ")
        handler = "let unused: Int = side() " + self.nested("x = 1")
        with self.assertRaisesRegex(TypecheckError, "undeclared failures: IntegerOverflow"):
            compile(prefix + self.program(handler))

    def test_possible_no_value_parameter_is_not_a_guaranteed_write(self):
        handler = self.nested("x = fallback")
        source = self.program(handler).replace("sig f(Int)", "sig f(Int, Int)").replace(
            "func f(n: Int)", "func f(n: Int, fallback: Int)")
        source = source.split("print<Int>(f(")[0] + "print<Int>(f(9007199254740991,add<Int>(9007199254740991,1)))"
        with self.assertRaisesRegex(TypecheckError, "undeclared failures: IntegerOverflow"):
            compile(source)
