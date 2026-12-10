"""Direct causes across user calls, without changing pending-event ownership."""
import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import ginger.eval as evaluator
from ginger.core.failure_spec import FailureId
from ginger.errors import TypecheckError
from ginger.runtime.context import RuntimeContext
from ginger.runtime.failures import FailureStatus, FailureContractViolation
from ginger.runtime.results import EvalResult, NoValue, Value
from test_failure_contract import checked, recorded

IDENTITY = 'sig identity(Float) -> Float {}\nfunc identity(x: Float) { return x }\n'
IGNORE = 'sig ignore(Float) -> Float { failure { Never } }\nfunc ignore(x: Float) { return 10.0 }\n'
CONTRACT = 'sigtype CheckedInt() -> Int { failure { IntegerOverflow } }\n'
BINDING = 'var t: Thunk<CheckedInt> = thunk(add<Int>(9007199254740991,1))\n'
THUNK = CONTRACT + BINDING
FAILED = 'add<Float>(toFloat(force(t)),2.0)'
DIV_FAILURES = 'DivideByZero,FloatOverflow,FloatUnderflow'


class FailedArgumentRecoveryTests(unittest.TestCase):
    def run_source(self, source):
        return recorded(checked(source)[0])

    def assert_events(self, context, resolved=(), count=1):
        self.assertEqual(context.next_event_id, count + 1)
        self.assertEqual([e.event_id for e in context.failure_history], list(range(1, count + 1)))
        self.assertEqual([e.status for e in context.failure_history], [
            FailureStatus.RESOLVED if i in resolved else FailureStatus.UNRESOLVED
            for i in range(1, count + 1)])

    def test_recover_at_force_before_passing_to_consumers(self):
        recovered = "toFloat(resolve force(t) { IntegerOverflow { return 2 } })"
        for consumer in (recovered, f"identity({recovered})", f"ignore(identity({recovered}))"):
            with self.subTest(consumer=consumer):
                env, context, _ = self.run_source(IDENTITY + IGNORE + THUNK + "var x: Float = " + consumer)
                self.assertEqual(env["x"].value, 10.0 if consumer.startswith("ignore") else 2.0)
                self.assert_events(context, (1,))
                self.assertEqual(context.get_event(1).origin, "core.int.add")
                self.assertEqual(context.get_event(1).call_id, 1)

    def test_missing_argument_cannot_create_a_parameter_or_snapshot(self):
        capture = ("sigtype Deferred() -> Float {} sig capture(Float) -> Float {} "
                   "func capture(x: Float) { let saved: Thunk<Deferred> = thunk(x) return force(saved) } ")
        copy = "sig copy(Float) -> Float {} func copy(x: Float) { var local: Float = x return local } "
        for consumer in ("identity", "ignore", "capture", "copy"):
            with self.subTest(consumer=consumer):
                result = evaluator.eval_program(checked(
                    IDENTITY + IGNORE + capture + copy + THUNK + f"var x: Float = {consumer}({FAILED})")[0])
                self.assertNotIn("x", result.environment)
                self.assertEqual(result.missing_value_error.cause_event_id, 1)
                self.assertEqual(len(result.call_frames), 1)
                self.assertEqual(len(result.unresolved_events), 1)

    def test_parameter_has_no_failure_to_handle(self):
        for prefix in ("", "let saved: Thunk<Deferred> = thunk(x) "):
            with self.subTest(prefix=prefix), self.assertRaisesRegex(TypecheckError, "target expression"):
                checked("sigtype Deferred() -> Float {} sig id(Float) -> Float {} func id(a: Float) { return a } "
                        "sig f(Float) -> Float {} func f(x: Float) { "
                        + prefix + "return resolve id(x) { DivideByZero { return 0.0 } } }")

    def test_later_argument_and_body_side_effects_skip_on_missing_value(self):
        source = ("sig mark() -> Float {} func mark() { print<Int>(2) return 3.0 } "
                  "sig first(Float,Float) -> Float {} func first(a: Float,b: Float) { print<Int>(3) return a } "
                  "print<Int>(1) var x: Float = first(div(1.0,0.0),mark())")
        stream = io.StringIO()
        with redirect_stdout(stream):
            result = evaluator.eval_program(checked(source)[0])
        self.assertEqual(stream.getvalue(), "1\n")
        self.assertEqual(result.missing_value_error.cause_event_id, 1)
        self.assertEqual(len(result.call_frames), 1)

    def test_first_missing_argument_preempts_outer_handler(self):
        for returned in ("a", "b"):
            for target in ("resolve choose(div(1.0,0.0),div(2.0,0.0)) { DivideByZero {} }",
                           "var x: Float = resolve choose(div(1.0,0.0),div(2.0,0.0)) "
                           "{ DivideByZero { return 7.0 } }"):
                with self.subTest(returned=returned, target=target):
                    result = evaluator.eval_program(checked(
                        f"sig choose(Float,Float) -> Float {{}} func choose(a: Float,b: Float) {{ return {returned} }} "
                        + target)[0])
                    self.assertEqual(len(result.unresolved_events), 1)
                    self.assertEqual(result.missing_value_error.cause_event_id, 1)
                    self.assertEqual(result.value_recoveries, ())
                    self.assertEqual(len(result.call_frames), 1)

    def test_successful_argument_pending_is_not_direct_cause(self):
        source = (f"sig pending() -> Float {{ failure {{ {DIV_FAILURES} }} }} "
                  "func pending() { div(1.0,0.0) return 1.0 } "
                  "var x: Float = resolve div(pending(),0.0) { DivideByZero { return 7.0 } }")
        env, context, _ = self.run_source(source)
        self.assertEqual(env["x"].value, 7.0)
        self.assert_events(context, (2,), 2)
        self.assertEqual([e.call_id for e in context.failure_history], [2, 1])

    def test_multilevel_identity_retains_origin_and_frame_ownership(self):
        source = (IDENTITY + "sig outer(Float) -> Float {} func outer(x: Float) { return identity(x) } "
                  + THUNK + "var x: Float = outer(toFloat(resolve force(t) { IntegerOverflow { return 2 } }))")
        env, context, _ = self.run_source(source)
        self.assertEqual(env["x"].value, 2.0)
        self.assert_events(context, (1,))
        self.assertEqual(context.get_event(1).call_id, 1)
        self.assertTrue(all(not f.pending_event_ids for f in context.call_frames.values() if f.call_id != 1))

    def test_missing_arguments_require_static_contract_even_for_ignoring_callee(self):
        source = IGNORE + CONTRACT + "sig wrapper() -> Float { failure { Never } } func wrapper() { " + BINDING
        source += "return ignore(toFloat(force(t))) } var result: Float = wrapper()"
        with self.assertRaisesRegex(TypecheckError, "func 'wrapper'.*IntegerOverflow"):
            checked(source)
        result = evaluator.eval_program(checked(source.replace("wrapper() -> Float { failure { Never }",
                                                               "wrapper() -> Float { failure { IntegerOverflow }"))[0])
        self.assertEqual(result.missing_value_error.cause_event_id, 1)
        self.assertNotIn("result", result.environment)

    def test_multiple_argument_effects_cannot_be_discharged_together(self):
        source = ("sig first(Int,Int) -> Int {} func first(a: Int,b: Int) { return a } "
                  "sig wrapper() -> Unit {} func wrapper() { resolve first(add<Int>(1,1),add<Int>(1,2)) "
                  "{ IntegerOverflow {} } }")
        with self.assertRaisesRegex(TypecheckError, "func 'wrapper'.*IntegerOverflow"):
            checked(source)

    def test_runtime_caller_contract_still_validated(self):
        source = IDENTITY + (f'sig caller() -> Float {{ failure {{ {DIV_FAILURES} }} }}\n'
            'func caller() { return identity(div(1.0,0.0)) }\nvar x: Float = caller()')
        program, _ = checked(source)
        original = evaluator.instantiated_signature_failures
        def wrong_contract(syms, name, bindings):
            return frozenset() if name == 'caller' else original(syms, name, bindings)
        context = RuntimeContext()
        with patch.object(evaluator, 'instantiated_signature_failures', side_effect=wrong_contract):
            with self.assertRaises(FailureContractViolation) as caught:
                evaluator._eval_program_with_context(program, context)
        self.assertEqual(caught.exception.violating_function_or_builtin, 'caller')
        self.assertEqual(caught.exception.event_id, 1)
        self.assert_events(context)

    def test_handler_without_return_is_rejected_before_recovery(self):
        source = ('var x: Float = resolve div(1.0,0.0) { DivideByZero {\n'
                  'print<Float>(div(2.0,0.0)) } }')
        with self.assertRaisesRegex(TypecheckError, "requires return"):
            checked(source)

    def test_failed_handler_return_uses_its_direct_cause(self):
        source = ('sig first(Float,Float) -> Float {}\nfunc first(a: Float,b: Float) { return a }\n'
            'var x: Float = resolve div(1.0,0.0) { DivideByZero {\n'
            'return first(div(2.0,0.0),div(3.0,0.0)) } }')
        result = evaluator.eval_program(checked(source)[0])
        self.assertEqual(result.missing_value_error.cause_event_id, 2)
        self.assertEqual([event.caused_by for event in result.unresolved_events], [None, 1])
        self.assertFalse(result.value_recoveries)

    def test_result_cause_is_explicit_and_validated(self):
        result = EvalResult(NoValue(), (1, 2), 1)
        self.assertEqual(result.cause_event_id, 1)
        self.assertEqual(EvalResult(Value(3), (1, 2)).cause_event_id, None)
        for value, ids, cause in [(Value(3), (1,), 1), (NoValue(), (2,), 1)]:
            with self.assertRaises(ValueError):
                EvalResult(value, ids, cause)
