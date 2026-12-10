import unittest

from ginger.errors import TypecheckError
from ginger.runtime.failures import FailureStatus
from test_failure_contract import checked, recorded


class ResolveStatementScopeTests(unittest.TestCase):
    target = "resolve div(1.0,0.0) "

    def test_private_writes_and_outer_reads(self):
        for operand, expected in (("div(1.0,0.0)", "5.0"), ("div(1e308,1e-308)", "2.0")):
            source = (f"let fallback: Float = 5.0 resolve {operand} {{ "
                      "FloatOverflow { var a: Float = fallback a = 2.0 print<Float>(a) } "
                      "DivideByZero { var a: Float = fallback print<Float>(a) } }")
            env, ctx, out = recorded(checked(source)[0])
            self.assertEqual(set(env), {"fallback"})
            self.assertEqual(out, expected + "\n")
            self.assertEqual([e.status for e in ctx.failure_history], [FailureStatus.RESOLVED])
            self.assertEqual(set(ctx._binding_writes), {(1, "fallback")})

    def test_issue_66_both_orders_and_shared_name(self):
        declare = "FloatOverflow { var y: Int = 1 }"
        read = "DivideByZero { print<Int>(y) }"
        for handlers in ((declare, read), (read, declare)):
            with self.assertRaisesRegex(TypecheckError, "unknown identifier 'y'"):
                checked(self.target + "{ " + " ".join(handlers) + " }")
        _, _, out = recorded(checked(self.target + "{ " + declare +
                                     " DivideByZero { var y: Int = 7 print<Int>(y) } }")[0])
        self.assertEqual(out, "7\n")

    def test_write_boundaries_mutability_and_visibility(self):
        for body, message in (
            ("y = 2.0", "outer binding 'y'"),
            ("let a: Float = 1.0 a = 2.0", "immutable"),
            ("var y: Float = 2.0", "already defined"),
            ("let a: Int = 1 var a: Int = 2", "already defined"),
            ("resolve div(2.0,0.0) { DivideByZero { y = 2.0 } }", "outer binding 'y'"),
        ):
            with self.subTest(body=body), self.assertRaisesRegex(TypecheckError, message):
                checked("var y: Float = 0.0 " + self.target + "{ DivideByZero {" + body + "} }")
        with self.assertRaisesRegex(TypecheckError, "unknown identifier 'a'"):
            checked(self.target + "{ DivideByZero {var a: Int = 1} } print<Int>(a)")

    def test_only_handlers_inside_statement_and_no_return(self):
        for body in ("x = 0.0", "let x: Int = 1", "print<Int>(1)", "DivideByZero {} var a: Int = 1",
                     "DivideByZero {return 0.0}"):
            with self.subTest(body=body), self.assertRaises(SyntaxError):
                checked(self.target + "{" + body + "}")

    def test_conditional_initialization(self):
        for operand, failures in (("div(2.0,1.0)", 0), ("div(1e308,1e-308)", 1)):
            _, ctx, out = recorded(checked(f"resolve {operand} {{ DivideByZero {{ "
                                         "let a: Float = div(2.0,0.0) print<Int>(1) } }")[0])
            self.assertEqual(len(ctx.unresolved_pending(1)), failures)
            self.assertEqual(out, "")

    def test_handler_local_initializer_with_nested_value_recovery(self):
        _, ctx, out = recorded(checked(self.target + "{ DivideByZero { "
            "let a: Float = resolve div(2.0,0.0) { DivideByZero { return 7 } } print<Float>(a) } }")[0])
        self.assertEqual(out, "7.0\n")
        self.assertEqual(ctx.get_event(2).caused_by, 1)
        self.assertEqual(ctx.unresolved_pending(1), ())
        self.assertEqual([r.failure_event_id for r in ctx.value_recoveries], [2])

    def test_handler_initializer_in_function_contract(self):
        body = ("func f() { resolve add<Int>(9007199254740991,1) { IntegerOverflow { "
                "let a: Float = div(2.0,0.0) } } }")
        with self.assertRaisesRegex(TypecheckError, "undeclared failures: DivideByZero"):
            checked("sig f() -> Unit {} " + body)
        with self.assertRaisesRegex(TypecheckError, "IntegerOverflow"):
            checked("sig f() -> Unit {failure {DivideByZero, FloatOverflow, FloatUnderflow}} " + body)

    def test_statically_possible_handler_checked_on_normal_path(self):
        with self.assertRaisesRegex(TypecheckError, "unknown identifier 'missing'"):
            checked("resolve div(2.0,1.0) { DivideByZero { print<Int>(missing) } }")
        with self.assertRaisesRegex(TypecheckError, "no declared or inferred"):
            checked("resolve 5.0 { DivideByZero {} }")

    def test_nested_handler_cannot_discharge_another_possible_path(self):
        source = ("sig f() -> Unit {failure {FloatOverflow,FloatUnderflow}} func f() { "
                  "resolve div(1.0,0.0) {FloatOverflow { "
                  "resolve div(2.0,0.0) {DivideByZero {}} }} }")
        with self.assertRaisesRegex(TypecheckError, "undeclared failures: DivideByZero"):
            checked(source)
