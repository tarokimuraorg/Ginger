import itertools
import json
import tempfile
from contextlib import contextmanager
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

from test_failure_contract import checked, output
from ginger.core.catalog_loader import load_core_catalog_json
from ginger.ast import Program, SigDecl, TypeRef
from ginger.builtin import BUILTINS, MANAGED_FAILURES, project_comparison
from ginger.eval import eval_program
from ginger.errors import TypecheckError
from ginger.core.failure_spec import EMPTY_FAILURES, FailureId
from ginger.runtime.failures import RaisedFailure
from ginger.symbols_builder import build_symbols
from ginger.typecheck import compatible


ORD_RETURNS = {'cmp': 'Ordering', 'balance': 'Ordering', 'slope': 'Slope',
           'lt': 'Bool', 'gt': 'Bool'}

RETURNS = {**ORD_RETURNS, 'eq': 'Bool'}


@contextmanager
def signature_failure(failure, name="cmp"):
    catalog = Path(__file__).resolve().parents[1] / 'ginger/catalog/ordering.json'
    ordering = json.loads(catalog.read_text())
    next(sig for sig in ordering['sigs'] if sig['name'] == name)['failures'] = [failure]
    with tempfile.TemporaryDirectory() as directory:
        copy = Path(directory) / catalog.name
        copy.write_text(json.dumps(ordering))
        with patch('ginger.core.prelude.load_core_catalog_json',
                   side_effect=lambda path: load_core_catalog_json(copy if path == catalog else path)):
            yield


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
        prefix = ('type Box\nimpl Box guarantees Equatable { eq = builtin core.ord.eq }\n'
                  'impl Box guarantees Ord { cmp = builtin test.compare }\n'
                  'sig make() -> Box { builtin test.make }\n')
        for name, ret in RETURNS.items():
            for generic, tag in itertools.product([False, True], ['Left', 'Flat', 'Right']):
                relay = (f'sig relay<T>(T,T) -> {ret} {{ require T guarantees Ord }}\n'
                         f'func relay(a: T,b: T) {{ return {name}<T>(a,b) }}\n') if generic else ''
                impl = Mock(return_value=('Ordering', tag))
                with patch.dict(BUILTINS, {
                    'test.make': lambda: object(),
                    'test.compare': impl,
                }):
                    result = self.evaluate(prefix + relay + f'var x: {ret} = {"relay" if generic else name}<Box>(make(),make())')
                impl.assert_called_once()
                self.assertEqual(result.environment['x'].value,
                                 {'cmp': ('Ordering', tag), 'balance': ('Ordering', tag),
                                  'slope': ('Slope', {'Left': 'Falling', 'Flat': 'Flat', 'Right': 'Rising'}[tag]),
                                  'eq': tag == 'Flat', 'gt': tag == 'Left', 'lt': tag == 'Right'}[name])
                if name != 'cmp':
                    self.assertFalse(any(f.function_name == 'cmp' for f in result.call_frames.values()))

    def test_invalid_canonical_result_is_validated_before_projection(self):
        for name, ret in RETURNS.items():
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
                result = self.evaluate(f'var x: Bool = resolve {name}<Float>(div(1.0,0.0),1.0) '
                                       '{ DivideByZero { return eq<String>("a","a") } }')
            cmp.assert_not_called()
            projection.assert_not_called()
            self.assertEqual(len(result.failure_history), 1)
            self.assertEqual(result.failure_history[0].failure_id, FailureId.DivideByZero)
            self.assertEqual(result.unresolved_events, result.failure_history)
            self.assertEqual(result.missing_value_error.cause_event_id, 1)
            self.assertNotIn('x', result.environment)
            self.assertIsNone(result.contract_violation)

    def test_cmp_failure_never_projects_or_creates_bool(self):
        for name in ('eq', 'lt'):
            for literal, builtin in [('1', 'core.int.cmp'), ('1i64', 'core.int.cmp'),
                                     ('1.0', 'core.float.cmp')]:
                typ = "Int64" if "i64" in literal else "Float" if "." in literal else "Int"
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
        for name in ('eq', 'lt', 'gt'):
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
            equal = Mock(return_value=False)
            with patch.dict(BUILTINS, {'test.equal': equal}):
                with self.assertRaisesRegex(TypecheckError, 'must use core.ord.eq'):
                    checked(box + equality + order + relay + call)
                result = self.evaluate(box + equality + relay + call)
                self.assertIs(result.environment['x'].value, False)
                equal.assert_called_once()

    def test_equatable_generic_validates_custom_ordering(self):
        source = ('type Box\nsig make() -> Box { builtin test.make }\n'
                  'impl Box guarantees Equatable { eq = builtin core.ord.eq }\n'
                  'impl Box guarantees Ord { cmp = builtin test.compare }\n'
                  'sig same<T>(T,T) -> Bool { require T guarantees Equatable }\n'
                  'func same(a: T,b: T) { return eq<T>(a,b) }\n'
                  'var x: Bool = same<Box>(make(),make())')
        for tag in ('Left', 'Flat', 'Right', 'Invalid'):
            compare = Mock(return_value=('Ordering', tag))
            with patch.dict(BUILTINS, {'test.make': object, 'test.compare': compare}):
                result = self.evaluate(source)
            compare.assert_called_once()
            if tag == 'Invalid':
                self.assertEqual(result.value_contract_violation.expected_type, TypeRef('Ordering'))
                self.assertNotIn('x', result.environment)
            else:
                self.assertIs(result.environment['x'].value, tag == 'Flat')

    def test_derived_eq_requires_ord(self):
        with self.assertRaisesRegex(TypecheckError, 'core.ord.eq'):
            checked('type Box\nimpl Box guarantees Equatable { eq = builtin core.ord.eq }')

    def test_derived_eq_reserved_in_direct_sig(self):
        builtin = 'core.ord.eq'
        sig = SigDecl(name='alias', params=[], ret=TypeRef('Bool'), requires=[], builtin=builtin)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'alias.json'
            path.write_text(json.dumps({'sigs': [
                {'name': 'alias', 'ret': {'ref': 'Bool'}, 'builtin': builtin}
            ]}))
            catalog = load_core_catalog_json(path)

        for route, items in [('AST', [sig]), ('catalog', catalog)]:
            for registered in (False, True):
                with self.subTest(route=route, registered=registered), patch.dict(BUILTINS):
                    if registered:
                        BUILTINS[builtin] = lambda: True
                    else:
                        BUILTINS.pop(builtin, None)
                    with self.assertRaisesRegex(TypecheckError, r'core\.ord\.eq'):
                        build_symbols(Program(items))

    @patch.dict(BUILTINS, {'core.ord.eq': lambda: True})
    def test_derived_eq_rejected_for_other_impl_methods(self):
        box = 'type Box\nimpl Box guarantees Equatable { eq = builtin core.ord.eq }\n'
        with self.assertRaisesRegex(TypecheckError, 'Ord.cmp'):
            checked(box + 'impl Box guarantees Ord { cmp = builtin core.ord.eq }')
        with self.assertRaisesRegex(TypecheckError, 'unknown method'):
            checked('type Box\nimpl Box guarantees Equatable { other = builtin core.ord.eq }')

    def test_conditional_signature_and_selected_implementation(self):
        condition = {'failure': 'IOErr', 'when': {'typevar': 'T', 'in': 'BoundedArithmetic'}}
        for name, ret in RETURNS.items():
            candidates = [('Float', '1.0,2.0', 'core.float.cmp'), ('Int', '1,2', 'core.int.cmp')]
            if name == 'eq':
                candidates.append(('String', '"a","b"', 'core.string.eq'))
            for typ, args, builtin in candidates:
                for managed in (False, True):
                    failures = frozenset({FailureId.IOErr}) if managed else EMPTY_FAILURES
                    source = (f'sig f() -> {ret} {{}} func f() {{ return {name}<{typ}>({args}) }} '
                              f'var x: {ret} = f()')
                    with self.subTest(name=name, typ=typ, managed=managed), signature_failure(
                            condition, name), patch.dict(MANAGED_FAILURES, {builtin: failures}):
                        if typ == 'Int' or managed:
                            with self.assertRaisesRegex(TypecheckError, 'undeclared failures: IOErr'):
                                checked(source)
                            with patch.dict(BUILTINS, {builtin: Mock(side_effect=RaisedFailure(FailureId.IOErr))}):
                                result = self.evaluate(source.replace('{}', '{ failure { IOErr } }'))
                            self.assertIsNone(result.contract_violation)
                            self.assertEqual([e.failure_id for e in result.failure_history], [FailureId.IOErr])
                        else:
                            checked(source)

    def test_generic_implementation_collision(self):
        condition = {'failure': 'IOErr', 'when': {'typevar': 'T', 'in': 'BoundedArithmetic'}}
        for bound in ('Ord', 'Equatable'):
            source = ('typegroup Candidates { Int, Float } '
                      f'sig same<U>(U,U) -> Bool {{ require U guarantees {bound} require U in Candidates '
                      'failure { IOErr when U in BoundedArithmetic } } '
                      'func same(a: U,b: U) { return eq<U>(a,b) } ')
            for typ in ('int', 'float'):
                with self.subTest(bound=bound, typ=typ), signature_failure(condition, 'eq'), patch.dict(
                        MANAGED_FAILURES, {f'core.{typ}.cmp': frozenset({FailureId.IOErr})}):
                    if typ == 'int':
                        checked(source)
                        continue
                    with self.assertRaisesRegex(TypecheckError, 'IOErr'):
                        checked(source)
                    source = source.replace('IOErr when U in BoundedArithmetic', 'IOErr')
                    with patch.dict(BUILTINS, {'core.float.cmp': Mock(side_effect=RaisedFailure(FailureId.IOErr))}):
                        recovered = source.replace('return eq<U>(a,b)', 'return resolve eq<U>(a,b) { IOErr { return eq<String>("a","a") } }')
                        result = self.evaluate(recovered + 'sigtype Saved() -> Bool { failure { IOErr } } '
                                               'let t: Thunk<Saved> = thunk(same<Float>(1.0,2.0)) '
                                               'var x: Bool = force(t) ')
                    self.assertIsNone(result.contract_violation)
                    self.assertEqual([e.failure_id for e in result.failure_history], [FailureId.IOErr])
                    self.assertEqual(result.unresolved_events, ())
                    self.assertIs(result.environment['x'].value, True)

    def test_thunk_retains_selected_comparison_failure(self):
        condition = {'failure': 'IOErr', 'when': {'typevar': 'T', 'in': 'BoundedArithmetic'}}
        source = ('sigtype Saved() -> Bool {} '
                  'let t: Thunk<Saved> = thunk(eq<Float>(1.0,2.0))')
        with signature_failure(condition, 'eq'), patch.dict(
                MANAGED_FAILURES, {'core.float.cmp': frozenset({FailureId.IOErr})}):
            with self.assertRaisesRegex(TypecheckError, "Thunk expression exceeds failure contract 'Saved'"):
                checked(source)
            checked(source.replace('{}', '{ failure { IOErr } }'))

    def test_cmp_signature_under_compound_requirements(self):
        condition = {'failure': 'IOErr', 'when': {'typevar': 'T', 'in': 'BoundedArithmetic'}}
        groups = 'typegroup Numbers { Int, Float } typegroup Floats { Float } typegroup Integers { Int } '
        cases = [
            ('Floats', '', True), ('Numbers require U in Floats', '', True),
            ('Integers', '', False), ('Numbers', '', False), ('Numbers', 'IOErr', True),
            ('Numbers', 'IOErr when U in Integers', True), ('Numbers', 'IOErr when U in Floats', False),
        ]
        with signature_failure(condition):
            for name, ret in RETURNS.items():
                for group, failure, accepted in cases:
                    source = (groups + f'sig f<U>(U,U) -> {ret} {{ require U guarantees Ord require U in {group} '
                              + (f'failure {{ {failure} }}' if failure else '')
                              + f' }} func f(a: U,b: U) {{ return {name}<U>(a,b) }}')
                    with self.subTest(name=name, group=group, failure=failure):
                        if accepted:
                            checked(source)
                        else:
                            with self.assertRaisesRegex(TypecheckError, 'IOErr'):
                                checked(source)

    def test_direct_cmp_unconditional_effect_is_covered_by_all_reachable_types(self):
        """Issue #106: caller-side conditional can cover a callee-wide failure."""
        groups = ("typegroup OnlyInt { Int } typegroup OnlyFloat { Float } "
                  "typegroup Numbers { Int, Float } ")
        for restricted, clauses, accepted in (
            ("OnlyInt", "IOErr when U in OnlyInt", True),
            ("Numbers", "IOErr when U in OnlyInt", False),
            ("Numbers", "IOErr when U in OnlyInt, IOErr when U in OnlyFloat", True),
            ("Numbers", "IOErr when U in Numbers", True),
            ("OnlyInt", "IOErr when U in OnlyFloat", False),
        ):
            source = (
                groups
                + f"sig f<U>(U,U) -> Ordering {{ require U guarantees Ord "
                  f"require U in {restricted} failure {{ {clauses} }} }} "
                  "func f(a: U,b: U) { return cmp<U>(a,b) }")
            with self.subTest(restricted=restricted, clauses=clauses), signature_failure("IOErr"):
                if accepted:
                    checked(source)
                else:
                    with self.assertRaisesRegex(TypecheckError, "IOErr"):
                        checked(source)

        # A condition on a different, unconstrained variable cannot be used
        # to discharge the failure even when U itself is restricted to Int.
        source = (groups
                  + "sig f<U,V>(U,U) -> Ordering { require U guarantees Ord "
                    "require U in OnlyInt require V in Numbers "
                    "failure { IOErr when V in OnlyInt } } "
                    "func f(a: U,b: U) { return cmp<U>(a,b) }")
        with signature_failure("IOErr"), self.assertRaisesRegex(TypecheckError, "IOErr"):
            checked(source)

    def test_structural_box_condition_respects_inner_variable_bounds(self):
        """Issue #107: a group of Box<Int> cannot match Box<U> when U is Float."""
        source = (
            "type Box<T>\n typegroup Boxes { Box<Int> } "
            "typegroup Floats { Float } typegroup Integers { Int } "
            "sig inner<T>() -> Int { failure { IOErr when T in Boxes } } "
            "func inner() { return 1 } "
            "sig outer<U>() -> Int { require U in Floats } "
            "func outer() { return inner<Box<U>>() } "
            "let x: Int = outer<Float>()")
        checked(source)
        # The opposite bound does allow the condition; it cannot be erased.
        requiring = source.replace("require U in Floats", "require U in Integers")
        with self.assertRaisesRegex(TypecheckError, "IOErr"):
            checked(requiring.replace("outer<Float>()", "outer<Int>()"))
        checked(requiring.replace("outer<Float>()", "outer<Int>()")
                .replace("sig outer<U>() -> Int { require U in Integers }",
                         "sig outer<U>() -> Int { require U in Integers "
                         "failure { IOErr } }"))

        # Nested constructors are matched structurally; text prefix matching
        # would miss an impossible constraint or conflate Box<Int> with Box<Float>.
        nested = source.replace("typegroup Boxes { Box<Int> }",
                                "typegroup Boxes { Box<Box<Int>> }")
        nested = nested.replace("Box<U>>()", "Box<Box<U>>>()")
        checked(nested)

    def test_structural_failure_selects_only_matching_inner_type_candidates(self):
        """Issue #107: Box<U> effects are conditional on the eligible U values."""
        prefix = (
            "type Box<T>\n"
            "typegroup Boxes { Box<Int> } "
            "typegroup Candidates { Int, Float } "
            "typegroup OnlyInt { Int } typegroup OnlyFloat { Float } "
            "sig inner<T>() -> Int { failure { IOErr when T in Boxes } } "
            "func inner() { return 1 } "
        )
        function = (
            "sig outer<U>() -> Int { require U in Candidates "
            "failure { IOErr when U in OnlyInt } } "
            "func outer() { return inner<Box<U>>() } "
        )
        checked(prefix + function + "let x: Int = outer<Int>() "
                "let y: Int = outer<Float>()")

        # A condition on Float cannot cover the Box<Int> candidate.
        with self.assertRaisesRegex(TypecheckError, "IOErr"):
            checked(prefix + function.replace(
                "IOErr when U in OnlyInt", "IOErr when U in OnlyFloat"))

        # The public failure-clause grammar only permits a variable subject.
        # Internal catalogs can express a structural TypeRef; validate that
        # contract path directly rather than inventing unsupported syntax.
        from ginger.core.failure_contract import (
            CandidateFailure, ConditionalFailure, FailureContract, uncovered_contract)
        subject = TypeRef("Box", (TypeRef("U", declared_variable=True),))
        inferred = FailureContract(conditional=frozenset({
            CandidateFailure(FailureId.IOErr, "U", "Int")}))
        declaration = FailureContract(conditional=frozenset({
            ConditionalFailure(FailureId.IOErr, subject, "Boxes")}))
        self.assertEqual(
            uncovered_contract(inferred, declaration,
                               {"Boxes": {("Box", ("Int",))}}),
            FailureContract())
        self.assertEqual(
            uncovered_contract(
                FailureContract(conditional=frozenset({
                    CandidateFailure(FailureId.IOErr, "U", "Float")})),
                declaration, {"Boxes": {("Box", ("Int",))}}).potential_failures(),
            {FailureId.IOErr})

        # Without a failure declaration, the Int candidate remains reachable.
        with self.assertRaisesRegex(TypecheckError, "IOErr"):
            checked(prefix + function.replace(
                "failure { IOErr when U in OnlyInt }", ""))

    def test_nested_thunk_subject_preserves_reachable_failure(self):
        """Codex P2: matching a nested opaque Thunk must not erase IOErr."""
        source = (
            "type Box<A,B>\n"
            "sigtype Saved() -> Int { failure { Never } }\n"
            "typegroup Boxes { Box<Int, Thunk<Saved>> } "
            "typegroup OnlyInt { Int } typegroup OnlyFloat { Float } "
            "sig inner<T>() -> Int { failure { IOErr when T in Boxes } } "
            "func inner() { return 1 } "
            "sig outer<U>() -> Int { require U in OnlyInt } "
            "func outer() { return inner<Box<U, Thunk<Saved>>>() } "
            "let x: Int = outer<Int>()"
        )
        # This was silently accepted before, then could violate outer's
        # failure contract at runtime when the inner IOErr was triggered.
        with self.assertRaisesRegex(TypecheckError, "IOErr"):
            checked(source)

        # Declaring the reachable failure is sufficient.
        declared = source.replace(
            "require U in OnlyInt }",
            "require U in OnlyInt failure { IOErr } }")
        checked(declared)

        # A genuinely disjoint U bound is still proven unreachable.
        disjoint = source.replace("require U in OnlyInt", "require U in OnlyFloat")
        checked(disjoint.replace("outer<Int>()", "outer<Float>()"))

        # Opaque identity is nominal: different SigType names cannot match.
        distinct = source.replace(
            "typegroup Boxes { Box<Int, Thunk<Saved>> }",
            "sigtype Other() -> Float { failure { Never } }\n"
            "typegroup Boxes { Box<Int, Thunk<Other>> }")
        checked(distinct)

    def test_opaque_identity_survives_multiple_structural_levels(self):
        """A nested Thunk at any depth must retain a reachable condition."""
        source = (
            "type Box<A,B>\n"
            "type Wrapper<T>\n"
            "sigtype Saved() -> Int { failure { Never } }\n"
            "typegroup Boxes { Wrapper<Box<Int, Thunk<Saved>>> } "
            "typegroup OnlyInt { Int } typegroup OnlyFloat { Float } "
            "sig inner<T>() -> Int { failure { IOErr when T in Boxes } } "
            "func inner() { return 1 } "
            "sig outer<U>() -> Int { require U in OnlyInt } "
            "func outer() { return inner<Wrapper<Box<U, Thunk<Saved>>>>() } "
            "let x: Int = outer<Int>()"
        )
        with self.assertRaisesRegex(TypecheckError, "IOErr"):
            checked(source)
        checked(source.replace("require U in OnlyInt }",
                               "require U in OnlyInt failure { IOErr } }"))
        disjoint = source.replace("require U in OnlyInt", "require U in OnlyFloat")
        checked(disjoint.replace("outer<Int>()", "outer<Float>()"))

    def test_nested_structural_failure_uses_inner_type_constraints(self):
        """Nested Box<Box<U>> has no IOErr when U is proven Float."""
        source = (
            "type Box<T>\n"
            "typegroup NestedBoxes { Box<Box<Int>> } "
            "typegroup OnlyFloat { Float } typegroup OnlyInt { Int } "
            "sig inner<T>() -> Int { failure { IOErr when T in NestedBoxes } } "
            "func inner() { return 1 } "
            "sig outer<U>() -> Int { require U in OnlyFloat } "
            "func outer() { return inner<Box<Box<U>>>() } "
            "let x: Int = outer<Float>()")
        checked(source)
        reachable = (source.replace("require U in OnlyFloat", "require U in OnlyInt")
                    .replace("outer<Float>()", "outer<Int>()"))
        with self.assertRaisesRegex(TypecheckError, "IOErr"):
            checked(reachable)
        checked(reachable.replace(
            "require U in OnlyInt }", "require U in OnlyInt failure { IOErr } }"))

    def test_multivariable_structural_failure_requires_joint_reachability(self):
        """A Pair<U,V> member must satisfy both U and V bounds."""
        source = (
            "type Pair<A,B>\n"
            "typegroup SpecificPairs { Pair<Int, String> } "
            "typegroup OnlyInt { Int } typegroup OnlyFloat { Float } "
            "typegroup OnlyString { String } "
            "sig inner<T>() -> Int { failure { IOErr when T in SpecificPairs } } "
            "func inner() { return 1 } "
            "sig outer<U,V>() -> Int { require U in OnlyFloat "
            "require V in OnlyString } "
            "func outer() { return inner<Pair<U,V>>() } "
            "let x: Int = outer<Float,String>()")
        checked(source)
        reachable = (source.replace("require U in OnlyFloat", "require U in OnlyInt")
                    .replace("outer<Float,String>()", "outer<Int,String>()"))
        with self.assertRaisesRegex(TypecheckError, "IOErr"):
            checked(reachable)
        checked(reachable.replace(
            "require V in OnlyString }",
            "require V in OnlyString failure { IOErr } }"))

    def test_inherited_cmp_signature_through_relay_and_thunk(self):
        condition = {'failure': 'IOErr', 'when': {'typevar': 'T', 'in': 'BoundedArithmetic'}}
        source = ('guarantee Child extends Ord {} impl Float guarantees Child {} '
                  'typegroup Numbers { Int, Float } '
                  'sig inner<U>(U,U) -> Ordering { require U guarantees Ord '
                  'failure { IOErr when U in BoundedArithmetic } } '
                  'func inner(a: U,b: U) { return cmp<U>(a,b) } '
                  'sigtype Saved() -> Ordering {} '
                  'sig outer<V>(V,V) -> Ordering { require V guarantees Child require V in Numbers } '
                  'func outer(a: V,b: V) { let t: Thunk<Saved> = thunk(inner<V>(a,b)) return force(t) } ')
        with signature_failure(condition):
            checked(source + 'let x: Ordering = outer<Float>(1.0,2.0)')
            with self.assertRaisesRegex(TypecheckError, 'thunk|Thunk'):
                checked('impl Int guarantees Child {} ' + source)
            with patch.dict(MANAGED_FAILURES, {'core.float.cmp': frozenset({FailureId.IOErr})}):
                with self.assertRaisesRegex(TypecheckError, 'IOErr'):
                    checked(source)

    def test_generic_cmp_signature_only_for_ord_candidates(self):
        source = ('typegroup Candidates { Int, String } typegroup Covered { Int } '
                  'sig same<U>(U,U) -> Bool { require U guarantees Equatable require U in Candidates '
                  'failure { IOErr when U in Covered } } func same(a: U,b: U) { return eq<U>(a,b) }')
        with signature_failure('IOErr'):
            checked(source)
            with self.assertRaisesRegex(TypecheckError, 'IOErr'):
                checked(source.replace('Covered { Int }', 'Covered { String }'))
            checked(source.replace('Candidates { Int, String }', 'Candidates { String }')
                    .replace('IOErr when U in Covered', 'Never'))
            for candidates in ('Int, Float', 'Int, Float, String'):
                program = source.replace('Candidates { Int, String }', f'Candidates {{ {candidates} }}')
                with self.subTest(candidates=candidates):
                    with self.assertRaisesRegex(TypecheckError, 'IOErr'):
                        checked(program)
                    checked(program.replace('Covered { Int }', 'Covered { Int, Float }'))

    def test_equality_implementation_failures_by_candidate(self):
        source = ('typegroup Candidates { Int, Float, String } typegroup Integers { Int } '
                  'typegroup Floats { Float } typegroup Numbers { Int, Float } '
                  'sig same<U>(U,U) -> Bool { require U guarantees Equatable require U in Candidates '
                  'failure { IOErr when U in Integers, TimeErr when U in Floats } } '
                  'func same(a: U,b: U) { return eq<U>(a,b) }')
        for float_failure in (FailureId.TimeErr, FailureId.IOErr):
            with self.subTest(float_failure=float_failure), patch.dict(MANAGED_FAILURES, {
                'core.int.cmp': frozenset({FailureId.IOErr}),
                'core.float.cmp': frozenset({float_failure}),
            }):
                program = source.replace('TimeErr when', float_failure.value + ' when')
                checked(program)
                with self.assertRaisesRegex(TypecheckError, float_failure.value):
                    checked(program.replace(', ' + float_failure.value + ' when U in Floats', ''))
                if float_failure == FailureId.IOErr:
                    checked(program.replace('IOErr when U in Integers, IOErr when U in Floats',
                                            'IOErr when U in Numbers'))

    def test_candidate_failures_through_generic_thunk_and_relay(self):
        source = ('typegroup Candidates { Int, String } typegroup OnlyInt { Int } typegroup Strings { String } '
                  'sigtype Saved<T>() -> Bool { failure { IOErr when T in OnlyInt } } '
                  'sig same<U>(U,U) -> Bool { require U guarantees Equatable require U in Candidates '
                  'failure { IOErr when U in OnlyInt } } func same(a: U,b: U) { '
                  'return eq<U>(a,b) } '
                  'sig outer<V>(V,V) -> Bool { require V guarantees Equatable require V in Candidates '
                  'failure { IOErr when V in OnlyInt } } func outer(a: V,b: V) { return same<V>(a,b) } ')
        compare = Mock(side_effect=RaisedFailure(FailureId.IOErr))
        with signature_failure('IOErr'), patch.dict(BUILTINS, {'core.int.cmp': compare}):
            thunk_body = ('let nested: Thunk<Saved<String>> = thunk(eq<U>(a,b)) '
                          'return force(nested)')
            with self.assertRaisesRegex(TypecheckError, 'Thunk expression exceeds failure contract'):
                checked(source.replace('return eq<U>(a,b)', thunk_body))
            checked(source.replace('return eq<U>(a,b)', thunk_body)
                    .replace('Candidates { Int, String }', 'Candidates { String }'))
            with self.assertRaisesRegex(TypecheckError, 'undeclared failures: IOErr'):
                checked(source.replace('V in OnlyInt', 'V in Strings'))
            recovered = source.replace('return eq<U>(a,b)', 'return resolve eq<U>(a,b) { IOErr { return eq<String>("a","a") } }')
            saved = recovered + 'let t: Thunk<Saved<Int>> = thunk(outer<Int>(1,2)) '
            self.evaluate(saved)
            compare.assert_not_called()
            result = self.evaluate(saved + 'var x: Bool = force(t) '
                                   'var y: Bool = outer<String>("a","b")')
            compare.assert_called_once()
            self.assertIsNone(result.contract_violation)
            self.assertIsNone(result.value_contract_violation)
            self.assertEqual([e.failure_id for e in result.failure_history], [FailureId.IOErr])
            self.assertEqual(result.unresolved_events, ())
            self.assertIs(result.environment['x'].value, True)
            self.assertIs(result.environment['y'].value, False)

    def test_cmp_signature_only_failure(self):
        compare = Mock(side_effect=RaisedFailure(FailureId.IOErr))
        with signature_failure('IOErr'), patch.dict(BUILTINS, {'core.int.cmp': compare}):
            for name, result_type in RETURNS.items():
                typ, args = {'lt': ('Float', '1.0,2.0'), 'balance': ('Int64', '1i64,2i64')}.get(
                    name, ('Int', '1,2'))
                call = f'{name}<{typ}>({args})'
                with self.subTest(name=name), self.assertRaisesRegex(TypecheckError, 'undeclared failures: IOErr'):
                    checked(f'sig check() -> {result_type} {{}} func check() {{ return {call} }}')
                with self.subTest(name=name, runtime=True), patch.dict(BUILTINS, {'core.float.cmp': compare}):
                    result = self.evaluate(f'var x: {result_type} = {call}')
                    compare.assert_called_once()
                    compare.reset_mock()
                    self.assertIsNone(result.contract_violation)
                    self.assertIsNone(result.value_contract_violation)
                    self.assertEqual([e.failure_id for e in result.failure_history], [FailureId.IOErr])
            checked('sig check() -> Bool {} func check() { return eq<String>("a","b") }')

    def test_conditional_cmp_signature_through_generic_thunk(self):
        condition = {'failure': 'IOErr', 'when': {'typevar': 'T', 'in': 'BoundedArithmetic'}}
        compare = Mock(side_effect=RaisedFailure(FailureId.IOErr))
        with signature_failure(condition), patch.dict(BUILTINS, {'core.int.cmp': compare}):
            for bound in ('Ord', 'Equatable'):
                source = (f'sig same<U>(U,U) -> Bool {{ require U guarantees {bound} '
                          'failure { IOErr when U in BoundedArithmetic } } '
                          'func same(a: U,b: U) { return eq<U>(a,b) } '
                          'sigtype Saved<V>() -> Bool { failure { IOErr when V in BoundedArithmetic } } '
                          f'sig relay<V>(V,V) -> Bool {{ require V guarantees {bound} '
                          'failure { IOErr when V in BoundedArithmetic } } '
                          'func relay(a: V,b: V) { return same<V>(a,b) } ')
                with self.assertRaisesRegex(TypecheckError, 'IOErr'):
                    checked(source.replace('IOErr when U in BoundedArithmetic', 'Never'))
                recovered = source.replace('return eq<U>(a,b)', 'return resolve eq<U>(a,b) { IOErr { return eq<String>("a","a") } }')
                result = self.evaluate(recovered + 'let t: Thunk<Saved<Int>> = thunk(relay<Int>(1,2)) '
                                       'var x: Bool = force(t) '
                                       'let u: Thunk<Saved<Float>> = thunk(relay<Float>(1.0,2.0)) '
                                       'var y: Bool = force(u)')
                self.assertIsNone(result.contract_violation)
                self.assertEqual([e.failure_id for e in result.failure_history], [FailureId.IOErr])
                self.assertEqual(result.unresolved_events, ())
                self.assertIs(result.environment['x'].value, True)
                self.assertIs(result.environment['y'].value, False)
                compare.assert_called_once()
                compare.reset_mock()
            with patch.dict(BUILTINS, {'core.float.cmp': compare}):
                result = self.evaluate('var x: Bool = eq<Float>(1.0,2.0)')
                self.assertIsNotNone(result.contract_violation)
                self.assertEqual(result.failure_history, ())

    def test_derived_conditional_contract_through_generic_thunk(self):
        condition = {'failure': 'IOErr', 'when': {'typevar': 'T', 'in': 'BoundedArithmetic'}}
        for name in ('gt', 'lt', 'balance', 'slope'):
            ret = RETURNS[name]
            fallback = {'Bool': True, 'Ordering': ('Ordering', 'Flat'), 'Slope': ('Slope', 'Flat')}[ret]
            compare = Mock(side_effect=RaisedFailure(FailureId.IOErr))
            with self.subTest(name=name), signature_failure(condition), patch.dict(
                    BUILTINS, {'core.int.cmp': compare, 'test.fallback': lambda: fallback}):
                source = (f'sig inner<U>(U,U) -> {ret} {{ require U guarantees Ord '
                          'failure { IOErr when U in BoundedArithmetic } } '
                          f'func inner(a: U,b: U) {{ return {name}<U>(a,b) }} '
                          f'sig outer<V>(V,V) -> {ret} {{ require V guarantees Ord '
                          'failure { IOErr when V in BoundedArithmetic } } '
                          'func outer(a: V,b: V) { return inner<V>(a,b) } '
                          f'sigtype Saved<V>() -> {ret} {{ failure {{ IOErr when V in BoundedArithmetic }} }} '
                          f'sig fallback() -> {ret} {{ builtin test.fallback }} ')
                for var in ('U', 'V'):
                    with self.assertRaisesRegex(TypecheckError, 'IOErr'):
                        checked(source.replace(f'IOErr when {var} in BoundedArithmetic', 'Never', 1))
                checked(f'typegroup Floats {{ Float }} sig safe<U>(U,U) -> {ret} '
                        f'{{ require U guarantees Ord require U in Floats }} '
                        f'func safe(a: U,b: U) {{ return {name}<U>(a,b) }}')
                recovered = source.replace(f'return {name}<U>(a,b)',
                    f'return resolve {name}<U>(a,b) {{ IOErr {{ return fallback() }} }}')
                saved = recovered + 'let t: Thunk<Saved<Int>> = thunk(outer<Int>(1,2)) '
                self.evaluate(saved)
                compare.assert_not_called()
                result = self.evaluate(saved + f'var x: {ret} = force(t) '
                                       'let u: Thunk<Saved<Float>> = thunk(outer<Float>(1.0,2.0)) '
                                       f'var y: {ret} = force(u)')
                compare.assert_called_once()
                self.assertIsNone(result.contract_violation)
                self.assertEqual([e.failure_id for e in result.failure_history], [FailureId.IOErr])
                self.assertEqual(result.unresolved_events, ())
                self.assertEqual(result.environment['x'].value, fallback)
                self.assertEqual(result.environment['y'].value, project_comparison(('Ordering', 'Right'), name))

    def test_user_comparison_contract(self):
        for name in ('balance', 'slope'):
            ret = RETURNS[name]
            flat = (ret, 'Flat')
            with self.subTest(name=name), signature_failure('IOErr'), patch.dict(
                    BUILTINS, {'test.flat': lambda: flat}):
                source = (f'sig flat() -> {ret} {{ builtin test.flat }} '
                          f'func {name}(a: T,b: T) {{ return flat() }} '
                          f'sig check() -> {ret} {{}} func check() {{ return {name}<Int>(1,2) }} '
                          f'var x: {ret} = check()')
                self.assertEqual(self.evaluate(source).environment['x'].value, flat)
                with self.assertRaisesRegex(TypecheckError, 'IOErr'):
                    checked(source.replace('return flat()', 'let order: Ordering = cmp<T>(a,b) return flat()'))

    def test_cmp_signature_respects_reachable_equatable_types(self):
        source = ('typegroup TextOnly { String } '
                  'sig same<U>(U,U) -> Bool { require U guarantees Equatable require U in TextOnly } '
                  'func same(a: U,b: U) { return eq<U>(a,b) } '
                  'var x: Bool = same<String>("a","a")')
        with signature_failure('IOErr'):
            self.assertIs(self.evaluate(source).environment['x'].value, True)
            with self.assertRaisesRegex(TypecheckError, 'undeclared failures: IOErr'):
                checked(source.replace('require U in TextOnly', ''))

    def test_derived_equality_cmp_failures(self):
        prefix = ('type Box\nimpl Box guarantees Equatable { eq = builtin core.ord.eq }\n'
                  'impl Box guarantees Ord { cmp = builtin test.compare }\n'
                  'sig make() -> Box { builtin test.make }\n')
        compare = Mock(side_effect=RaisedFailure(FailureId.IOErr))
        with patch.dict(BUILTINS, {'test.make': object, 'test.compare': compare}), patch.dict(
                MANAGED_FAILURES, {'test.compare': frozenset({FailureId.IOErr})}):
            for requirement in ('', 'Ord', 'Equatable'):
                params = '<T>(T,T)' if requirement else '(Box,Box)'
                typ = 'T' if requirement else 'Box'
                bound = f'require T guarantees {requirement}' if requirement else ''
                relay = (f'sig same{params} -> Bool {{ {bound} failure {{ IOErr }} }}\n'
                         f'func same(a: {typ},b: {typ}) {{ return eq<{typ}>(a,b) }}\n')
                with self.assertRaisesRegex(TypecheckError, 'undeclared failures: IOErr'):
                    checked(prefix + relay.replace('failure { IOErr }', 'failure { Never }'))
                call = 'same<Box>' if requirement else 'same'
                result = self.evaluate(prefix + relay + f'var x: Bool = {call}(make(),make())')
                self.assertIsNone(result.contract_violation)
                self.assertEqual([e.failure_id for e in result.failure_history], [FailureId.IOErr])

    def test_equality_validates_direct_bool_result(self):
        with patch.dict(BUILTINS, {'core.string.eq': lambda a, b: 1}):
            result = self.evaluate('var x: Bool = eq<String>("a","a")')
        self.assertEqual(result.value_contract_violation.expected_type, TypeRef('Bool'))
        self.assertNotIn('x', result.environment)
