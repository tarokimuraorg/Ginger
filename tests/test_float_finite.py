import io
import math
import sys
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

from test_failure_contract import checked
from ginger.ast import FloatLit, IntLit, TypeRef
from ginger.builtin import BUILTINS, builtin_failure_contract
from ginger.core.failure_spec import EMPTY_FAILURES, FailureId, failures
from ginger.diagnostics import Diagnostics
from ginger.errors import TypecheckError
from ginger.lower import lower_program
from internal_declarations import parse
from ginger.tokenizer import tokenize
from ginger.typecheck import typecheck_program
from ginger.eval import UninitializedBinding, eval_program
from ginger.numeric import INT_MIN, INT_MAX
from ginger.runtime.builtin_bridge import invoke_builtin
from ginger.runtime.context import RuntimeContext
from ginger.runtime.failures import FailureStatus
from ginger.runtime.results import NoValue
from ginger.runtime.value_contract import ValueContractViolation
from ginger.symbols_builder import build_symbols


FLOAT_OVERFLOW = failures(FailureId.FloatOverflow, FailureId.FloatUnderflow)
MAX = sys.float_info.max


def literal(value):
    # Keep decimal spelling to cover the original literal path.
    text = format(abs(value), '.1074f').rstrip('0')
    if text.endswith('.'):
        text += '0'
    return f'(-{text})' if math.copysign(1, value) < 0 else text


class FloatFiniteTests(unittest.TestCase):
    def execute(self, source):
        program, diagnostics = checked(source)
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            result = eval_program(program)
        return result, diagnostics, stdout.getvalue()

    def test_exponent_spellings_tokens_ast_lowering_and_values(self):
        for mantissa in ['1', '1.0', '1.5', '.5']:
            for marker in ['e', 'E']:
                for exponent in ['3', '+3', '-3', '10', '+10', '-10']:
                    spelling = mantissa + marker + exponent
                    with self.subTest(spelling=spelling):
                        token, eof = tokenize(spelling)
                        self.assertEqual((token.kind, token.text, token.pos), ('FLOAT', spelling, 0))
                        self.assertEqual(eof.kind, 'EOF')
                        program = parse(f'var x: Float = {spelling}')
                        self.assertEqual(program.items[0].expr, FloatLit(float(spelling)))
                        self.assertEqual(lower_program(program), program)
                        result, diagnostics, _ = self.execute(f'var x: Float = {spelling}')
                        self.assertIs(type(result.environment['x'].value), float)
                        self.assertEqual(result.environment['x'].value, float(spelling))
                        self.assertEqual(diagnostics.items, [])

    def test_exponent_print_output(self):
        _, _, stdout = self.execute('\n'.join(f'print<Float>({s})' for s in
            ['1e3', '1E3', '1e+3', '1e-3', '1.5e2', '1.5E-2']))
        self.assertEqual(stdout, '1000.0\n1000.0\n1000.0\n0.001\n150.0\n0.015\n')

    def test_exponent_static_type_and_widening_metadata(self):
        program = lower_program(parse('var x: Float = 1\nvar y: Float = 1e0'))
        syms = build_symbols(program)
        typecheck_program(program, Diagnostics(), syms=syms)
        self.assertIsInstance(program.items[0].expr, IntLit)
        self.assertIsInstance(program.items[1].expr, FloatLit)
        self.assertEqual([syms.expression_types[id(item.expr)] for item in program.items],
                         [TypeRef('Int'), TypeRef('Float')])
        for typ in ['Int', 'Int64']:
            with self.subTest(typ=typ), self.assertRaises(TypecheckError):
                checked(f'var x: {typ} = 1e3')

    def test_exponent_finite_boundaries_and_underflow(self):
        for spelling in ['1e308', '1.7976931348623157e308', '1e-3', '1e-10', '2.2250738585072014e-308', '0e-400']:
            with self.subTest(spelling=spelling):
                self.assertTrue(math.isfinite(float(spelling)))
                result, _, _ = self.execute(f'var x: Float = {spelling}')
                self.assertEqual(result.environment['x'].value, float(spelling))

    def test_nonfinite_exponents_rejected_statically(self):
        for spelling in ['1e400', '1E+400', '1.7976931348623159e308']:
            self.assertFalse(math.isfinite(float(spelling)))
            for expression in [spelling, f'(-{spelling})', f'thunk({spelling})']:
                with self.subTest(expression=expression), self.assertRaisesRegex(
                        TypecheckError, 'Float literal must be finite'):
                    checked('sigtype D() -> Float {} var t: Thunk<D> = ' + expression if expression.startswith('thunk(') else f'print<Int>({expression})')

    def test_malformed_exponent_diagnostic(self):
        for mantissa in ['1', '1.0']:
            for marker in ['e', 'E']:
                for sign in ['', '+', '-']:
                    spelling = mantissa + marker + sign
                    with self.subTest(spelling=spelling), self.assertRaisesRegex(
                            SyntaxError, 'Float exponent requires digits at 12'):
                        parse(f'print<Int>( {spelling})')

    def test_excluded_float_syntax(self):
        for spelling in ['001.5e3', '.e3', '1.e3', '1.', '001.5', '1e3i64', '1.0e3i64', '1i64e3']:
            with self.subTest(spelling=spelling), self.assertRaises(SyntaxError):
                parse(f'print<Int>({spelling})')

    def test_exponent_sign_preserves_unary_grammar(self):
        self.assertEqual([(t.kind, t.text) for t in tokenize('-1e-3')[:-1]],
                         [('SYM', '-'), ('FLOAT', '1e-3')])
        self.assertEqual([(t.kind, t.text) for t in tokenize('+1e+3')[:-1]],
                         [('SYM', '+'), ('FLOAT', '1e+3')])
        for expression in ['+1e3', '1e3 * -1e3', '--1e3']:
            with self.subTest(expression=expression), self.assertRaises(SyntaxError):
                parse(f'print<Int>({expression})')
        for spelling in ['1e3', '1e-3', '0e0', '0e-400']:
            result, _, _ = self.execute(f'var x: Float = (-{spelling})')
            self.assertEqual(result.environment['x'].value, -float(spelling))
            self.assertEqual(math.copysign(1, result.environment['x'].value), -1)
            self.assertEqual(lower_program(parse(f'print<Int>((-{spelling}))')).items[0].expr.args[0].expr.args, lower_program(parse(f'print<Int>(neg<Float>({spelling}))')).items[0].expr.args[0].expr.args)

    def test_numeric_and_identifier_token_regressions(self):
        for spelling, kind in [('1', 'INT'), ('123', 'INT'), ('0', 'INT'),
                               ('1i64', 'INT64'), ('0i64', 'INT64'),
                               ('0.0', 'FLOAT'), ('1.0', 'FLOAT'), ('.0', 'FLOAT'),
                               ('123e2', 'FLOAT'), ('energy', 'IDENT'), ('Energy', 'IDENT'),
                               ('nan', 'IDENT'), ('inf', 'IDENT'), ('infinity', 'IDENT')]:
            with self.subTest(spelling=spelling):
                self.assertEqual(tokenize(spelling)[0].kind, kind)
        result, _, _ = self.execute('var energy: Int = 1\nvar Energy: Int64 = 1i64')
        self.assertEqual(result.environment['energy'].value, 1)
        self.assertEqual(result.environment['Energy'].value, 1)

    def test_exponent_runtime_overflow_resolve(self):
        result, diagnostics, stdout = self.execute(
            'var a: Float = 1e308\nvar x: Float = resolve mul<Float>(a,a) '
            '{ FloatOverflow { return 999.0 } }\nprint<Float>(x)')
        self.assertEqual(stdout, '999.0\n')
        self.assertEqual([d.message for d in diagnostics], ['unhandled failures: FloatOverflow, FloatUnderflow'])
        event, = result.failure_history
        self.assertEqual(event.failure_id, FailureId.FloatOverflow)
        self.assertEqual(event.status, FailureStatus.RESOLVED)
        self.assertIsNone(result.value_contract_violation)

    def test_finite_literals_include_max_min_normal_and_signed_zero(self):
        for value in [MAX, -MAX, sys.float_info.min, -sys.float_info.min, 0.0, -0.0]:
            with self.subTest(value=value):
                result, diagnostics, _ = self.execute(f'var x: Float = {literal(value)}')
                actual = result.environment['x'].value
                self.assertIs(type(actual), float)
                self.assertTrue(math.isfinite(actual))
                self.assertEqual(actual, value)
                self.assertEqual(math.copysign(1, actual), math.copysign(1, value))
                self.assertEqual(diagnostics.items, [])

    def test_nonfinite_decimal_literals_rejected_before_execution(self):
        huge = '9' * 400 + '.0'
        for expression in [huge, f'(-{huge})', f'cmp<Float>({huge},1.0)', f'thunk({huge})']:
            with self.subTest(expression=expression), self.assertRaisesRegex(TypecheckError, 'Float literal must be finite'):
                checked('sigtype D() -> Float {} var t: Thunk<D> = ' + expression if expression.startswith('thunk(') else f'print<Int>({expression})')

    def test_nan_inf_remain_identifiers_not_literals(self):
        for name in ['nan', 'inf', 'infinity', 'NaN']:
            with self.subTest(name=name), self.assertRaises(TypecheckError):
                checked(f'var x: Float = {name}')
            result, _, _ = self.execute(f'var {name}: Float = 1.0\nvar x: Float = {name}')
            self.assertEqual(result.environment['x'].value, 1.0)

    def test_custom_nonfinite_return_is_fatal_and_cannot_reach_comparison_or_resolve(self):
        source = ('sig bad() -> Float { failure { FloatOverflow, FloatUnderflow } builtin test.bad }\n'
                  'var before: Int = 7\nvar x: Float = resolve bad() '
                  '{ FloatOverflow { return 0.0 } }\nprint<Ordering>(cmp<Float>(x,1.0))')
        for value in [float('nan'), float('inf'), float('-inf')]:
            comparison = Mock()
            with self.subTest(value=value), patch.dict(BUILTINS, {'test.bad': lambda: value,
                                                                'core.float.cmp': comparison}):
                result, _, stdout = self.execute(source)
            comparison.assert_not_called()
            self.assertEqual(stdout, '')
            self.assertEqual(result.environment['before'].value, 7)
            self.assertNotIn('x', result.environment)
            self.assertEqual(result.value_contract_violation.reason, 'non_finite')
            self.assertIsNone(result.contract_violation)
            self.assertEqual(result.failure_history, ())
            self.assertEqual(result.unresolved_events, ())

    def test_normal_arithmetic_results(self):
        for operation, a, b, expected in [('add', 1.0, 2.0, 3.0), ('sub', 1.0, 2.0, -1.0),
                                         ('mul', 2.0, 3.0, 6.0), ('div', 1.0, 2.0, 0.5)]:
            with self.subTest(operation=operation):
                result, _, _ = self.execute(f'var x: Float = {operation}{"" if operation == "div" else "<Float>"}({literal(a)},{literal(b)})')
                self.assertEqual(result.environment['x'].value, expected)
                self.assertEqual(result.failure_history, ())

    def test_overflow_both_directions_stops_initialization(self):
        for operation, a, b in [('add', MAX, MAX), ('add', -MAX, -MAX),
                                 ('sub', MAX, -MAX), ('sub', -MAX, MAX),
                                 ('mul', MAX, 2.0), ('mul', -MAX, 2.0),
                                 ('div', MAX, sys.float_info.min), ('div', -MAX, sys.float_info.min)]:
            with self.subTest(operation=operation, a=a):
                context = RuntimeContext()
                frame = context.create_call('test')
                outcome = invoke_builtin(f'core.float.{operation}', [a, b], FLOAT_OVERFLOW,
                                         context, frame.call_id, return_type=TypeRef('Float'))
                self.assertIsInstance(outcome.value_result, NoValue)
                self.assertEqual(outcome.related_event_ids, (1,))
                result, _, stdout = self.execute(
                    f'var x: Float = {operation}{"" if operation == "div" else "<Float>"}({literal(a)},{literal(b)})\nprint<Int>(7)')
                self.assertNotIn('x', result.environment)
                self.assertEqual(result.missing_value_error.cause_event_id, 1)
                self.assertEqual(stdout, '')
                event, = result.failure_history
                self.assertEqual(event.failure_id, FailureId.FloatOverflow)
                self.assertEqual(event.origin, f'core.float.{operation}')
                self.assertEqual(event.status, FailureStatus.UNRESOLVED)
                self.assertEqual(result.unresolved_events, (event,))
                self.assertEqual(result.incomplete_statements[0].related_event_ids, (event.event_id,))
                self.assertIsNone(result.value_contract_violation)
                self.assertIsNone(result.contract_violation)

    def test_division_signed_zero_has_priority(self):
        for zero in [0.0, -0.0]:
            result, _, _ = self.execute(f'var x: Float = div({literal(MAX)},{literal(zero)})')
            self.assertEqual([e.failure_id for e in result.failure_history], [FailureId.DivideByZero])
            self.assertNotIn('x', result.environment)
            self.assertEqual(result.missing_value_error.cause_event_id, 1)

    def test_invalid_external_operands_are_not_numeric_overflow(self):
        for operation in ['add', 'sub', 'mul', 'div']:
            for value in [float('nan'), float('inf'), float('-inf')]:
                for operands in [(value, 1.0), (1.0, value)] if operation != 'div' else [(value, 1.0)]:
                    with self.subTest(operation=operation, operands=operands):
                        context = RuntimeContext()
                        frame = context.create_call('external')
                        with self.assertRaises(ValueContractViolation):
                            invoke_builtin(f'core.float.{operation}', list(operands), FLOAT_OVERFLOW,
                                           context, frame.call_id, return_type=TypeRef('Float'))
                        self.assertEqual(context.failure_history, ())

    def test_rounding_is_unchanged(self):
        result, _, _ = self.execute('var x: Float = add<Float>(0.1,0.2)')
        self.assertEqual(result.environment['x'].value, 0.1 + 0.2)
        self.assertNotEqual(result.environment['x'].value, 0.3)
        self.assertEqual(result.failure_history, ())

    def test_neg_and_int_conversions_have_empty_contracts(self):
        for value in [MAX, -MAX, sys.float_info.min, -0.0]:
            result, diagnostics, _ = self.execute(f'var x: Float = neg<Float>({literal(value)})')
            self.assertEqual(result.environment['x'].value, -value)
            self.assertEqual(diagnostics.items, [])
        for value in [INT_MIN, INT_MAX]:
            text = str(value) if value >= 0 else f'(-{-value})'
            result, diagnostics, _ = self.execute(f'var i: Int = {text}\nvar x: Float = i\nvar y: Float = toFloat(i)')
            self.assertEqual(diagnostics.items, [])
            for name in ['x', 'y']:
                self.assertIs(type(result.environment[name].value), float)
                self.assertTrue(math.isfinite(result.environment[name].value))
        for implementation in ['core.float.neg', 'core.int.toFloat']:
            self.assertEqual(builtin_failure_contract(EMPTY_FAILURES, implementation, direct_builtin=False), EMPTY_FAILURES)

    def test_marker_registration_is_independent_of_capabilities(self):
        program, _ = checked('')
        syms = build_symbols(program)
        self.assertNotIn('FiniteArithmetic', syms.guarantees)
        for name in ['Float', 'Int', 'Int64']:
            self.assertEqual(name in syms.typegroups['FiniteArithmetic'], name == 'Float')
            self.assertEqual(name in syms.typegroups['BoundedArithmetic'], name == 'Int')
        for operation, guarantee in [('add', 'Addable'), ('sub', 'Subtractable'), ('mul', 'Multipliable')]:
            with self.assertRaisesRegex(TypecheckError, 'does not guarantee ' + guarantee):
                checked('register FiniteArithmetic { Int64 }\n' + f'var x: Int64 = {operation}<Int64>(1i64,2i64)')

    def test_direct_alias_does_not_inherit_implementation_contract(self):
        for operation, a, b in [('add', MAX, MAX), ('sub', MAX, -MAX),
                                 ('mul', MAX, 2.0), ('div', MAX, sys.float_info.min)]:
            for declaration in ['', 'failure { FloatOverflow, FloatUnderflow }']:
                result, _, _ = self.execute(
                    f'sig alias(Float,Float) -> Float {{ {declaration} builtin core.float.{operation} }}\n'
                    f'var x: Float = alias({literal(a)},{literal(b)})')
                if declaration:
                    self.assertIsNone(result.contract_violation)
                    self.assertEqual(result.failure_history[0].failure_id, FailureId.FloatOverflow)
                else:
                    self.assertEqual(result.contract_violation.failure_id, FailureId.FloatOverflow)
                    self.assertEqual(result.failure_history, ())

    def test_nested_generic_thunk_overflow_keeps_concrete_frame_contracts(self):
        source = (
            'sig inner<U>(U,U) -> U { require U guarantees Addable '
            'failure { IntegerOverflow when U in BoundedArithmetic } '
            'failure { StringOverflow when U in BoundedString, FloatOverflow when U in FiniteArithmetic, FloatUnderflow when U in FiniteArithmetic } }\n'
            'func inner(a: U,b: U) { return resolve add<U>(a,b) { FloatOverflow { return a } } }\n'
            'sig outer<T>(T,T) -> T { require T guarantees Addable '
            'failure { IntegerOverflow when T in BoundedArithmetic } '
            'failure { StringOverflow when T in BoundedString, FloatOverflow when T in FiniteArithmetic, FloatUnderflow when T in FiniteArithmetic } }\n'
            'func outer(a: T,b: T) { return inner<T>(a,b) }\n'
            f'var x: Float = outer<Float>({literal(MAX)},{literal(MAX)})\n'
            'print<Float>(x)')
        result, diagnostics, stdout = self.execute(source)
        self.assertEqual([d.message for d in diagnostics], ['unhandled failures: FloatOverflow, FloatUnderflow'])
        self.assertEqual(stdout, f'{MAX}\n')
        self.assertIsNone(result.contract_violation)
        self.assertEqual(result.failure_history[0].status, FailureStatus.RESOLVED)
        for frame in result.call_frames.values():
            if frame.function_name in ['inner', 'outer']:
                self.assertEqual(frame.declared_failure_contract, FLOAT_OVERFLOW)

    def test_generic_body_requires_both_symbolic_clauses(self):
        for clause, missing in [
                ('failure { IntegerOverflow when T in BoundedArithmetic }', 'FloatOverflow'),
                ('failure { FloatOverflow when T in FiniteArithmetic, FloatUnderflow when T in FiniteArithmetic }', 'IntegerOverflow')]:
            with self.assertRaisesRegex(TypecheckError, 'undeclared failures: ' + missing):
                checked(f'sig f<T>(T,T) -> T {{ require T guarantees Addable {clause} }}\n'
                        'func f(a: T,b: T) { return add<T>(a,b) }')

    def test_resolve_and_repeated_thunk_force_recover_overflow(self):
        for operation, a, b in [('add', MAX, MAX), ('sub', MAX, -MAX),
                                 ('mul', MAX, 2.0), ('div', MAX, sys.float_info.min)]:
            contract = 'FloatOverflow, FloatUnderflow, DivideByZero' if operation == 'div' else 'FloatOverflow, FloatUnderflow'
            expression = f'{operation}{"" if operation == "div" else "<Float>"}({literal(a)},{literal(b)})'
            for delayed in [False, True]:
                prefix = f'sigtype D() -> Float {{ failure {{ {contract} }} }} var t: Thunk<D> = thunk({expression})\n' if delayed else ''
                expr = 'force(t)' if delayed else expression
                result, _, stdout = self.execute(prefix + f'var x: Float = resolve {expr} '
                    '{ FloatOverflow { return 0.0 } }\nprint<Float>(x)\n' + f'var y: Float = {expr}')
                self.assertEqual(stdout, '0.0\n')
                self.assertEqual([e.status for e in result.failure_history],
                                 [FailureStatus.RESOLVED, FailureStatus.UNRESOLVED])
                self.assertNotIn('y', result.environment)
                self.assertEqual(result.missing_value_error.cause_event_id, 2)
                if delayed:
                    expected = frozenset(FailureId(name.strip()) for name in contract.split(','))
                    self.assertEqual(result.environment['t'].value.potential_failure_contract, expected)


if __name__ == '__main__':
    unittest.main()
