import unittest
import io
from contextlib import redirect_stdout
from ginger.runtime.context import RuntimeContext
from unittest.mock import Mock, patch

import ginger.eval as evaluator
from ginger.builtin import BUILTINS
from ginger.core.failure_spec import FailureId
from ginger.errors import EvalError
from ginger.runtime.failures import FailureContractViolation, FailureStatus, RaisedFailure
from test_failure_contract import checked, recorded


class StatementContinuationTests(unittest.TestCase):
    def run_source(self, source):
        return recorded(checked(source)[0])

    def stopped(self, source):
        env, context, stream = {}, RuntimeContext(), io.StringIO()
        with redirect_stdout(stream), self.assertRaises(evaluator.MissingValueError) as raised:
            evaluator._eval_program_with_context(checked(source)[0], context, env)
        self.assertEqual(raised.exception.cause_event_id, context.failure_history[-1].event_id)
        return env, context, stream.getvalue()

    def test_basic_continuation_and_incomplete_cause(self):
        _, context, stdout = self.run_source('div(1.0,0.0)\nprint<Int>(3)')
        self.assertEqual(stdout, '3\n')
        self.assertEqual(len(context.failure_history), 1)
        event = context.failure_history[0]
        self.assertEqual(event.status, FailureStatus.UNRESOLVED)
        record, = context.incomplete_statements
        self.assertEqual((record.scope, record.statement_index, record.statement_kind),
                         ('<program>', 0, 'ExprStmt'))
        self.assertEqual(record.related_event_ids, (event.event_id,))

    def test_nested_builtin_not_called(self):
        outer = Mock(return_value=42.0)
        with patch.dict(BUILTINS, {'core.float.neg': outer}):
            _, context, stdout = self.stopped('print<Float>(neg<Float>(div(1.0,0.0)))\nprint<Int>(3)')
        outer.assert_not_called()
        self.assertEqual(stdout, '')
        self.assertEqual([e.origin for e in context.failure_history], ['core.float.div'])

    def test_arguments_left_to_right_stop_before_third_and_callee(self):
        calls = []
        def mark(value):
            calls.append(value)
            return float(value)
        callee = Mock(return_value=0.0)
        prefix = ('sig mark(Int) -> Float { builtin core.int.toFloat }\n'
                  'sig combine(Float,Float,Float) -> Float { builtin core.float.add }\n')
        with patch.dict(BUILTINS, {'core.int.toFloat': mark, 'core.float.add': callee}):
            _, context, stdout = self.stopped(prefix +
                'print<Float>(combine(mark(1),div(1.0,0.0),mark(3)))\nprint<Int>(4)')
        self.assertEqual(calls, [1])
        callee.assert_not_called()
        self.assertEqual(stdout, '')
        self.assertEqual(len(context.failure_history), 1)

    def test_thunk_capture_of_uninitialized_binding_does_not_read_value(self):
        env, context, stdout = self.stopped(
            'sigtype DeferredFloat() -> Float { failure { Never } }\nvar x: Float = div(1.0,0.0)\nvar t: Thunk<DeferredFloat> = thunk(x)\n'
            'x = 4.0\nprint<Float>(x)')
        self.assertEqual(stdout, '')
        self.assertEqual(env, {})
        self.assertEqual(len(context.failure_history), 1)
        self.assertEqual([r.related_event_ids for r in context.incomplete_statements], [(1,)])

    def test_uninitialized_later_recovery(self):
        env, context, stdout = self.stopped(
            'var x: Float = div(1.0,0.0)\nx = 4.0\nprint<Float>(x)')
        self.assertEqual(stdout, '')
        self.assertNotIn('x', env)
        self.assertEqual([r.related_event_ids for r in context.incomplete_statements], [(1,)])
        self.assertEqual(len(context.failure_history), 1)
        env, _, _ = self.stopped('let x: Float = div(1.0,0.0)\nprint<Int>(3)')
        self.assertNotIn('x', env)

    def test_failed_assignment_replaces_previous_value(self):
        env, context, stdout = self.stopped('var x: Float = 5.0\nx = div(1.0,0.0)\nprint<Int>(3)')
        self.assertEqual(env['x'].value, 5.0)
        self.assertEqual(len(context.failure_history), 1)
        self.assertEqual(stdout, '')
        self.assertEqual([r.statement_kind for r in context.incomplete_statements], ['AssignStmt'])

    def test_repeated_failure_is_not_collapsed(self):
        _, context, stdout = self.run_source('div(1.0,0.0)\ndiv(2.0,0.0)\nprint<Int>(3)')
        self.assertEqual(stdout, '3\n')
        self.assertEqual([e.event_id for e in context.failure_history], [1, 2])
        self.assertTrue(all(e.status is FailureStatus.UNRESOLVED for e in context.failure_history))
        self.assertEqual([r.related_event_ids for r in context.incomplete_statements], [(1,), (2,)])

    def test_fatal_errors_do_not_continue_or_enter_resolve(self):
        for failure in (RaisedFailure(FailureId.IOErr), TypeError('bug'),
                        KeyError('bug'), AssertionError('bug'), EvalError('bug')):
            with self.subTest(failure=failure):
                printer = Mock(side_effect=failure)
                with patch.dict(BUILTINS, {'core.int.print': printer}), self.assertRaises(FailureContractViolation if isinstance(failure, RaisedFailure) else type(failure)):
                    self.run_source('print<Int>(1)\nprint<Int>(3)')
                printer.assert_called_once_with(1)
        # Caller declaration must not legitimize an undeclared builtin failure.
        source = ('sig f() -> Unit { failure { IOErr } }\nfunc f() { print<Int>(1) }\n'
                  'resolve f() { IOErr { print<Int>(2) } }\nprint<Int>(3)')
        printer = Mock(side_effect=RaisedFailure(FailureId.IOErr))
        with patch.dict(BUILTINS, {'core.int.print': printer}), self.assertRaises(FailureContractViolation):
            self.run_source(source)
        printer.assert_called_once_with(1)

    def test_user_function_body_continues_with_child_frame(self):
        _, context, stdout = self.run_source(
            'sig f() -> Unit { failure { DivideByZero, FloatOverflow, FloatUnderflow } }\n'
            'func f() { div(1.0,0.0)\nprint<Int>(2) }\nf()\nprint<Int>(3)')
        self.assertEqual(stdout, '2\n3\n')
        self.assertEqual(len(context.call_frames), 2)
        self.assertEqual([r.scope for r in context.incomplete_statements], ['f'])

    def test_failed_return_does_not_execute_unreachable_body(self):
        env, context, stdout = self.stopped(
            'sig f() -> Float { failure { DivideByZero, FloatOverflow, FloatUnderflow } }\n'
            'func f() { return div(1.0,0.0)\nprint<Int>(9)\nreturn 4.0 }\n'
            'var x: Float = f()\nprint<Int>(3)')
        self.assertEqual(stdout, '')
        self.assertNotIn('x', env)
        self.assertEqual(context.incomplete_statements[0].statement_kind, 'ReturnStmt')

    def test_valid_return_after_incomplete_statement_keeps_root_history(self):
        env, context, stdout = self.run_source(
            'sig f() -> Int { failure { DivideByZero, FloatOverflow, FloatUnderflow } }\n'
            'func f() { div(1.0,0.0)\nreturn 4 }\nvar x: Int = f()\nprint<Int>(x)')
        self.assertEqual(env['x'].value, 4)
        self.assertEqual(stdout, '4\n')
        self.assertEqual(len(context.failure_history), 1)



if __name__ == '__main__':
    unittest.main()
