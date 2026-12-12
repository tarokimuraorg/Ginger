import io
import subprocess
import sys
import unittest
from contextlib import redirect_stdout, redirect_stderr
from dataclasses import FrozenInstanceError
from pathlib import Path
from unittest.mock import patch

import ginger.eval as evaluator
from ginger.builtin import BUILTINS
from ginger.core.failure_spec import EMPTY_FAILURES, FailureId
from ginger.main import main
from internal_declarations import run, execute, compile
from ginger.runtime.context import RuntimeContext
from ginger.runtime.failures import FailureStatus, FailureContractViolation
from ginger.runtime.results import ExecutionResult


class ExecutionResultTests(unittest.TestCase):
    def capture(self, source):
        stream = io.StringIO()
        with redirect_stdout(stream):
            result = run(source)
        self.assertIsInstance(result, ExecutionResult)
        return result, stream.getvalue()

    def test_unresolved_history_does_not_stop_successful_statements(self):
        from ginger.cli import report_result

        context = RuntimeContext()
        with context.call("earlier") as frame:
            event = context.register_failure(FailureId.IOErr, origin="earlier", call_id=frame.call_id)
        out = io.StringIO()
        with redirect_stdout(out):
            env = evaluator._eval_program_with_context(compile('print<Int>(1) print<Int>(2)'), context)
        result = ExecutionResult.from_context(env, context)
        self.assertEqual(out.getvalue(), '1\n2\n')
        self.assertEqual(result.unresolved_events, (event,))
        self.assertIsNone(result.terminal_failure_event_id)
        with redirect_stderr(io.StringIO()):
            self.assertEqual(report_result(result), 0)

    def test_normal_public_entry_points(self):
        for entry in (execute, evaluator.eval_program):
            result = entry(compile('var x: Int = 3'))
            self.assertEqual(result.environment['x'].value, 3)
            self.assertEqual(result.failure_history, ())
            self.assertEqual(result.unresolved_events, ())
            self.assertIsNone(result.contract_violation)

    def test_unresolved_multiple_events_and_incomplete_bindings(self):
        result, stdout = self.capture('div(1.0,0.0)\n'
                                      'div(2.0,0.0)\nvar y: Int = 3\nprint<Int>(y)')
        self.assertEqual(stdout, '')
        self.assertNotIn('x', result.environment)
        self.assertNotIn('y', result.environment)
        self.assertEqual(result.terminal_failure_event_id, 1)
        self.assertIsNone(result.missing_value_error)
        self.assertEqual([e.event_id for e in result.unresolved_events], [1])
        self.assertIsNone(result.contract_violation)
        record = result.incomplete_statements[0]
        self.assertEqual((record.scope, record.statement_index, record.statement_kind,
                          record.call_id, record.related_event_ids), ('<program>', 0, 'ExprStmt', 1, (1,)))
        self.assertEqual(result.call_frames[1].pending_event_ids, (1,))

    def test_resolved_and_caused_by(self):
        result, _ = self.capture('var x: Float = resolve div(1.0,0.0) '
                                ' { DivideByZero { return 2 } }')
        self.assertEqual(result.failure_history[0].status, FailureStatus.RESOLVED)
        self.assertEqual(result.unresolved_events, ())
        self.assertEqual(result.call_frames[1].pending_event_ids, (1,))
        result, _ = self.capture('var x: Float = resolve div(1.0,0.0) '
                                ' { DivideByZero { return div(2.0,0.0) } }')
        original, new = result.failure_history
        self.assertEqual(new.caused_by, original.event_id)
        self.assertEqual(result.unresolved_events, (original, new))

    def test_force_uses_sigtype_recovery_permissions(self):
        from ginger.errors import TypecheckError

        binding = 'let t: Thunk<Deferred> = thunk(div(1.0,0.0)) '
        force = 'let x: Float = force(t)'
        recover = 'let x: Float = resolve force(t) { DivideByZero { return 1.0 } }'
        empty = 'sigtype Deferred() -> Float {} ' + binding
        allowed = 'sigtype Deferred() -> Float { failure { DivideByZero } } ' + binding
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            created, _ = self.capture(empty)
            self.assertFalse(created.failure_history)
            result, _ = self.capture(empty + force)
            event, = result.failure_history
            self.assertEqual(event.failure_id, FailureId.DivideByZero)
            self.assertEqual(result.unresolved_events, (event,))
            self.assertEqual(result.incomplete_statements[-1].cause_event_id, event.event_id)
            self.assertIsNone(result.contract_violation)
            with self.assertRaisesRegex(TypecheckError, 'does not declare DivideByZero'):
                compile(empty + recover)
            result, _ = self.capture(allowed + recover)
            event, = result.failure_history
            self.assertEqual((event.event_id, event.failure_id, event.status),
                             (1, FailureId.DivideByZero, FailureStatus.RESOLVED))
            self.assertEqual(result.environment['x'].value, 1.0)
            self.assertFalse(result.unresolved_events)
            safe, _ = self.capture(allowed.replace('div(1.0,0.0)', '5.0') + recover)
            self.assertEqual(safe.environment['x'].value, 5.0)
            self.assertFalse(safe.failure_history)
        self.assertEqual(stderr.getvalue(), '')

    def test_nested_frame_path(self):
        result, _ = self.capture('sig a() -> Float { failure { DivideByZero, FloatOverflow, FloatUnderflow } }\n'
            'sig b() -> Float { failure { DivideByZero, FloatOverflow, FloatUnderflow } }\nfunc a() { return b() }\n'
            'func b() { return div(1.0,0.0) }\nvar x: Float = a()')
        event, = result.failure_history
        child = result.call_frames[event.call_id]
        parent = result.call_frames[child.parent_call_id]
        root = result.call_frames[parent.parent_call_id]
        self.assertEqual([child.function_name, parent.function_name, root.function_name], ['b', 'a', '<program>'])
        self.assertTrue(all(f.pending_event_ids == (event.event_id,) for f in (child, parent, root)))

    def test_builtin_violation_preserves_environment_and_stops(self):
        result, stdout = self.capture('sig raw(Float,Float) -> Float { builtin core.float.div }\n'
            'var x: Int = 4\nvar y: Float = raw(1.0,0.0)\nx = 9\nprint<Int>(x)')
        self.assertEqual(stdout, '')
        self.assertEqual(result.environment['x'].value, 4)
        self.assertNotIn('y', result.environment)
        event, = result.failure_history
        self.assertEqual(result.incomplete_statements[-1].cause_event_id, event.event_id)
        self.assertIsNone(result.contract_violation)
        self.assertEqual(event.origin, 'core.float.div')

    def test_function_violation_keeps_event_and_stopped_environment(self):
        original = evaluator.eval_user_func
        def stale(name, args, syms, env, resolved):
            syms.sig_failures[name] = EMPTY_FAILURES
            return original(name, args, syms, env, resolved)
        with patch('ginger.eval.eval_user_func', side_effect=stale):
            result, stdout = self.capture('sig f() -> Int { failure { DivideByZero, FloatOverflow, FloatUnderflow } }\n'
                'func f() { print<Float>(div(1.0,0.0))\nreturn 3 }\n'
                'var before: Int = 7\nvar x: Int = f()\nprint<Int>(99)')
        self.assertEqual(stdout, '')
        self.assertEqual(result.environment['before'].value, 7)
        self.assertNotIn('x', result.environment)
        self.assertEqual(result.missing_value_error.cause_event_id, result.failure_history[0].event_id)
        self.assertEqual(result.unresolved_events, result.failure_history)
        self.assertEqual(result.call_frames[result.failure_history[0].call_id].function_name, 'f')

    def test_snapshot_independent_of_runtime(self):
        context = RuntimeContext()
        env = evaluator._eval_program_with_context(compile('var x: Float = 2.0 div(1.0,0.0)'), context)
        result = ExecutionResult.from_context(env, context)
        context.resolve(1)
        context.create_call('later')
        env.clear()
        self.assertIn('x', result.environment)
        self.assertEqual(len(result.unresolved_events), 1)
        self.assertEqual(len(result.call_frames), 1)
        with self.assertRaises(TypeError):
            result.call_frames[2] = None
        with self.assertRaises(TypeError):
            result.environment['y'] = None
        try:
            context.fail_contract(failure_id=FailureId.IOErr, origin='custom', violating_call_id=1,
                violating_function_or_builtin='custom', declared_contract=EMPTY_FAILURES, boundary_kind='builtin')
        except FailureContractViolation:
            snapshot = ExecutionResult.from_context({}, context)
        context.last_contract_violation.origin = 'changed'
        self.assertEqual(snapshot.contract_violation.origin, 'custom')
        with self.assertRaises(FrozenInstanceError):
            snapshot.contract_violation.origin = 'changed'

    def test_frozen_binding_records_do_not_deep_freeze_opaque_payload(self):
        payload = []
        with patch.dict(BUILTINS, {'test.make': lambda: payload}):
            result, _ = self.capture('type Box<T>\nsig make() -> Box<Int> { builtin test.make }\n'
                                     'var x: Box<Int> = make()')
        cell = result.environment['x']
        for field, value in [('value', []), ('typ', None), ('mutable', False)]:
            with self.subTest(field=field), self.assertRaises(FrozenInstanceError):
                setattr(cell, field, value)
        with self.assertRaises(TypeError):
            result.environment['x'] = evaluator.Cell([], True)
        cell.value.append(1)
        self.assertIs(cell.value, payload)
        self.assertEqual(payload, [1])

    def test_python_and_compile_errors_still_raise(self):
        error = TypeError('implementation bug')
        with patch.dict(BUILTINS, {'core.int.print': lambda x: (_ for _ in ()).throw(error)}):
            with self.assertRaises(TypeError) as caught:
                run('print<Int>(1)')
        self.assertIs(caught.exception, error)
        from ginger.errors import TypecheckError
        with self.assertRaises(TypecheckError):
            run('var x: Int = 1.0')
        with self.assertRaises(SyntaxError):
            run('var =')

    def test_custom_builtin_python_division_error_is_not_a_ginger_failure(self):
        error = ZeroDivisionError('custom implementation bug')
        def broken():
            raise error
        # Even a sig declaring DivideByZero must not legitimize a Python error.
        with patch.dict(BUILTINS, {'test.broken': broken}):
            with self.assertRaises(ZeroDivisionError) as caught:
                self.capture('sig broken() -> Float { failure { DivideByZero } builtin test.broken }\n'
                             'var x: Float = resolve broken() '
                             '{ DivideByZero { return 9 } }\nprint<Int>(3)')
        self.assertIs(caught.exception, error)

    def test_standard_demo_runs_scene_3(self):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "ginger.main"],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "-1\n0.0\n")
        self.assertEqual(result.stderr, '')

    def test_cli_diagnostics_and_exit_codes(self):
        cases = [('', 0, ''),
                 ('var x: Float = resolve div(1.0,0.0) { DivideByZero { return 2 } }', 0, ''),
                 ('div(1.0,0.0)\ndiv(2.0,0.0)\nprint<Int>(3)', 1, 'Unresolved failure: DivideByZero'),
                 ('sig raw(Float,Float) -> Float { builtin core.float.div }\nprint<Float>(raw(1.0,0.0))\nprint<Int>(3)', 1, 'Unresolved failure: DivideByZero')]
        for source, code, diagnostic in cases:
            with self.subTest(source=source):
                out, err = io.StringIO(), io.StringIO()
                with patch('ginger.main.run', side_effect=lambda _: run(source)), redirect_stdout(out), redirect_stderr(err):
                    self.assertEqual(main(), code)
                self.assertIn(diagnostic, err.getvalue())
                self.assertNotIn('Traceback', err.getvalue())
                if 'Unresolved' in diagnostic:
                    self.assertEqual(out.getvalue(), '')
                    count = 1
                    self.assertEqual(err.getvalue().count('Unresolved failure:'), count)
                    self.assertIn(f'event: #{count}', err.getvalue())
                elif code:
                    self.assertEqual(out.getvalue(), '')
                else:
                    self.assertEqual(err.getvalue(), '')
        out, err = io.StringIO(), io.StringIO()
        # Keep this regression independent of the demo selected by main.
        source = (Path(__file__).parents[1] / 'ginger/scripts/Scene_1.ginger').read_text(encoding='utf-8')
        with patch('ginger.main.run', side_effect=lambda _: run(source)), redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(main(), 0)
        self.assertEqual(out.getvalue(), '3\n9\n4.5\n-9\n')
        self.assertEqual(err.getvalue().splitlines(), [])
