import unittest

from ginger.errors import TypecheckError
from ginger.eval import _eval_program_with_context, UninitializedBinding
from ginger.runtime.context import RuntimeContext
from ginger.runtime.failures import FailureStatus
from test_failure_contract import checked, recorded


class ResolveExpressionTests(unittest.TestCase):
    def run_source(self, source):
        return recorded(checked(source)[0])

    def test_success_skips_handler_and_recovery_reads_old_value(self):
        for operand, expected in [('div(4.0,2.0)', '2.0'), ('div(1.0,0.0)', '8.0')]:
            env, context, out = self.run_source('var x: Float = 8.0\nx = resolve ' + operand +
                ' { DivideByZero { return x\nprint<Int>(999) } }\nprint<Float>(x)')
            self.assertEqual(out, expected + '\n')
            self.assertTrue(all(e.status is FailureStatus.RESOLVED for e in context.failure_history))
            self.assertEqual(len(context.failure_history), int(expected == '8.0'))

    def test_each_expression_handler_requires_its_own_return(self):
        for body in ("", "print<Int>(3)",
                     "let y: Float = resolve div(2.0,0.0) { DivideByZero { return 1.0 } }"):
            with self.subTest(body=body), self.assertRaisesRegex(TypecheckError, "requires return"):
                checked("let x: Float = resolve div(1.0,0.0) { DivideByZero { " + body + " } }")

    def test_scope_and_unreachable_local_write(self):
        env, context, _ = self.run_source("""
            let fallback: Float = 8.0
            let z: Float = resolve div(1.0,0.0) {
                DivideByZero {
                    let b: Float = 2.0
                    var a: Float = fallback
                    a = div(a,b)
                    return a
                    a = div(1.0,0.0)
                }
                FloatOverflow { let a: Float = fallback return a }
            }
        """)
        self.assertEqual(set(env), {"fallback", "z"})
        self.assertEqual(env["z"].value, 4.0)
        self.assertEqual([event.status for event in context.failure_history], [FailureStatus.RESOLVED])
        self.assertNotIn((1, "a"), context._binding_writes)

    def test_outer_writes_are_rejected_including_after_return(self):
        for body in ("y = 5.0 return 1.0", "return 1.0 y = 5.0",
                     "return resolve div(1.0,0.0) { DivideByZero { y = 5.0 return y } }"):
            statements = ("var y: Float = 0.0 let z: Float = resolve div(1.0,0.0) "
                          "{ DivideByZero { " + body + " } }")
            for source in (statements, "sig f() -> Float {} func f() { " + statements + " return z }"):
                with self.subTest(source=source), self.assertRaisesRegex(TypecheckError, "outer binding 'y'"):
                    checked(source)

    def test_handler_visibility_and_existing_declaration_rules(self):
        prefix = "let z: Float = resolve div(1.0,0.0) { DivideByZero { "
        for source, message in (
            (prefix + "let a: Float = 1.0 return a } } print<Float>(a)", "unknown identifier 'a'"),
            (prefix + "let a: Float = 1.0 return a } FloatOverflow { return a } }", "unknown identifier 'a'"),
            ("var a: Float = 0.0 " + prefix + "let a: Float = 1.0 return a } }", "already defined"),
            (prefix + "let a: Float = 0.0 a = 1.0 return a } }", "immutable"),
            (prefix + "var a: Float = 1.0 return resolve div(1.0,0.0) "
             "{ DivideByZero { a = 2.0 return a } } } }", "outer binding 'a'"),
        ):
            with self.subTest(source=source), self.assertRaisesRegex(TypecheckError, message):
                checked(source)

    def test_local_statement_recovery(self):
        env, context, _ = self.run_source("""
            let z: Float = resolve div(1.0,0.0) { DivideByZero {
                var a: Float = div(2.0,0.0)
                resolve a { DivideByZero { a = 3.0 } }
                return a
            } }
        """)
        self.assertEqual(env["z"].value, 3.0)
        self.assertEqual([e.status for e in context.failure_history], [FailureStatus.RESOLVED] * 2)
        self.assertEqual(context.get_event(2).caused_by, 1)

    def test_missing_handler_local_value_preserves_failure_history(self):
        program, _ = checked("let z: Float = resolve div(1.0,0.0) { DivideByZero { "
                             "let a: Float = div(2.0,0.0) return a } }")
        context = RuntimeContext()
        env = _eval_program_with_context(program, context, {})
        self.assertEqual(env["z"].cause_event_id, 2)
        self.assertEqual([e.status for e in context.failure_history], [FailureStatus.UNRESOLVED] * 2)
        self.assertEqual(context.get_event(2).caused_by, 1)

    def test_failed_return_preserves_both_events(self):
        env, context, out = self.run_source('var x: Float = resolve div(1.0,0.0) {\n'
            'DivideByZero { return div(2.0,0.0)\nprint<Int>(999) } }\nprint<Int>(4)')
        self.assertEqual(out, '4\n')
        self.assertEqual(env['x'].related_event_ids, (1, 2))
        self.assertEqual(env['x'].cause_event_id, 2)
        self.assertEqual(context.get_event(2).caused_by, 1)
        self.assertTrue(all(e.status is FailureStatus.UNRESOLVED for e in context.failure_history))

    def test_missing_handler(self):
        env, context, _ = self.run_source('let x: Float = resolve div(1.0,0.0) {}')
        self.assertIsInstance(env['x'], UninitializedBinding)
        self.assertEqual(context.get_event(1).status, FailureStatus.UNRESOLVED)

    def test_nested_return_and_function_argument(self):
        source = '''sig calculate() -> Float { failure { DivideByZero, FloatOverflow, FloatUnderflow } }
func calculate() {
    let x: Float = resolve div(1.0,0.0) { DivideByZero {
        let y: Float = resolve div(2.0,0.0) { DivideByZero { return 2.0 } }
        print<Int>(3)
        return y
        print<Int>(999)
    } }
    print<Int>(4)
    return resolve div(x,0.0) { DivideByZero { return x } }
}
print<Float>(add<Float>(calculate(), resolve div(1.0,0.0) { DivideByZero { return 1.0 } }))'''
        _, context, out = self.run_source(source)
        self.assertEqual(out, '3\n4\n3.0\n')
        self.assertEqual(len(context.failure_history), 4)
        self.assertTrue(all(e.status is FailureStatus.RESOLVED for e in context.failure_history))

    def test_wrong_replacement_type_and_existing_widening(self):
        with self.assertRaisesRegex(TypecheckError, 'type mismatch'):
            checked('let x: Float = resolve div(1.0,0.0) { DivideByZero { return eq<Int>(1,1) } }')
        _, _, out = self.run_source('print<Float>(resolve div(1.0,0.0) { DivideByZero { return 2 } })')
        self.assertEqual(out, '2.0\n')

    def test_recovered_and_handler_failures_require_contract(self):
        for body, missing in [
            ('return resolve div(1.0,0.0) { DivideByZero { return 0.0 } }', 'DivideByZero'),
            ('return resolve div(1.0,0.0) { DivideByZero { print<Int>(add<Int>(1,2))\nreturn 0.0 } }', 'IntegerOverflow'),
        ]:
            failures = 'Never' if missing == 'DivideByZero' else 'DivideByZero, FloatOverflow, FloatUnderflow'
            with self.assertRaisesRegex(TypecheckError, missing):
                checked(f'sig f() -> Float {{ failure {{ {failures} }} }}\nfunc f() {{ {body} }}')

    def test_read_of_missing_value_can_be_resolved(self):
        env, ctx, _ = self.run_source('var x: Float = div(1.0,0.0)\n'
                'let y: Float = resolve x { DivideByZero { return 0.0 } }')
        self.assertEqual(env['y'].value, 0.0)
        self.assertEqual(ctx.get_event(1).status, FailureStatus.RESOLVED)

    def test_thunk_and_function_return_in_handler(self):
        _, context, out = self.run_source('sigtype DeferredDivision() -> Float { failure { DivideByZero,FloatOverflow,FloatUnderflow } }\nsig f() -> Float { failure { Never } }\n'
            'func f() { return 7.0 }\n'
            'let t: Thunk<DeferredDivision> = '
            'thunk(resolve div(1.0,0.0) { DivideByZero { return f() } })\nprint<Float>(force(t))')
        self.assertEqual(out, '7.0\n')
        self.assertEqual(context.get_event(1).status, FailureStatus.RESOLVED)

    def test_independent_handler_failure_does_not_prevent_recovery(self):
        _, context, out = self.run_source('print<Float>(resolve div(1.0,0.0) { DivideByZero {\n'
            'print<Float>(div(2.0,0.0))\nreturn 5.0 } })')
        self.assertEqual(out, '5.0\n')
        self.assertEqual([e.status for e in context.failure_history],
                         [FailureStatus.RESOLVED, FailureStatus.UNRESOLVED])
        self.assertEqual(context.get_event(2).caused_by, 1)

    def test_prior_pending_is_not_resolved(self):
        _, context, out = self.run_source('sig f() -> Float { failure { DivideByZero,FloatOverflow,FloatUnderflow } }\n'
            'func f() { print<Float>(div(2.0,0.0))\nreturn 1.0 }\n'
            'print<Float>(resolve div(f(),0.0) { DivideByZero { return 9.0 } })')
        self.assertEqual(out, '9.0\n')
        self.assertEqual([e.status for e in context.failure_history],
                         [FailureStatus.UNRESOLVED, FailureStatus.RESOLVED])

    def test_generic_return(self):
        _, context, out = self.run_source('sig f<T>(T,T) -> T { require T guarantees Addable '
            'failure { IntegerOverflow when T in BoundedArithmetic, StringOverflow when T in BoundedString, FloatOverflow when T in FiniteArithmetic } }\n'
            'func f(a: T,b: T) { return resolve add<T>(a,b) { IntegerOverflow { return a } FloatOverflow { return b } } }\n'
            'print<Int>(f<Int>(9007199254740991,1))')
        self.assertEqual(out, '9007199254740991\n')
        self.assertEqual(context.get_event(1).status, FailureStatus.RESOLVED)

    def test_handler_validation(self):
        for handlers in ['Unknown { return 0.0 }',
                         'DivideByZero { return 0.0 } DivideByZero { return 1.0 }']:
            with self.assertRaises(TypecheckError):
                checked('let x: Float = resolve div(1.0,0.0) { ' + handlers + ' }')
