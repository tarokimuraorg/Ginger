import unittest

from ginger.errors import TypecheckError
from ginger.runtime.failures import FailureStatus
from test_failure_contract import checked, recorded


class ResolveStatementScopeTests(unittest.TestCase):
    failing = "var x: Float = div(1.0,0.0)\n"

    def execute(self, source):
        return recorded(checked(source)[0])

    def test_shared_initial_state_and_private_writes(self):
        handlers = """
            let base: Float = fallback
            var a: Float = base
            FloatOverflow { a = 2.0 x = a }
            DivideByZero { var tmp: Float = 0.0 tmp = a x = tmp }
        """
        for operand, value in (("div(1.0,0.0)", 5.0), ("div(1e308,1e-308)", 2.0)):
            env, ctx, out = self.execute(f"var x: Float = {operand} let fallback: Float = 5.0 "
                                         f"resolve x {{ {handlers} }} print<Float>(x)")
            self.assertEqual(set(env), {"x", "fallback"})
            self.assertEqual(out, f"{value}\n")
            self.assertEqual([e.status for e in ctx.failure_history], [FailureStatus.RESOLVED])
            self.assertEqual(set(ctx._binding_writes), {(1, "x"), (1, "fallback")})

    def test_issue_66_both_orders_and_shared_name(self):
        declare = "FloatOverflow { var y: Int = 1 }"
        read = "DivideByZero { print<Int>(y) }"
        for handlers in ((declare, read), (read, declare)):
            with self.assertRaisesRegex(TypecheckError, "unknown identifier 'y'"):
                checked(self.failing + "resolve x { " + " ".join(handlers) + " }")
        _, ctx, out = self.execute(self.failing + "resolve x { let y: Int = 1 "
                                   "FloatOverflow {print<Int>(y)} " + read + " }")
        self.assertEqual(out, "1\n")
        self.assertEqual(ctx.failure_history[0].status, FailureStatus.UNRESOLVED)

    def test_write_boundaries_mutability_and_visibility(self):
        for body, message in (
            ("DivideByZero {y = 2.0}", "outer binding 'y'"),
            ("let a: Float = 1.0 DivideByZero {a = 2.0}", "immutable"),
            ("var y: Float = 2.0 DivideByZero {}", "already defined"),
            ("let a: Int = 1 DivideByZero {var a: Int = 2}", "already defined"),
            ("DivideByZero {resolve y {DivideByZero {y = 2.0}}}", "outer binding 'y'"),
            ("var a: Float = div(2.0,0.0) DivideByZero {resolve a {DivideByZero {y = 1.0}}}",
             "outer binding 'y'"),
        ):
            with self.subTest(body=body), self.assertRaisesRegex(TypecheckError, message):
                checked(self.failing + "var y: Float = div(1.0,0.0) resolve x {" + body + "}")
        for body in ("let a: Int = 1 DivideByZero {}", "DivideByZero {var a: Int = 1}"):
            with self.assertRaisesRegex(TypecheckError, "unknown identifier 'a'"):
                checked(self.failing + "resolve x {" + body + "} print<Int>(a)")

    def test_declaration_prefix_only_and_no_statement_return(self):
        for body in ("x = 0.0", "print<Int>(1)", "DivideByZero {} var a: Int = 1",
                     "DivideByZero {return 0.0}"):
            with self.subTest(body=body), self.assertRaises(SyntaxError):
                checked(self.failing + "resolve x {" + body + "}")

    def test_conditional_initialization(self):
        for operand, failures in (("5.0", 0), ("div(2.0,1.0)", 0), ("div(1e308,1e-308)", 1)):
            _, ctx, out = self.execute(f"var x: Float = {operand} resolve x {{ "
                                       "let a: Float = div(2.0,0.0) DivideByZero {print<Int>(1)} }")
            self.assertEqual(len(ctx.failure_history), failures)
            self.assertTrue(all(e.status is FailureStatus.UNRESOLVED for e in ctx.failure_history))
            self.assertEqual(out, "")

    def test_initializer_event_and_explicit_recovery(self):
        prefix = self.failing + "resolve x { var a: Float = div(2.0,0.0) DivideByZero {"
        for body, statuses in (
            ("a = 7.0", [FailureStatus.UNRESOLVED, FailureStatus.UNRESOLVED]),
            ("x = 7.0", [FailureStatus.RESOLVED, FailureStatus.UNRESOLVED]),
            ("resolve a {DivideByZero {a = 7.0}} x = a", [FailureStatus.RESOLVED] * 2),
        ):
            _, ctx, _ = self.execute(prefix + body + "}}")
            self.assertEqual([e.status for e in ctx.failure_history], statuses)
            self.assertEqual(ctx.get_event(2).caused_by, 1)
        env, ctx, _ = self.execute(prefix + "x = a }}")
        self.assertEqual(env["x"].cause_event_id, 2)
        self.assertEqual(ctx.unresolved_pending(1), (1, 2))

    def test_common_initializer_in_function_contract(self):
        body = ("func f() { var x: Int = add<Int>(9007199254740991,1) "
                "resolve x { let a: Float = div(2.0,0.0) IntegerOverflow {x = 3} } return x }")
        with self.assertRaisesRegex(TypecheckError, "undeclared failures: DivideByZero"):
            checked("sig f() -> Int {} " + body)
        _, ctx, out = self.execute("sig f() -> Int { failure {DivideByZero, FloatOverflow, FloatUnderflow} } "
                                   + body + " print<Int>(f())")
        self.assertEqual(out, "3\n")
        self.assertEqual([e.status for e in ctx.failure_history],
                         [FailureStatus.RESOLVED, FailureStatus.UNRESOLVED])

    def test_pure_var_still_checks_names_and_types_but_has_no_effect(self):
        body = ("var x: Float = 5.0 resolve x { var a: Float = div(2.0,0.0) "
                "DivideByZero {x = a} } return x")
        _, ctx, out = self.execute("sig f() -> Float {} func f() {" + body + "} print<Float>(f())")
        self.assertEqual(out, "5.0\n")
        self.assertFalse(ctx.failure_history)
        for invalid in (body.replace("x = a", "x = missing"), body.replace("DivideByZero", "Unknown")):
            with self.assertRaises(TypecheckError):
                checked("sig f() -> Float {} func f() {" + invalid + "}")

    def test_nested_handler_cannot_discharge_another_possible_path(self):
        source = ("sig f() -> Float {failure {FloatOverflow,FloatUnderflow}} func f() { "
                  "var x: Float = div(1.0,0.0) resolve x {FloatOverflow { "
                  "resolve x {DivideByZero {x = 1.0}} }} return 0.0 }")
        with self.assertRaisesRegex(TypecheckError, "^func 'f' may propagate undeclared failures: DivideByZero; "
                                    "declared failures: FloatOverflow, FloatUnderflow$"):
            checked(source)
