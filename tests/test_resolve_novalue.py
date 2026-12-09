import unittest

from ginger.errors import TypecheckError
from ginger.pipeline import compile, run
from ginger.runtime.failures import FailureStatus


class ResolveNoValueTests(unittest.TestCase):
    overflow = "add<Int>(9007199254740991, 1)"

    def program(self, handler="x = p", *, declared="", locals="", argument=None):
        return f"""
            sig f(Int) -> Int {{ {declared} }}
            func f(p: Int) {{
                {locals}
                var x: Int = {self.overflow}
                resolve x {{ IntegerOverflow {{ {handler} }} }}
                return 0
            }}
            var y: Int = f({argument or self.overflow})
        """

    def test_unproven_replacement(self):
        for handler, locals in (
            ("x = p", ""),
            ("x = replacement", "var replacement: Int = p"),
            ("x = replacement", "var replacement: Int = 0 replacement = p"),
            ("resolve x { IntegerOverflow { x = replacement } }", "var replacement: Int = p"),
            ("x = identity(p)", ""),
        ):
            source = "sig identity(Int) -> Int {} func identity(i: Int) { return i } " + self.program(
                handler, locals=locals)
            with self.subTest(handler=handler, locals=locals), self.assertRaisesRegex(
                    TypecheckError, "undeclared failures: IntegerOverflow"):
                compile(source)

    def test_parameter_write_depends_on_actual_value(self):
        for arg, statuses in (
            ("1", [FailureStatus.RESOLVED]),
            (self.overflow, [FailureStatus.UNRESOLVED, FailureStatus.UNRESOLVED]),
        ):
            with self.subTest(arg=arg):
                result = run(self.program(declared="failure { IntegerOverflow }", argument=arg))
                self.assertIsNone(result.contract_violation)
                self.assertEqual([e.status for e in result.failure_history], statuses)
                self.assertEqual(len({e.event_id for e in result.failure_history}), len(statuses))

    def test_snapshot_of_known_value(self):
        for rhs in ("0", "copy"):
            result = run(self.program("x = " + rhs, argument="1",
                locals="var a: Int = 0 let copy: Int = a a = p"))
            self.assertIsNone(result.contract_violation)
            self.assertFalse(result.unresolved_events)
            event, = result.failure_history
            self.assertEqual(event.status, FailureStatus.RESOLVED)

    def test_independent_handlers(self):
        source = """
            sig f(Float) -> Float { failure { FloatUnderflow } }
            func f(p: Float) {
                var x: Float = div(1.0, 0.0)
                resolve x { DivideByZero { x = 0.0 } FloatOverflow { x = p } }
                return 0.0
            }
        """
        with self.assertRaisesRegex(TypecheckError, "undeclared failures: FloatOverflow;"):
            compile(source)

    def test_force_with_latent_failure(self):
        source = "sigtype Deferred() -> Int { failure {IntegerOverflow} } " + self.program(
            "x = force(t)", locals=f"let t: Thunk<Deferred> = thunk({self.overflow})",
            declared="failure {IntegerOverflow}", argument="1")
        result = run(source)
        self.assertIsNone(result.contract_violation)
        original, forced = result.unresolved_events
        self.assertEqual(forced.caused_by, original.event_id)

    def test_force_keeps_original_failure_in_contract(self):
        source = """
            sigtype Deferred() -> Float { failure {FloatOverflow, FloatUnderflow} }
            sig f(Thunk<Deferred>) -> Float { failure {FloatOverflow, FloatUnderflow} }
            func f(t: Thunk<Deferred>) {
                var x: Float = div(1.0, 0.0)
                resolve x { DivideByZero { x = force(t) } }
                return 0.0
            }
        """
        with self.assertRaisesRegex(TypecheckError, "undeclared failures: DivideByZero;"):
            compile(source)

    def test_final_binding_controls_recovery(self):
        unresolved, resolved = FailureStatus.UNRESOLVED, FailureStatus.RESOLVED
        nested = "resolve x { IntegerOverflow { x = 1 } }"
        for handler, guaranteed, final_if_failed in (
            ("", False, unresolved),
            ("x = 0", True, resolved),
            ("x = 0 x = 1", True, resolved),
            ("x = 0 x = p", False, unresolved),
            ("x = p x = 0", True, resolved),
            ("x = p", False, unresolved),
            ("x = 0 var copy: Int = p x = copy", False, unresolved),
            ("x = p var other: Int = 1", False, unresolved),
            ("x = 1 var other: Int = p", True, resolved),
            (nested + " x = x", True, resolved),
            (nested + " x = p", False, unresolved),
        ):
            with self.subTest(handler=handler):
                declaration = "" if guaranteed else "failure {IntegerOverflow}"
                if not guaranteed:
                    with self.assertRaisesRegex(TypecheckError, "undeclared failures: IntegerOverflow"):
                        compile(self.program(handler))
                for arg, expected in (
                    (self.overflow, [unresolved, final_if_failed]),
                    ("7", [resolved if handler else unresolved]),
                ):
                    result = run(self.program(handler, declared=declaration, argument=arg))
                    self.assertIsNone(result.contract_violation)
                    self.assertIsNone(result.value_contract_violation)
                    self.assertEqual([e.status for e in result.failure_history], expected)
                    self.assertEqual(result.environment["y"].value, 0)

    def test_final_target_value_does_not_resolve_independent_handler_failures(self):
        # Two fresh same-kind failures inside a handler are not the original
        # target failure. A successful final x only discharges event #1.
        signature = "sig f() -> Int { failure { IntegerOverflow } }"
        body = """
            func f() {
                var x: Int = add<Int>(9007199254740991, 1)
                resolve x { IntegerOverflow {
                    x = 0
                    var side: Int = add<Int>(9007199254740991, 1)
                    var other: Int = add<Int>(9007199254740991, 1)
                } }
                return x
            }
            var y: Int = f()
        """
        with self.assertRaisesRegex(TypecheckError, "undeclared failures: IntegerOverflow"):
            compile("sig f() -> Int {} " + body)
        result = run(signature + body)
        self.assertIsNone(result.contract_violation)
        self.assertEqual(result.environment["y"].value, 0)
        self.assertEqual(
            [event.status for event in result.failure_history],
            [FailureStatus.RESOLVED, FailureStatus.UNRESOLVED,
             FailureStatus.UNRESOLVED])
        self.assertEqual(
            [event.caused_by for event in result.failure_history],
            [None, 1, 1])
        self.assertEqual(
            [event.event_id for event in result.unresolved_events],
            [2, 3])

    def test_final_force_of_captured_parameter(self):
        for argument, expected in (
            ("8", [FailureStatus.RESOLVED]),
            (self.overflow, [FailureStatus.UNRESOLVED] * 2),
        ):
            source = "sigtype Deferred() -> Int {} " + self.program(
                "x = 0 x = force(t)", declared="failure {IntegerOverflow}",
                locals="let t: Thunk<Deferred> = thunk(p)", argument=argument)
            result = run(source)
            self.assertEqual([e.status for e in result.failure_history], expected)
            self.assertEqual(result.environment["y"].value, 0)

    def test_handler_for_propagated_cause_can_raise_a_fresh_failure(self):
        body = """
            func f(p: Int) {
                var x: Int = p
                resolve x { IntegerOverflow { var other: Int = add<Int>(9007199254740991, 1) } }
                return 0
            }
            var y: Int = f(add<Int>(9007199254740991, 1))
        """
        with self.assertRaisesRegex(TypecheckError, "undeclared failures: IntegerOverflow"):
            compile("sig f(Int) -> Int {} " + body)
        result = run("sig f(Int) -> Int {failure {IntegerOverflow}} " + body)
        original, child = result.unresolved_events
        self.assertEqual(child.caused_by, original.event_id)
        self.assertEqual(result.environment["y"].value, 0)

    def test_undefined_replacement(self):
        with self.assertRaisesRegex(TypecheckError, "unknown identifier 'missing'"):
            compile(self.program("x = 0 x = missing", declared="failure {IntegerOverflow}"))

    def test_alternative_handlers_keep_their_own_final_value(self):
        source = """
            sig f(Float,Float) -> Float { failure {FloatOverflow,FloatUnderflow} }
            func f(d: Float, p: Float) {
                var x: Float = div(1e308, d)
                resolve x {
                    DivideByZero { x = p x = 1.0 }
                    FloatOverflow { x = 1.0 x = p }
                }
                return x
            }
        """
        for divisor, expected in (("0.0", FailureStatus.RESOLVED),
                                  ("1e-308", FailureStatus.UNRESOLVED)):
            with self.subTest(divisor=divisor):
                result = run(source + f"var y: Float = f({divisor}, div(1.0, 0.0))")
                caller, internal = result.failure_history
                self.assertEqual(caller.status, FailureStatus.UNRESOLVED)
                self.assertEqual(internal.status, expected)
                self.assertIsNone(result.contract_violation)
                if expected is FailureStatus.RESOLVED:
                    self.assertEqual(result.environment["y"].value, 1.0)
                else:
                    self.assertEqual(result.environment["y"].cause_event_id, caller.event_id)

    def test_fresh_and_propagated_overflow_in_same_function(self):
        declarations = """
            sigtype D() -> Int {}
            sig identity(Int) -> Int {}
            func identity(i: Int) { return i }
            sig first<T>(T,T) -> T {}
            func first(left: T, right: T) { return left }
        """
        for handler in (
            "x = p x = x",
            "let copy: Int = p x = copy",
            "let a: Int = p let b: Int = a x = b",
            "resolve x { IntegerOverflow { x = p } } x = x",
            "x = p resolve x { IntegerOverflow { x = x } } x = x",
            "var a: Int = p let copy: Int = a a = 0 x = copy",
            "var a: Int = p let t: Thunk<D> = thunk(a) a = 0 x = force(t)",
            "x = identity(p)",
            "x = first<Int>(right:0, left:p)",
        ):
            function = f"""
                sig f(Int) -> Int {{}}
                func f(p: Int) {{
                    var x: Int = add<Int>(p, 1)
                    resolve x {{ IntegerOverflow {{ {handler} }} }}
                    return x
                }}
            """
            for argument, status in (("9007199254740991", FailureStatus.RESOLVED),
                                     (self.overflow, FailureStatus.UNRESOLVED)):
                with self.subTest(handler=handler, argument=argument):
                    result = run(declarations + function + f"var y: Int = f({argument})")
                    self.assertIsNone(result.contract_violation)
                    event, = result.failure_history
                    self.assertEqual(event.status, status)
                    if status is FailureStatus.RESOLVED:
                        self.assertEqual(result.environment["y"].value, 9007199254740991)
                    else:
                        self.assertEqual(result.environment["y"].cause_event_id, event.event_id)

    def test_force_snapshot_in_recovery(self):
        prefix = "sigtype D() -> Int {} "
        result = run(prefix + self.program("let t: Thunk<D> = thunk(0) x = force(t)"))
        self.assertIsNone(result.contract_violation)
        caller, original = result.failure_history
        self.assertNotEqual(caller.event_id, original.event_id)
        self.assertEqual(caller.status, FailureStatus.UNRESOLVED)
        self.assertEqual(original.status, FailureStatus.RESOLVED)
        with self.assertRaisesRegex(TypecheckError, "undeclared failures: IntegerOverflow"):
            compile(prefix + self.program("let t: Thunk<D> = thunk(p) x = force(t)"))

    def test_outer_proof_cannot_discharge_independent_nested_write(self):
        source = self.program(
            f"var other: Int = {self.overflow} "
            "resolve other { IntegerOverflow { other = p } } x = p",
        ).replace("var x: Int = " + self.overflow, "var x: Int = add<Int>(p, 1)")
        with self.assertRaisesRegex(TypecheckError, "undeclared failures: IntegerOverflow"):
            compile(source)
