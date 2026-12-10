import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

import ginger.eval as evaluator
from ginger.builtin import BUILTINS
from ginger.core.failure_spec import FailureId
from ginger.errors import TypecheckError
from ginger.runtime.context import RuntimeContext
from ginger.runtime.failures import FailureStatus
from test_failure_contract import checked, recorded


class UninitializedReadTests(unittest.TestCase):
    def stopped(self, source):
        context, env, stream = RuntimeContext(), {}, io.StringIO()
        with redirect_stdout(stream), self.assertRaises(evaluator.MissingValueError) as error:
            evaluator._eval_program_with_context(checked(source)[0], context, env)
        self.assertEqual(stream.getvalue(), '')
        self.assertEqual(error.exception.cause_event_id, 1)
        event, = context.failure_history
        self.assertEqual((event.event_id, event.failure_id, event.status),
                         (1, FailureId.DivideByZero, FailureStatus.UNRESOLVED))
        self.assertEqual(context.next_event_id, 2)
        self.assertIsNone(context.last_contract_violation)
        self.assertIsNone(context.current_call_id)
        self.assertTrue(context.incomplete_statements)
        for record in context.incomplete_statements:
            self.assertEqual(record.related_event_ids, (1,))
        return env, context

    def test_independent_statement_continues(self):
        env, context, stdout = recorded(checked(
            'div(1.0,0.0)\nprint<Int>(999)')[0])
        self.assertEqual(stdout, '999\n')
        self.assertFalse(env)
        self.assertEqual(len(context.failure_history), 1)
        self.assertEqual(context.failure_history[0].status, FailureStatus.UNRESOLVED)

    def test_read_skips_print_and_continues(self):
        for keyword in ('var', 'let'):
            with self.subTest(keyword=keyword):
                env, _ = self.stopped(f'{keyword} a: Float = div(1.0,0.0)\nprint<Float>(a)\nprint<Int>(999)')
                self.assertNotIn('a', env)

    def test_dependent_binding_and_chain_propagate_cause(self):
        for tail in ('', '\nvar c: Float = add<Float>(b,1.0)\nprint<Int>(999)'):
            with self.subTest(tail=tail):
                add = Mock(return_value=2.0)
                with patch.dict(BUILTINS, {'core.float.add': add}):
                    env, _ = self.stopped('var a: Float = div(1.0,0.0)\n'
                                          'var b: Float = add<Float>(a,1.0)' + tail)
                add.assert_not_called()
                self.assertEqual(env, {})

    def test_recovery_and_subsequent_dependency(self):
        for tail, output in [('print<Float>(a)', '10.0\n'),
                             ('var b: Float = add<Float>(a,1.0)\nprint<Float>(b)', '11.0\n')]:
            with self.subTest(tail=tail):
                env, context, stdout = recorded(checked(
                    'var a: Float = resolve div(1.0,0.0) { DivideByZero { return 10.0 } }\n' + tail)[0])
                self.assertEqual(stdout, output)
                self.assertIsInstance(env['a'], evaluator.Cell)
                self.assertEqual(env['a'].value, 10.0)
                if 'b' in env:
                    self.assertEqual(env['b'].value, 11.0)
                self.assertEqual(len(context.failure_history), 1)
                self.assertEqual(context.failure_history[0].status, FailureStatus.RESOLVED)
        with self.assertRaisesRegex(TypecheckError, 'immutable'):
            checked('let a: Float = 0.0 a = 10.0')

    def test_public_entry_records_missing_value(self):
        result = evaluator.eval_program(checked('var a: Float = div(1.0,0.0)\nprint<Float>(a)')[0])
        self.assertEqual(result.incomplete_statements[-1].related_event_ids, (1,))

    def test_function_local_propagates_to_caller_binding(self):
        locals_seen = []
        original = evaluator.eval_block
        def observe(block, env, syms, outer=None):
            locals_seen.append(env)
            return original(block, env, syms, outer)
        add = Mock(return_value=2.0)
        with patch('ginger.eval.eval_block', side_effect=observe), patch.dict(BUILTINS, {'core.float.add': add}):
            env, context = self.stopped(
                'sig f(Float) -> Float { failure { DivideByZero, FloatOverflow, FloatUnderflow } }\n'
                'func f(x: Float) { var a: Float = div(x,0.0)\n'
                'var b: Float = add<Float>(a,1.0)\nreturn b }\n'
                'var result: Float = f(1.0)\nprint<Int>(999)')
        self.assertNotIn('result', env)
        self.assertEqual(set(locals_seen[0]), {'x'})
        self.assertEqual(context.failure_history[0].call_id, 2)
        self.assertEqual(context.unresolved_pending(1), (1,))
        add.assert_not_called()

    def test_thunk_capture_propagates_when_forced_even_after_recovery(self):
        env, context = self.stopped(
            'sigtype DeferredFloat() -> Float { failure { Never } }\nvar a: Float = div(1.0,0.0)\nvar t: Thunk<DeferredFloat> = thunk(a)\n'
            'a = 10.0\nprint<Float>(force(t))\nprint<Int>(999)')
        self.assertNotIn('a', env)
        self.assertNotIn('t', env)
        self.assertEqual(len(context.call_frames), 1)

    def test_resolve_handler_uninitialized_read_preserves_cause(self):
        with self.assertRaisesRegex(TypecheckError, "unknown identifier 'a'"):
            checked('var a: Float = resolve div(1.0,0.0) { DivideByZero { return a } }')
