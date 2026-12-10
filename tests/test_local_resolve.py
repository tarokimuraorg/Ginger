import unittest

from ginger.errors import TypecheckError
from ginger.runtime.failures import FailureStatus
from test_failure_contract import checked, recorded

INT_MAX = 9007199254740991


class LocalResolveTests(unittest.TestCase):
    def program(self, body, failures="Never", ret="Int"):
        return f"sig f(Int) -> {ret} {{failure {{{failures}}}}} func f(x: Int) {{ {body} }} "

    def test_initializer_and_reassignment_are_isolated_between_calls(self):
        for declaration in ("var y: Int = ", "var y: Int = 123 y = "):
            with self.subTest(declaration=declaration):
                body = declaration + "resolve x + 1 { IntegerOverflow { return 888 } } return y"
                source = self.program(body, "IntegerOverflow")
                _, ctx, out = recorded(checked(source + f"print<Int>(f(1)) print<Int>(f({INT_MAX})) print<Int>(f(1))")[0])
                self.assertEqual(out, "2\n888\n2\n")
                event, = ctx.failure_history
                self.assertEqual(event.status, FailureStatus.RESOLVED)
                self.assertEqual(event.call_id, 3)
                writes = [key for key in ctx._binding_writes if key[1] == "y"]
                self.assertEqual({key[0] for key in writes}, {2, 3, 4})

    def test_statement_handler_without_replacement_can_discharge_builtin(self):
        source = self.program("resolve x + 1 { IntegerOverflow { print<Int>(999) } } return 3")
        _, ctx, out = recorded(checked(source + f"print<Int>(f({INT_MAX}))")[0])
        self.assertEqual(out, "999\n3\n")
        self.assertEqual(ctx.get_event(1).status, FailureStatus.RESOLVED)
        self.assertFalse(ctx.value_recoveries)

    def test_partial_handler_and_independent_effects_in_local_contract(self):
        body = ("resolve div(1.0,0.0) { DivideByZero { add<Int>(x,1) } } return 0")
        for declared, missing in (("FloatOverflow,FloatUnderflow", "IntegerOverflow"),
                                  ("IntegerOverflow,FloatUnderflow", "FloatOverflow")):
            with self.subTest(declared=declared), self.assertRaisesRegex(TypecheckError, missing):
                checked(self.program(body, declared))
        _, ctx, _ = recorded(checked(self.program(body, "IntegerOverflow,FloatOverflow,FloatUnderflow")
                                     + f"f({INT_MAX})")[0])
        self.assertEqual(ctx.unresolved_pending(1), (2,))
        self.assertEqual(ctx.get_event(2).caused_by, 1)

    def test_nested_calls_do_not_share_same_local_name(self):
        inner = self.program("var y: Int = resolve x + 1 {IntegerOverflow {return 888}} return y", "IntegerOverflow")
        outer = ("sig g(Int) -> Int { failure {IntegerOverflow} } func g(x: Int) { "
                 "var y: Int = resolve x + 2 {IntegerOverflow { print<Int>(f(x)) return 777 }} return y } ")
        _, ctx, out = recorded(checked(inner + outer + f"print<Int>(g({INT_MAX}))")[0])
        self.assertEqual(out, "888\n777\n")
        self.assertEqual([e.call_id for e in ctx.failure_history], [2, 3])
        self.assertEqual([e.caused_by for e in ctx.failure_history], [None, 1])
        self.assertFalse(ctx.unresolved_pending(1))

    def test_thunk_creation_and_force_have_separate_contracts(self):
        decl = "sigtype Checked() -> Int { failure {IntegerOverflow} } "
        create = "let t: Thunk<Checked> = thunk(x + 1) "
        _, ctx, _ = recorded(checked(decl + self.program(create + "return 1") + f"f({INT_MAX})")[0])
        self.assertFalse(ctx.failure_history)
        body = create + "return resolve force(t) { IntegerOverflow {return 888} }"
        with self.assertRaisesRegex(TypecheckError, "undeclared failures: IntegerOverflow"):
            checked(decl + self.program(body))
        _, ctx, out = recorded(checked(decl + self.program(body, "IntegerOverflow") + f"print<Int>(f({INT_MAX}))")[0])
        self.assertEqual(out, "888\n")
        self.assertEqual(ctx.get_event(1).status, FailureStatus.RESOLVED)

    def test_binding_targets_and_statement_return_are_rejected(self):
        for target in ("x", "y", "global", "unknown"):
            with self.subTest(target=target), self.assertRaisesRegex(SyntaxError, "binding resolve"):
                checked("var global: Int = 0 " + self.program(f"let y: Int = x resolve {target} {{}} return 0"))
        with self.assertRaisesRegex(SyntaxError, "return is not allowed"):
            checked(self.program("resolve x + 1 { IntegerOverflow {return 888} } return 0"))

    def test_normal_user_result_with_pending_is_not_discharged(self):
        prefix = f"sig pending() -> Int {{failure {{IntegerOverflow}}}} func pending() {{ add<Int>({INT_MAX},1) return 3 }} "
        body = "resolve pending() { IntegerOverflow {print<Int>(999)} } return 3"
        with self.assertRaisesRegex(TypecheckError, "IntegerOverflow"):
            checked(prefix + self.program(body))
        _, ctx, out = recorded(checked(prefix + self.program(body, "IntegerOverflow") + "print<Int>(f(1))")[0])
        self.assertEqual(out, "3\n")
        self.assertEqual(ctx.unresolved_pending(1), (1,))

    def test_generic_conditional_failures_handled_for_each_concrete_call(self):
        source = ("sig safe<T>(T,T) -> Unit { require T guarantees Addable failure {Never} } "
                  "func safe(a: T,b: T) { resolve a + b { IntegerOverflow { print<Int>(1) } "
                  "FloatOverflow { print<Int>(2) } StringOverflow {} } } ")
        _, ctx, out = recorded(checked(source + f"safe<Int>({INT_MAX},1) safe<Float>(1e308,1e308)")[0])
        self.assertEqual(out, "1\n2\n")
        self.assertEqual([e.failure_id.value for e in ctx.failure_history], ["IntegerOverflow", "FloatOverflow"])
        self.assertFalse(ctx.unresolved_pending(1))

    def test_handler_failure_does_not_extend_target_eligibility(self):
        with self.assertRaisesRegex(TypecheckError, "no declared or inferred DivideByZero"):
            checked(self.program("resolve x + 1 { IntegerOverflow {div(1.0,0.0)} DivideByZero {} } return 0"))
