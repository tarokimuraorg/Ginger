import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

import ginger.eval as evaluator
from ginger.builtin import BUILTINS
from ginger.runtime.failures import FailureStatus
from test_failure_contract import checked


MARK = 'sig mark(Int) -> Float {}\nfunc mark(x: Int) { print<Int>(x) return toFloat(x) }\n'
COMBINE = ('sig combine(Float,Float,Float) -> Float {}\n'
           'func combine(a: Float,b: Float,c: Float) { print<Int>(99) return %s }\n')


class FailedArgumentTests(unittest.TestCase):
    def execute(self, source):
        stream = io.StringIO()
        with redirect_stdout(stream):
            result = evaluator.eval_program(checked(source)[0])
        return result, stream.getvalue()

    def assert_stops(self, source, expected_output):
        result, out = self.execute(source)
        self.assertEqual(out, expected_output)
        event, = result.failure_history
        self.assertEqual(result.incomplete_statements[-1].cause_event_id, event.event_id)
        self.assertEqual(result.terminal_failure_event_id, event.event_id)
        self.assertEqual(event.status, FailureStatus.UNRESOLVED)
        return result

    def test_order_body_and_unresolved_events(self):
        prefix = MARK + COMBINE % 'a'
        result, out = self.execute(prefix + 'print<Float>(combine(mark(1),mark(2),mark(3))) print<Int>(4)')
        self.assertEqual(out, '1\n2\n3\n99\n1.0\n4\n')
        self.assertFalse(result.failure_history)
        self.assert_stops(prefix + 'print<Float>(combine(mark(1),div(1.0,0.0),mark(3))) print<Int>(4)', '1\n')

    def test_multiple_fallible_arguments_stop_before_generic_call(self):
        source = ('sig first<T>(T,T,T) -> T {} func first(a: T,b: T,c: T) { return a } '
                  'var result: Float = first<Float>(1,div(1.0,0.0),div(2.0,0.0))')
        result = self.assert_stops(source, '')
        self.assertNotIn('result', result.environment)
        self.assertEqual(len(result.call_frames), 1)

    def test_parameter_consumer_is_skipped(self):
        for body in ['b', 'neg<Float>(b)']:
            with self.subTest(body=body), patch.dict(BUILTINS, {'core.float.neg': Mock()}):
                self.assert_stops(COMBINE % body + 'print<Float>(combine(1.0,div(1.0,0.0),3.0))', '')
                BUILTINS['core.float.neg'].assert_not_called()

    def test_failed_initializer_prevents_later_arguments(self):
        self.assert_stops(MARK + COMBINE % 'a' +
            'var x: Float = div(1.0,0.0) print<Float>(combine(mark(1),x,mark(3)))', '')

    def test_failed_argument_keeps_earlier_side_effects(self):
        prefix = ('sig fail() -> Float { failure { DivideByZero, FloatOverflow, FloatUnderflow } } '
                  'func fail() { print<Int>(2) return div(1.0,0.0) } ')
        self.assert_stops(prefix + MARK + COMBINE % 'a' +
            'print<Float>(combine(mark(1),fail(),mark(3)))', '1\n2\n')

    def test_successful_arguments_still_checked_at_call_boundary(self):
        from ginger.runtime.results import EvalResult, Value
        original = evaluator.eval_expr
        def corrupt(expr, *args, **kwargs):
            if getattr(expr, 'value', None) == 42.0:
                return EvalResult(Value(float('nan')))
            return original(expr, *args, **kwargs)
        with patch('ginger.eval.eval_expr', side_effect=corrupt):
            result, out = self.execute(COMBINE % 'a' + 'print<Float>(combine(42.0,2.0,3.0))')
        self.assertEqual(out, '')
        self.assertEqual(result.value_contract_violation.reason, 'non_finite')

    def test_generic_call_requires_even_ignored_argument(self):
        result = self.assert_stops('sig ignore<T>(T) -> Int {} func ignore(x: T) { return 7 } '
                                   'print<Int>(ignore<Float>(div(1.0,0.0)))', '')
        self.assertEqual(len(result.call_frames), 1)

    def test_failed_parameter_cannot_be_captured(self):
        source = ('sigtype DeferredFloat() -> Float { failure { Never } } '
                  'sig capture(Float) -> Thunk<DeferredFloat> {} func capture(x: Float) { return thunk(x) } '
                  'var t: Thunk<DeferredFloat> = capture(div(1.0,0.0)) print<Float>(force(t))')
        result = self.assert_stops(source, '')
        self.assertNotIn('t', result.environment)

    def test_return_operand_does_not_select_failed_argument(self):
        for name in ('b', 'c'):
            with self.subTest(name=name):
                result = self.assert_stops(COMBINE % name +
                    'var result: Float = combine(1.0,div(1.0,0.0),div(2.0,0.0))', '')
                self.assertNotIn('result', result.environment)
