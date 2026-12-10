import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import ginger.eval as evaluator
from ginger.errors import MissingValueError, TypecheckError
from ginger.runtime.context import RuntimeContext
from ginger.runtime.failures import FailureStatus
from test_failure_contract import checked, recorded


class FailedReassignmentTests(unittest.TestCase):
    def test_read_and_read_modify_write_propagate_without_new_event(self):
        for read in ('print<Float>(x)', 'x = add<Float>(x,1.0)'):
            with self.subTest(read=read):
                env, context = {}, RuntimeContext()
                with self.assertRaises(MissingValueError) as error:
                    evaluator._eval_program_with_context(checked('var x: Float = 5.0 x = div(1.0,0.0) ' + read)[0], context, env)
                self.assertEqual(env['x'].value, 5.0)
                event, = context.failure_history
                self.assertEqual(event.event_id, error.exception.cause_event_id)
                self.assertEqual(context.incomplete_statements[0].related_event_ids, (event.event_id,))

    def test_initialization_and_reassignment_recover_identically(self):
        for prefix in ('var x: Float = ', 'var x: Float = 5.0\nx = '):
            with self.subTest(prefix=prefix):
                env, context, stdout = recorded(checked(prefix +
                    'resolve div(1.0,0.0) { DivideByZero { return 8.0 } }\nprint<Int>(3)\nprint<Float>(x)')[0])
                self.assertEqual(stdout, '3\n8.0\n')
                self.assertEqual(env['x'].value, 8.0)
                event, = context.failure_history
                self.assertEqual(event.status, FailureStatus.RESOLVED)
                self.assertEqual(context.unresolved_pending(1), ())

    def test_local_read_propagates_or_recovers(self):
        for recover in (False, True):
            rhs = 'add<Int>(9007199254740991,1)'
            if recover:
                rhs = 'resolve ' + rhs + ' { IntegerOverflow { return 8 } }'
            result = evaluator.eval_program(checked('sig local() -> Int { failure { IntegerOverflow } } '
                'func local() { var y: Int = 7 y = ' + rhs + ' return y } var z: Int = local()')[0])
            event, = result.failure_history
            self.assertEqual(event.call_id, 2)
            if recover:
                self.assertEqual(result.environment['z'].value, 8)
                self.assertEqual(event.status, FailureStatus.RESOLVED)
            else:
                self.assertNotIn('z', result.environment)
                self.assertEqual(result.missing_value_error.cause_event_id, event.event_id)

    def test_successful_assignment_and_let_restriction(self):
        env, context, stdout = recorded(checked(
            'var x: Float = 5.0\nx = add<Float>(x,1.0)\nprint<Float>(x)')[0])
        self.assertEqual(stdout, '6.0\n')
        self.assertEqual(env['x'].value, 6.0)
        self.assertEqual(context.failure_history, ())
        for initializer in ('5.0', 'div(1.0,0.0)'):
            with self.subTest(initializer=initializer), self.assertRaisesRegex(TypecheckError, 'immutable'):
                checked(f'let x: Float = {initializer}\nx = 8.0')
