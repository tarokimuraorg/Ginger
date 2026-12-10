"""Finite Float domain, arithmetic failures, and external boundaries."""
import io
import math
import sys
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

import ginger.eval as evaluator
from ginger.ast import FloatLit
from ginger.builtin import BUILTINS
from ginger.core.failure_spec import FailureId
from ginger.errors import TypecheckError
from ginger.runtime.failures import FailureStatus
from ginger.runtime.results import EvalResult, Value
from test_failure_contract import checked


class FloatUnderflowTests(unittest.TestCase):
    def execute(self, source):
        program, diagnostics = checked(source)
        out = io.StringIO()
        with redirect_stdout(out):
            result = evaluator.eval_program(program)
        return result, diagnostics, out.getvalue()

    def test_literal_domain_and_source_spelling(self):
        for spelling in ['5e-324', '-5e-324', '1e-308', '2.225073858507201e-308', '1.0', '1e-307', repr(sys.float_info.min), '0.0', '-0.0',
                         '0e-400', '-0e-400', '0.000E-999999', '0e400']:
            with self.subTest(spelling=spelling):
                result, diagnostics, _ = self.execute(f'var x: Float = {spelling}')
                self.assertEqual(result.environment['x'].value, float(spelling))
                self.assertEqual(diagnostics.items, [])
        for spelling in ['1e-400',
                         '0.' + '0' * 400 + '1']:
            for expr in [spelling, f'-{spelling}', f'thunk({spelling})']:
                with self.subTest(expr=expr), self.assertRaisesRegex(TypecheckError, 'must not round to zero'):
                    checked('sigtype D() -> Float {} var t: Thunk<D> = ' + expr if expr.startswith('thunk(') else f'print<Int>({expr})')

    def test_exact_zero_including_sign(self):
        for expr, expected in [('mul<Float>(0.0,0.5)', 0.0), ('mul<Float>(-0.0,0.5)', -0.0),
                               ('sub<Float>(1.0,1.0)', 0.0), ('add<Float>(1e-307,-1e-307)', 0.0),
                               ('div(-0.0,1e308)', -0.0), ('neg<Float>(0.0)', -0.0)]:
            with self.subTest(expr=expr):
                result, _, _ = self.execute(f'var x: Float = {expr}')
                self.assertEqual(result.failure_history, ())
                self.assertEqual(math.copysign(1, result.environment['x'].value), math.copysign(1, expected))

    def test_all_operations_positive_negative_subnormal_and_rounded_zero(self):
        lo = sys.float_info.min
        hi = math.nextafter(lo, math.inf)
        cases = [('sub', hi, lo), ('sub', lo, hi), ('add', hi, -lo), ('add', lo, -hi),
                 ('mul', 1e-307, .01), ('mul', -1e-307, .01),
                 ('mul', 1e-307, 1e-307), ('mul', -1e-307, 1e-307),
                 ('div', lo, 2.0), ('div', -lo, 2.0),
                 ('mul', 5e-324, 0.5), ('mul', -5e-324, 0.5),
                 ('div', 5e-324, 2.0), ('div', -5e-324, 2.0), ('div', 1e-307, 1e308), ('div', -1e-307, 1e308)]
        for op, a, b in cases:
            with self.subTest(op=op, a=a, b=b):
                result, diagnostics, stdout = self.execute(f'var x: Float = {op}{"" if op == "div" else "<Float>"}({a!r},{b!r})\nprint<Int>(7)')
                expected = {'add': lambda: a+b, 'sub': lambda: a-b, 'mul': lambda: a*b, 'div': lambda: a/b}[op]()
                if expected != 0.0:
                    self.assertEqual(result.environment['x'].value, expected)
                    self.assertEqual(result.failure_history, ())
                    self.assertIsNone(result.value_contract_violation)
                    continue
                self.assertNotIn('x', result.environment)
                self.assertEqual(result.missing_value_error.cause_event_id, 1)
                self.assertEqual(stdout, '')
                event, = result.failure_history
                self.assertEqual(event.failure_id, FailureId.FloatUnderflow)
                self.assertEqual(event.status, FailureStatus.UNRESOLVED)
                self.assertIsNone(result.value_contract_violation)
                self.assertIsNone(result.contract_violation)
                self.assertIn('FloatUnderflow', diagnostics.items[0].message)
                self.assertEqual(result.incomplete_statements[0].related_event_ids, (event.event_id,))

    def test_normal_boundary_results(self):
        for expr in [f'mul<Float>({sys.float_info.min!r},1.0)', f'div({sys.float_info.min!r},1.0)',
                     f'add<Float>({sys.float_info.min!r},0.0)', f'sub<Float>({sys.float_info.min!r},0.0)']:
            result, _, _ = self.execute(f'var x: Float = {expr}')
            self.assertEqual(result.environment['x'].value, sys.float_info.min)
            self.assertEqual(result.failure_history, ())

    def test_failed_write_explicit_recovery_preserves_history(self):
        result, _, out = self.execute('var x: Float = 9.0\nx = resolve mul<Float>(5e-324,0.5) '
            '{ FloatUnderflow { return 0.0 } }\nprint<Float>(x)')
        self.assertEqual(out, '0.0\n')
        self.assertEqual(result.failure_history[0].status, FailureStatus.RESOLVED)
        self.assertEqual(result.unresolved_events, ())

    def test_generic_thunk_and_function_local_resolve(self):
        source = ('sig inner<U>(U,U) -> U { require U guarantees Multipliable '
                  'failure { IntegerOverflow when U in BoundedArithmetic } '
                  'failure { FloatOverflow when U in FiniteArithmetic } '
                  'failure { FloatUnderflow when U in FiniteArithmetic } }\n'
                  'func inner(a: U,b: U) { return resolve mul<U>(a,b) { FloatUnderflow { return a } } }\n'
                  'sig safe<T>(T,T) -> T { require T guarantees Multipliable failure { IntegerOverflow when T in BoundedArithmetic, FloatOverflow when T in FiniteArithmetic, FloatUnderflow when T in FiniteArithmetic } }\n'
                  'func safe(a: T,b: T) { return inner<T>(a,b) }\n'
                  'print<Float>(safe<Float>(1e-307,1e-307))')
        result, diagnostics, out = self.execute(source)
        self.assertEqual([d.message for d in diagnostics], ['unhandled failures: FloatOverflow, FloatUnderflow'])
        self.assertEqual(out, '1e-307\n')
        self.assertEqual(result.failure_history[0].status, FailureStatus.RESOLVED)
        self.assertIsNone(result.contract_violation)
        for frame in result.call_frames.values():
            if frame.function_name == 'inner':
                self.assertEqual(frame.declared_failure_contract,
                                 frozenset({FailureId.FloatOverflow, FailureId.FloatUnderflow}))

    def test_static_upper_bound_thunk_and_resolve_qualification(self):
        for source in [
            'sig f() -> Float { failure { FloatOverflow } }\nfunc f() { return mul<Float>(1.0,2.0) }',
            'sigtype CheckedFloat() -> Float { failure { FloatOverflow } }\nvar t: Thunk<CheckedFloat> = thunk(mul<Float>(1.0,2.0))',
            'sig f<T>(T,T) -> T { require T guarantees Multipliable '
            'failure { IntegerOverflow when T in BoundedArithmetic } '
            'failure { FloatOverflow when T in FiniteArithmetic } }\n'
            'func f(a: T,b: T) { return mul<T>(a,b) }']:
            with self.subTest(source=source), self.assertRaisesRegex(TypecheckError, 'FloatUnderflow|contract|cannot resolve'):
                checked(source)

        with self.assertRaisesRegex(TypecheckError, 'no declared or inferred'):
            checked('resolve neg<Float>(1.0) { FloatUnderflow {} }')

    def test_direct_builtin_alias_runtime_contract(self):
        for declared in ['', 'failure { FloatUnderflow }']:
            result, _, _ = self.execute('sig alias(Float,Float) -> Float { '+ declared +
                ' builtin core.float.mul }\nvar x: Float = alias(5e-324,0.5)')
            if declared:
                self.assertIsNone(result.contract_violation)
                self.assertEqual(result.failure_history[0].failure_id, FailureId.FloatUnderflow)
            else:
                self.assertEqual(result.contract_violation.failure_id, FailureId.FloatUnderflow)
                self.assertEqual(result.failure_history, ())

    def test_repeated_force_records_distinct_underflows(self):
        result, _, out = self.execute(
            'sigtype DeferredFloatArithmetic() -> Float { failure { FloatOverflow, FloatUnderflow } }\nvar t: Thunk<DeferredFloatArithmetic> = thunk(mul<Float>(5e-324,0.5))\n'
            'var x: Float = resolve force(t) { FloatUnderflow { return 0.0 } }\n'
            'print<Float>(x)\nvar y: Float = force(t)')
        self.assertEqual(out, '0.0\n')
        self.assertEqual([e.failure_id for e in result.failure_history], [FailureId.FloatUnderflow] * 2)
        self.assertEqual([e.status for e in result.failure_history],
                         [FailureStatus.RESOLVED, FailureStatus.UNRESOLVED])
        self.assertNotEqual(result.failure_history[0].event_id, result.failure_history[1].event_id)
        self.assertNotIn('y', result.environment)
        self.assertEqual(result.missing_value_error.cause_event_id, 2)

    def test_custom_builtin_subnormal_reaches_consumers(self):
        for payload in [5e-324, -5e-324]:
            consumer = Mock(return_value=("Ordering", "Right"))
            with patch.dict(BUILTINS, {'test.bad': lambda: payload, 'core.float.cmp': consumer}):
                result, _, out = self.execute('sig bad() -> Float { builtin test.bad }\n'
                    'var x: Float = bad()\nprint<Ordering>(cmp<Float>(x,1.0))')
            consumer.assert_called_once_with(payload, 1.0)
            self.assertEqual(out, 'Right\n')
            self.assertEqual(result.environment['x'].value, payload)
            self.assertIsNone(result.value_contract_violation)
            self.assertEqual(result.failure_history, ())

    def test_subnormal_at_each_consumer_boundary(self):
        original = evaluator.eval_expr
        for payload in [5e-324, -5e-324]:
            def injected(expr, *args, **kwargs):
                if isinstance(expr, FloatLit) and expr.value == 42.0:
                    return EvalResult(Value(payload))
                return original(expr, *args, **kwargs)
            for source, boundary in [
                ('var x: Float = 42.0', 'binding_write'),
                ('var x: Float = 0.0\nx = 42.0\nvar y: Float = x', 'binding_read'),
                ('print<Float>(42.0)', 'call_argument'),
                ('sig f(Float) -> Float {}\nfunc f(a: Float) { return a }\nvar x: Float = f(42.0)', 'call_argument'),
                ('sig f() -> Float {}\nfunc f() { return 42.0 }\nvar x: Float = f()', 'function_return'),
                ('sigtype D() -> Float {} var t: Thunk<D> = thunk(42.0) var x: Float = force(t)', 'thunk')]:
                with self.subTest(boundary=boundary, payload=payload), patch('ginger.eval.eval_expr', side_effect=injected):
                    result, _, out = self.execute(source)
                self.assertEqual(out, str(payload) + '\n' if source == 'print<Float>(42.0)' else '')
                self.assertIsNone(result.value_contract_violation)
                if 'x' in result.environment:
                    self.assertEqual(result.environment['x'].value, payload)
                self.assertEqual(result.failure_history, ())

    def test_add_sub_contracts_and_argument_failure_propagation(self):
        for op in ['add', 'sub']:
            source = ('sig f<T>(T,T) -> T { require T guarantees ' +
                      ('Addable failure { StringOverflow when T in BoundedString }' if op == 'add' else 'Subtractable') +
                      ' failure { IntegerOverflow when T in BoundedArithmetic } '
                      'failure { FloatOverflow when T in FiniteArithmetic } }\n' +
                      f'func f(a: T,b: T) {{ return {op}<T>(a,b) }}\n')
            result, diagnostics, _ = self.execute(source + 'var x: Float = f<Float>(5e-324,5e-324)')
            self.assertEqual([d.message for d in diagnostics], ['unhandled failures: FloatOverflow'])
            self.assertEqual(result.failure_history, ())
            for frame in result.call_frames.values():
                if frame.function_name == 'f':
                    self.assertEqual(frame.declared_failure_contract, frozenset({FailureId.FloatOverflow}))
            with self.assertRaisesRegex(TypecheckError, 'no declared or inferred'):
                checked(f'resolve {op}<Float>(5e-324,5e-324) {{ FloatUnderflow {{ print<Int>(0) }} }}')
            result, _, out = self.execute(f'var x: Float = {op}<Float>(resolve mul<Float>(5e-324,0.5) {{ FloatUnderflow {{ return 0.0 }} }},0.0)\n'
                'print<Float>(x)')
            self.assertEqual(out, '0.0\n')
            self.assertEqual(len(result.failure_history), 1)
            self.assertEqual(result.failure_history[0].status, FailureStatus.RESOLVED)

    def test_external_api_accepts_subnormal_and_detects_zero_loss(self):
        from ginger.ast import TypeRef
        from ginger.builtin import FLOAT_ARITHMETIC_FAILURES
        from ginger.runtime.builtin_bridge import invoke_builtin
        from ginger.runtime.context import RuntimeContext
        from ginger.runtime.results import NoValue
        for value in [5e-324, -5e-324]:
            for op, other, lost in [('mul', 1.0, False), ('div', 1.0, False),
                                    ('mul', 0.5, True), ('div', 2.0, True)]:
                with self.subTest(value=value, op=op, lost=lost):
                    context = RuntimeContext()
                    frame = context.create_call('external')
                    implementation = f'core.float.{op}'
                    outcome = invoke_builtin(implementation, [value, other],
                        FLOAT_ARITHMETIC_FAILURES[implementation], context, frame.call_id,
                        return_type=TypeRef('Float'))
                    if lost:
                        self.assertIsInstance(outcome.value_result, NoValue)
                        self.assertEqual([e.failure_id for e in context.failure_history], [FailureId.FloatUnderflow])
                    else:
                        self.assertEqual(outcome.value_result.value, value)
                        self.assertEqual(context.failure_history, ())

    def test_rounding_comparisons_and_exact_subnormal_zero(self):
        result, _, out = self.execute('print<Float>(mul<Float>(5e-324,0.0))\nprint<Float>(sub<Float>(5e-324,5e-324))\n'
            'print<Float>(add<Float>(5e-324,-5e-324))\nprint<Float>(add<Float>(0.1,0.2))\n'
            'print<Bool>(eq<Float>(add<Float>(0.1,0.2),0.3))\nprint<Ordering>(cmp<Float>(add<Float>(0.1,0.2),0.3))')
        self.assertEqual(out, '0.0\n0.0\n0.0\n0.30000000000000004\nfalse\nLeft\n')
        self.assertEqual(result.failure_history, ())
