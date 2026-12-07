import itertools
import sys
import unittest
from unittest.mock import Mock, patch

from test_failure_contract import checked, output
from ginger.ast import TypeRef
from ginger.builtin import BUILTINS, project_comparison
from ginger.eval import eval_program
from ginger.errors import TypecheckError
from ginger.core.failure_spec import EMPTY_FAILURES, FailureId
from ginger.runtime.failures import RaisedFailure
from ginger.typecheck import compatible


ORD_RETURNS = {'cmp': 'Ordering', 'balance': 'Ordering', 'slope': 'Slope',
           'lt': 'Bool', 'gt': 'Bool'}

RETURNS = {**ORD_RETURNS, 'eq': 'Bool'}


class ComparisonApiTests(unittest.TestCase):
    def evaluate(self, source):
        program, diagnostics = checked(source)
        return eval_program(program)

    def matrix(self, literals):
        for (a, av), (b, bv) in itertools.product(literals, repeat=2):
            with self.subTest(a=a, b=b):
                a = f'({a})' if a.startswith('-') else a
                b = f'({b})' if b.startswith('-') else b
                typ = 'Int64' if 'i64' in a else 'Float' if isinstance(av, float) else 'Int'
                source = '\n'.join(f'var {name}Result: {ret} = {name}<{typ}>({a},{b})'
                                   for name, ret in RETURNS.items())
                result = self.evaluate(source + f'\nvar reverse: Bool = lt<{typ}>({b},{a})')
                values = {name: result.environment[name + 'Result'].value for name in RETURNS}
                tag = 'Left' if av > bv else 'Flat' if av == bv else 'Right'
                self.assertEqual(values['cmp'], ('Ordering', tag))
                self.assertEqual(values['balance'], values['cmp'])
                self.assertEqual(values['slope'], ('Slope', {'Left': 'Falling', 'Flat': 'Flat', 'Right': 'Rising'}[tag]))
                self.assertEqual((values['eq'], values['lt'], values['gt']), (av == bv, av < bv, av > bv))
                self.assertEqual(sum((values['eq'], values['lt'], values['gt'])), 1)
                self.assertEqual(values['gt'], result.environment['reverse'].value)
                self.assertEqual(result.failure_history, ())
                self.assertIsNone(result.value_contract_violation)
                for frame in result.call_frames.values():
                    self.assertEqual(frame.declared_failure_contract, EMPTY_FAILURES)

    def test_basic_and_swap(self):
        self.matrix([('1', 1), ('2', 2)])

    def test_int_boundaries(self):
        self.matrix([(str(v), v) for v in [-9007199254740991, -2, -1, 0, 1, 2, 9007199254740991]])

    def test_int64_boundaries(self):
        self.matrix([(f'{v}i64', v) for v in [-9223372036854775807, -2, -1, 0, 1, 2, 9223372036854775807]])

    def test_float_extremes_and_signed_zero(self):
        self.matrix([(str(v), v) for v in [-sys.float_info.max, -2.0, -1.0, -5e-324, -0.0, 0.0, 5e-324, 1.0, 2.0, sys.float_info.max]])

    def test_widening_matches_cmp(self):
        for name, ret in RETURNS.items():
            self.evaluate(f'var x: {ret} = {name}<Float>(1,2.0)')
            self.evaluate(f'var x: {ret} = {name}<Int64>(1,2i64)')
            for args in ['1i64,2.0', 'eq<Int>(1,1),1']:
                with self.subTest(name=name, args=args), self.assertRaises(TypecheckError):
                    checked(f'var x: {ret} = {name}<Float>({args})')

    def test_nominal_types(self):
        for source, target in [('Ordering', 'Slope'), ('Slope', 'Ordering')]:
            self.assertFalse(compatible(TypeRef(source), TypeRef(target)))
            call = 'slope' if source == 'Slope' else 'balance'
            with self.assertRaises(TypecheckError):
                checked(f'var x: {target} = {call}<Int>(1,1)')

    def test_generic_dispatch(self):
        for name, ret in RETURNS.items():
            guarantee = 'Equatable' if name == 'eq' else 'Ord'
            prefix = (f'sig relay<T>(T,T) -> {ret} {{ require T guarantees {guarantee} }}\n'
                      f'func relay(a: T,b: T) {{ return {name}<T>(a,b) }}\n')
            for args in ['1,2', '2,2', '2,1', '1i64,2i64', '2i64,2i64', '2i64,1i64',
                         '1.0,2.0', '2.0,2.0', '2.0,1.0']:
                typ = "Int64" if "i64" in args else "Float" if "." in args else "Int"
                direct = self.evaluate(f'var x: {ret} = {name}<{typ}>({args})')
                generic = self.evaluate(prefix + f'var x: {ret} = relay<{typ}>({args})')
                self.assertEqual(generic.environment['x'].value, direct.environment['x'].value)

    def test_custom_cmp_with_explicit_parent_impl(self):
        prefix = ('type Box\nimpl Box guarantees Equatable { eq = builtin test.equal }\n'
                  'impl Box guarantees Ord { cmp = builtin test.compare }\n'
                  'sig make() -> Box { builtin test.make }\n')
        for name, ret in ORD_RETURNS.items():
            for generic, tag in itertools.product([False, True], ['Left', 'Flat', 'Right']):
                relay = (f'sig relay<T>(T,T) -> {ret} {{ require T guarantees Ord }}\n'
                         f'func relay(a: T,b: T) {{ return {name}<T>(a,b) }}\n') if generic else ''
                impl = Mock(return_value=('Ordering', tag))
                with patch.dict(BUILTINS, {
                    'test.make': lambda: object(),
                    'test.compare': impl,
                    'test.equal': lambda a, b: a is b,
                }):
                    result = self.evaluate(prefix + relay + f'var x: {ret} = {"relay" if generic else name}<Box>(make(),make())')
                impl.assert_called_once()
                self.assertEqual(result.environment['x'].value,
                                 {'cmp': ('Ordering', tag), 'balance': ('Ordering', tag),
                                  'slope': ('Slope', {'Left': 'Falling', 'Flat': 'Flat', 'Right': 'Rising'}[tag]),
                                  'gt': tag == 'Left', 'lt': tag == 'Right'}[name])
                if name != 'cmp':
                    self.assertFalse(any(f.function_name == 'cmp' for f in result.call_frames.values()))

    def test_invalid_canonical_result_is_validated_before_projection(self):
        for name, ret in ORD_RETURNS.items():
            with patch.dict(BUILTINS, {'core.int.cmp': lambda a, b: ('Slope', 'Flat')}):
                result = self.evaluate(f'var x: {ret} = {name}<Int>(1,1)')
            self.assertEqual(result.value_contract_violation.expected_type, TypeRef('Ordering'))
            self.assertEqual(result.failure_history, ())
            self.assertNotIn('x', result.environment)

    def test_invalid_operands_remain_fatal(self):
        for name, ret in RETURNS.items():
            for typ, bad, literal in [('Int', True, '1'), ('Int64', True, '1i64'),
                                      ('Float', float('nan'), '1.0'),
                                      ('Float', float('inf'), '1.0'),
                                      ('Float', float('-inf'), '1.0')]:
                impl = Mock()
                with patch.dict(BUILTINS, {'test.bad': lambda: bad, 'core.int.cmp': impl, 'core.float.cmp': impl}):
                    result = self.evaluate(f'sig bad() -> {typ} {{ builtin test.bad }}\nvar x: {ret} = {name}<{typ}>(bad(),{literal})')
                impl.assert_not_called()
                self.assertIsNotNone(result.value_contract_violation)
                self.assertEqual(result.failure_history, ())

    def test_argument_failure_skips_cmp_and_projection_and_resolves(self):
        for name in ('eq', 'lt'):
            cmp = Mock()
            with patch.dict(BUILTINS, {'core.float.cmp': cmp, 'core.float.eq': cmp}), patch(
                    'ginger.runtime.builtin_bridge.project_comparison', wraps=project_comparison) as projection:
                result = self.evaluate(f'var x: Bool = {name}<Float>(div(1.0,0.0),1.0)\n'
                                       'resolve x { DivideByZero { x = eq<Int>(1,1) } }')
            cmp.assert_not_called()
            projection.assert_not_called()
            self.assertEqual(len(result.failure_history), 1)
            self.assertEqual(result.failure_history[0].failure_id, FailureId.DivideByZero)
            self.assertEqual(result.unresolved_events, ())
            self.assertIsNone(result.contract_violation)

    def test_cmp_failure_never_projects_or_creates_bool(self):
        for name in ('eq', 'lt'):
            for literal, builtin in [('1', 'core.int.cmp'), ('1i64', 'core.int.cmp'),
                                     ('1.0', 'core.float.cmp')]:
                typ = "Int64" if "i64" in literal else "Float" if "." in literal else "Int"
                if name == 'eq':
                    builtin = builtin.replace('.cmp', '.eq')
                cmp = Mock(side_effect=RaisedFailure(FailureId.IOErr))
                with patch.dict(BUILTINS, {builtin: cmp}), patch(
                        'ginger.runtime.builtin_bridge.project_comparison', wraps=project_comparison) as projection:
                    result = self.evaluate(f'var x: Bool = {name}<{typ}>({literal},{literal})')
                cmp.assert_called_once()
                projection.assert_not_called()
                self.assertIsNotNone(result.contract_violation)
                self.assertEqual(result.contract_violation.origin, builtin)
                self.assertEqual(result.failure_history, ())
                self.assertNotIn('x', result.environment)

    def test_projected_bool_return_is_validated(self):
        for name in ('lt', 'gt'):
            with patch('ginger.runtime.builtin_bridge.project_comparison', return_value=1):
                result = self.evaluate(f'var x: Bool = {name}<Int>(1,1)')
            self.assertEqual(result.value_contract_violation.expected_type, TypeRef('Bool'))
            self.assertNotIn('x', result.environment)
            self.assertEqual(result.failure_history, ())

    def test_custom_slope_return_and_print(self):
        for value in [('Slope', 'Rising'), ('Slope', 'Flat'), ('Slope', 'Falling'), ('Ordering', 'Flat'), 'Flat', None]:
            with patch.dict(BUILTINS, {'test.slope': lambda: value}):
                result = self.evaluate('sig make() -> Slope { builtin test.slope }\nvar x: Slope = make()')
            if type(value) is tuple and value[0] == 'Slope':
                self.assertEqual(result.environment['x'].value, value)
            else:
                self.assertIsNotNone(result.value_contract_violation)
                self.assertNotIn('x', result.environment)
                self.assertEqual(result.failure_history, ())
        program, _ = checked('print<Slope>(slope<Int>(1,2))\nprint<Slope>(slope<Int>(1,1))\nprint<Slope>(slope<Int>(2,1))')
        self.assertEqual(output(program), 'Rising\nFlat\nFalling\n')

    def test_string_scalar_equality(self):
        limit = '😀' * 65535
        for a, b, expected in [
            ('Hello', 'Hello', True), ('A', 'B', False), ('Hello', 'hello', False),
            ('日本語', '日本語', True), ('が', 'か\u3099', False),
            ('😀', '😀', True), ('😀', '😃', False), ('👩‍💻', '👩‍💻', True),
            ('', '', True), ('', 'A', False), (limit, limit, True),
        ]:
            with self.subTest(length=len(a), prefix=a[:5], other=b[:5]):
                result = self.evaluate(f'var x: Bool = eq<String>("{a}","{b}")')
                self.assertIs(result.environment['x'].value, expected)
                self.assertEqual(result.failure_history, ())

    def test_string_and_bool_capability_limits(self):
        with self.assertRaises(TypecheckError):
            checked('var x: Bool = eq<String>("1",1)')
        with self.assertRaisesRegex(TypecheckError, 'Equatable'):
            checked('var x: Bool = eq<Bool>(eq<Int>(1,1),eq<Int>(1,1))')
        for name, ret in ORD_RETURNS.items():
            with self.subTest(name=name), self.assertRaisesRegex(TypecheckError, 'Ord'):
                checked(f'var x: {ret} = {name}<String>("a","b")')

    @patch.dict(BUILTINS, {"test.make": object, "test.compare": Mock()})
    def test_independent_custom_guarantees(self):
        box = 'type Box\nsig make() -> Box { builtin test.make }\n'
        equality = 'impl Box guarantees Equatable { eq = builtin test.equal }\n'
        order = 'impl Box guarantees Ord { cmp = builtin test.compare }\n'
        relay = ('sig same<T>(T,T) -> Bool { require T guarantees Equatable }\n'
                 'func same(a: T,b: T) { return eq<T>(a,b) }\n')
        for name in ('eq', 'same'):
            call = f'var x: Bool = {name}<Box>(make(),make())'
            with self.assertRaisesRegex(TypecheckError, 'Equatable'):
                checked(box + order + relay + call)
            with self.assertRaisesRegex(TypecheckError, 'Equatable'):
                checked(box + order + relay.replace('guarantees Equatable', 'guarantees Ord'))
            for extra in ('', order):
                compare = Mock(return_value=('Ordering', 'Flat'))
                equal = Mock(return_value=False)
                with patch.dict(BUILTINS, {'test.make': object, 'test.equal': equal, 'test.compare': compare}):
                    result = self.evaluate(box + equality + extra + relay + call)
                    self.assertIs(result.environment['x'].value, False)
                    equal.assert_called_once()
                    compare.assert_not_called()
                    if extra:
                        result = self.evaluate(box + equality + order + 'var x: Ordering = cmp<Box>(make(),make())')
                        self.assertEqual(result.environment['x'].value, ('Ordering', 'Flat'))
                        compare.assert_called_once()
                        equal.assert_called_once()

    def test_equality_validates_direct_bool_result(self):
        with patch.dict(BUILTINS, {'core.string.eq': lambda a, b: 1}):
            result = self.evaluate('var x: Bool = eq<String>("a","a")')
        self.assertEqual(result.value_contract_violation.expected_type, TypeRef('Bool'))
        self.assertNotIn('x', result.environment)
