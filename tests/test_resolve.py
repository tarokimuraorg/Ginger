import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

import ginger.eval as evaluator
from ginger.builtin import BUILTINS
from ginger.core.failure_spec import EMPTY_FAILURES, FailureId
from ginger.errors import EvalError, TypecheckError
from ginger.lower import lower_program
from internal_declarations import parse
from ginger.runtime.context import RuntimeContext
from ginger.runtime.failures import FailureStatus, RaisedFailure
from ginger.runtime.thunk import ThunkValue
from test_failure_contract import checked, recorded


OVERFLOW = 'var x: Int = add<Int>(9007199254740991,1)\n'
DIVISION = 'var x: Float = div(1.0,0.0)\n'
THREE_FAILURES = ('sig risky() -> Float { failure { IntegerOverflow, DivideByZero, FloatOverflow, FloatUnderflow } }\n'
                'func risky() { return div(1.0,0.0) }\n'
                'var x: Float = risky()\n')


class ResolveTests(unittest.TestCase):
    def run_source(self, source):
        return recorded(checked(source)[0])

    def public_result(self, source):
        stream = io.StringIO()
        with redirect_stdout(stream):
            result = evaluator.eval_program(checked(source)[0])
        return result, stream.getvalue()

    def warning_messages(self, source):
        return [d.message for d in checked(source)[1] if d.code == 'UNHANDLED_FAILURES']

    def test_parser_uses_target_and_existing_statement_blocks(self):
        from ginger.ast import CallExpr, BlockStmt, ResolveHandler, ResolveStmt, ExprStmt
        statement, = lower_program(parse(
            'resolve add<Int>(1,2) { IntegerOverflow { print<Int>(0) } }')).items
        self.assertIsInstance(statement, ResolveStmt)
        self.assertIsInstance(statement.expr, CallExpr)
        self.assertEqual(statement.expr.callee, 'add')
        handler, = statement.handlers
        self.assertIsInstance(handler, ResolveHandler)
        self.assertEqual(handler.failure_name, 'IntegerOverflow')
        self.assertIsInstance(handler.body, BlockStmt)
        self.assertIsInstance(handler.body.stmts[0], ExprStmt)

    def test_successful_value_skips_handler(self):
        env, context, stdout = self.run_source(
            'var x: Int = resolve add<Int>(1,2) { IntegerOverflow { print<Int>(999) return 0 } } print<Int>(x)')
        self.assertEqual(stdout, '3\n')
        self.assertEqual(env['x'].value, 3)
        self.assertEqual(context.failure_history, ())

    def test_successful_expression_does_not_process_other_events(self):
        _, context, stdout = self.run_source(
            'add<Int>(9007199254740991,1) resolve add<Int>(1,2) { IntegerOverflow { print<Int>(999) } }')
        self.assertEqual(stdout, '')
        event, = context.failure_history
        self.assertEqual(event.status, FailureStatus.UNRESOLVED)

    def test_successful_function_result_with_pending_failure_is_no_op(self):
        _, context, stdout = self.run_source(
            'sig f() -> Int { failure { IntegerOverflow } } '
            'func f() { add<Int>(9007199254740991,1) return 3 } '
            'resolve f() { IntegerOverflow { print<Int>(999) } }')
        self.assertEqual(stdout, '999\n')
        self.assertEqual(context.failure_history[0].status, FailureStatus.RESOLVED)

    def test_unit_with_pending_failure_is_no_op(self):
        _, context, stdout = self.run_source(
            'sig f() -> Unit { failure { DivideByZero, FloatOverflow, FloatUnderflow } } '
            'func f() { div(1.0,0.0) } resolve f() { DivideByZero { print<Int>(999) } } print<Int>(3)')
        self.assertEqual(stdout, '999\n3\n')
        self.assertEqual(context.failure_history[0].status, FailureStatus.RESOLVED)

    def test_unit_recovery_counts_as_valid_binding(self):
        prefix = "sig save() -> Unit { failure { IOErr } builtin test.save } "
        with patch.dict(BUILTINS, {"test.save": Mock(side_effect=RaisedFailure(FailureId.IOErr))}):
            result, out = self.public_result(prefix + "var x: Unit = resolve save() { IOErr { return print<Int>(2) } }")
        self.assertEqual(out, "2\n")
        self.assertIsNone(result.environment["x"].value)
        self.assertFalse(result.unresolved_events)
        self.assertEqual(len(result.value_recoveries), 1)

    def test_matching_failure_recovers_value_and_preserves_public_history(self):
        result, out = self.public_result(
            "var x: Int = resolve add<Int>(9007199254740991,1) { IntegerOverflow { return 0 } } print<Int>(x)")
        self.assertEqual(out, "0\n")
        event, = result.failure_history
        self.assertEqual(event.failure_id, FailureId.IntegerOverflow)
        self.assertEqual(event.status, FailureStatus.RESOLVED)
        self.assertEqual(result.call_frames[1].pending_event_ids, (event.event_id,))
        self.assertEqual(result.value_recoveries[0].failure_event_id, event.event_id)

    def test_only_matching_handler_runs_with_widened_result(self):
        for operand, expected in (("div(1.0,0.0)", 4.0), ("div(1e308,1e-308)", 2.0)):
            result, _ = self.public_result(f"var x: Float = resolve {operand} "
                "{ DivideByZero { return 4 } FloatOverflow { return 2 } }")
            self.assertEqual(result.environment["x"].value, expected)
            self.assertIs(type(result.environment["x"].value), float)
            self.assertFalse(result.unresolved_events)

    def test_partial_statement_resolve_and_continuation(self):
        for failure, out, status in (("DivideByZero", "1\n3\n", "resolved"),
                                     ("FloatOverflow", "3\n", "unresolved")):
            result, stdout = self.public_result(
                f"resolve div(1.0,0.0) {{ {failure} {{ print<Int>(1) }} }} print<Int>(3)")
            self.assertEqual(stdout, out)
            self.assertEqual(result.failure_history[0].status.value, status)
            self.assertFalse(result.value_recoveries)

    def test_first_pending_event_is_not_direct_return_or_argument_cause(self):
        declarations = ("sig prior() -> Int { failure { IntegerOverflow } } "
                        "func prior() { add<Int>(9007199254740991,1) return 2 } ")
        for target in ("add<Int>(prior(),9007199254740991)", "add<Int>(prior(),add<Int>(9007199254740991,2))"):
            result, _ = self.public_result(declarations + f"var x: Int = resolve {target} "
                                          "{ IntegerOverflow { return 4 } }")
            event, = result.failure_history
            self.assertEqual(event.status, FailureStatus.RESOLVED)
            self.assertEqual(event.call_id, 2)
            self.assertEqual(result.environment["x"].value, 4)

    def test_duplicate_handler_failure_is_rejected(self):
        with self.assertRaises(TypecheckError):
            checked('resolve add<Int>(1,2) { IntegerOverflow {} IntegerOverflow {} }')

    def test_unknown_never_and_failureset_handlers_are_rejected(self):
        prefix = 'failureset CalculationFailure { IntegerOverflow, DivideByZero }\n'
        for failure in ('UnknownFailure', 'Never', 'CalculationFailure'):
            with self.subTest(failure=failure), self.assertRaises(TypecheckError):
                checked(prefix + f'resolve add<Int>(1,2) {{ {failure} {{ }} }}')

    def test_invalid_targets_are_rejected(self):
        sources = [
            'resolve x { IntegerOverflow { x = 0 } }',
            'let x: Int = add<Int>(9007199254740991,1)\n'
            'resolve x { IntegerOverflow { print<Int>(0) } }',
            'resolve x { IntegerOverflow { x = 0 } }\n' + OVERFLOW,
        ]
        for source in sources:
            with self.subTest(source=source), self.assertRaisesRegex(SyntaxError, "binding resolve"):
                checked(source)

    def test_ineligible_known_failure_is_rejected(self):
        with self.assertRaises(TypecheckError):
            checked('resolve add<Int>(1,2) { DivideByZero {} }')

    def test_handler_effects_do_not_extend_target_eligibility(self):
        with self.assertRaisesRegex(TypecheckError, "does not declare DivideByZero"):
            checked("resolve add<Int>(1,2) { IntegerOverflow { div(1.0,0.0) } DivideByZero {} }")

    def test_handler_checks_mutability_and_types(self):
        for body, error in (("var x: Int = 1 x = 1.0", "type mismatch"),
                            ("let y: Int = 1 y = 2", "immutable")):
            with self.subTest(body=body), self.assertRaisesRegex(TypecheckError, error):
                checked(f"resolve add<Int>(1,2) {{ IntegerOverflow {{ {body} }} }}")

    def test_static_warnings_are_scoped_to_the_target_and_handler(self):
        target = "resolve div(1.0,0.0) { DivideByZero {} }"
        partial = "unhandled failures: FloatOverflow, FloatUnderflow"
        full = "unhandled failures: DivideByZero, FloatOverflow, FloatUnderflow"
        for source, warnings in ((target, [partial]), ("div(2.0,0.0) " + target, [full, partial]),
                                 (target + " div(2.0,0.0)", [partial, full]),
                                 ("resolve add<Int>(1,2) {IntegerOverflow {}}", []),
                                 ("resolve add<Int>(1,2) {IntegerOverflow {div(1.0,0.0)}}", [full])):
            with self.subTest(source=source):
                self.assertEqual(self.warning_messages(source), warnings)

    def test_fatal_handler_initializer_retains_both_events(self):
        source = ("sig ioFail() -> Int { failure { IOErr } builtin test.ioFail } "
                  "resolve add<Int>(9007199254740991,1) { IntegerOverflow { let x: Int = ioFail() } } "
                  "print<Int>(3)")
        fail = Mock(side_effect=RaisedFailure(FailureId.IOErr))
        with patch.dict(BUILTINS, {"test.ioFail": fail}):
            result, out = self.public_result(source)
        fail.assert_called_once_with()
        self.assertEqual(out, "3\n")
        original, child = result.unresolved_events
        self.assertEqual(child.caused_by, original.event_id)
        self.assertEqual(result.incomplete_statements[-1].cause_event_id, child.event_id)
        self.assertEqual(result.incomplete_statements[-1].related_event_ids, (original.event_id, child.event_id))

    def test_handler_same_failure_is_independent_and_handler_scope_ends(self):
        expr = "add<Int>(9007199254740991,1)"
        result, out = self.public_result(f"resolve {expr} {{ IntegerOverflow {{ {expr} print<Int>(1) }} }} {expr}")
        self.assertEqual(out, "")
        original, child, later = result.failure_history
        self.assertEqual(result.unresolved_events, (original, child, later))
        self.assertEqual(child.caused_by, original.event_id)
        self.assertIsNone(later.caused_by)
        self.assertFalse(result.value_recoveries)

    def test_delayed_division_keeps_latent_contract_and_event_identity(self):
        result, out = self.public_result(
            "sigtype Deferred() -> Float {failure {DivideByZero,FloatOverflow,FloatUnderflow}} "
            "var t: Thunk<Deferred> = thunk(div(1.0,0.0)) "
            "var x: Float = resolve force(t) { DivideByZero { return 0 } } print<Float>(x) force(t)")
        self.assertEqual(out, "0.0\n")
        self.assertEqual(result.environment["t"].value.potential_failure_contract,
                         frozenset({FailureId.DivideByZero, FailureId.FloatOverflow, FailureId.FloatUnderflow}))
        self.assertEqual([e.event_id for e in result.unresolved_events], [2])
        self.assertEqual(result.value_recoveries[0].failure_event_id, 1)

    def test_fatal_initializer_builtin_violation_does_not_enter_resolve(self):
        source = ('sig raw() -> Int { failure { IntegerOverflow } builtin test.raw }\n'
                  'var x: Int = resolve raw() { IntegerOverflow { print<Int>(2) return 0 } }\nprint<Int>(3)')
        printer = Mock()
        with patch.dict(BUILTINS, {'test.raw': Mock(side_effect=RaisedFailure(FailureId.IOErr)),
                                  'core.int.print': printer}):
            result, stdout = self.public_result(source)
        printer.assert_not_called()
        self.assertEqual(stdout, '')
        self.assertNotIn('x', result.environment)
        event, = result.failure_history
        self.assertEqual(event.failure_id, FailureId.IOErr)
        self.assertEqual(result.missing_value_error.cause_event_id, event.event_id)
        self.assertIsNone(result.contract_violation)

    def test_fatal_function_boundary_violation_does_not_enter_resolve(self):
        original = evaluator.eval_user_func
        def stale(name, args, syms, env, resolved):
            syms.sig_failures[name] = EMPTY_FAILURES
            return original(name, args, syms, env, resolved)
        with patch('ginger.eval.eval_user_func', side_effect=stale):
            result, stdout = self.public_result(
                'sig f() -> Int { failure { IntegerOverflow } }\n'
                'func f() { return add<Int>(9007199254740991,1) }\nvar x: Int = resolve f() '
                '{ IntegerOverflow { print<Int>(2) return 0 } }\nprint<Int>(3)')
        self.assertEqual(stdout, '2\n3\n')
        self.assertEqual(result.environment['x'].value, 0)
        self.assertIsNone(result.contract_violation)
        self.assertEqual(result.unresolved_events, ())

    def test_fatal_handler_errors_keep_original_unresolved_and_restore_context(self):
        source = 'resolve add<Int>(9007199254740991,1) { IntegerOverflow { print<Int>(2) } }\nprint<Int>(3)'
        for error in (RaisedFailure(FailureId.IOErr), EvalError('bug'), TypeError('bug'),
                      KeyError('bug'), AssertionError('bug')):
            with self.subTest(error=error):
                context, env = RuntimeContext(), {}
                printer = Mock(side_effect=error)
                expected = type(error)
                with patch.dict(BUILTINS, {'core.int.print': printer}):
                    if isinstance(error, RaisedFailure):
                        evaluator._eval_program_with_context(checked(source)[0], context, env)
                        self.assertEqual([e.caused_by for e in context.failure_history], [None, 1, None])
                    else:
                        with self.assertRaises(expected):
                            evaluator._eval_program_with_context(checked(source)[0], context, env)
                        printer.assert_called_once_with(2)
                self.assertNotIn('x', env)
                self.assertEqual(len(context.failure_history), 3 if isinstance(error, RaisedFailure) else 1)
                self.assertEqual(context.failure_history[0].status, FailureStatus.UNRESOLVED)
                self.assertIsNone(context.current_call_id)
                with context.call('later') as frame:
                    new = context.register_failure(FailureId.IOErr, origin='later', call_id=frame.call_id)
                self.assertIsNone(new.caused_by)

    def test_python_initializer_errors_are_not_failure_events(self):
        for error in (EvalError('bug'), ZeroDivisionError('bug'), TypeError('bug')):
            with self.subTest(error=error):
                context, env = RuntimeContext(), {}
                printer = Mock()
                broken = Mock(side_effect=error)
                source = ('sig broken() -> Int { failure { IntegerOverflow } builtin test.broken }\n'
                          'var x: Int = resolve broken() '
                          '{ IntegerOverflow { print<Int>(2) return 0 } }')
                with patch.dict(BUILTINS, {'test.broken': broken, 'core.int.print': printer}), \
                        self.assertRaises(type(error)) as caught:
                    evaluator._eval_program_with_context(checked(source)[0], context, env)
                self.assertIs(caught.exception, error)
                printer.assert_not_called()
                self.assertEqual(context.failure_history, ())
                self.assertNotIn('x', env)


class RemovedSyntaxTests(unittest.TestCase):
    def test_try_and_catch_sources_are_rejected_with_migration_hint(self):
        sources = [
            'try print<Float>(div(1.0,0.0))\ncatch DivideByZero print<Float>(0)',
            'catch IntegerOverflow print<Float>(0)',
            'sig f() -> Unit {}\nfunc f() { try print<Int>(1) }',
            'sig f() -> Unit {}\nfunc f() { catch IntegerOverflow print<Float>(0) }',
            'resolve add<Int>(1,2) { IntegerOverflow { try print<Int>(1) } }',
            'resolve add<Int>(1,2) { IntegerOverflow { catch IntegerOverflow print<Int>(1) } }',
        ]
        for source in sources:
            with self.subTest(source=source), self.assertRaisesRegex(
                    SyntaxError, 'try/catch has been removed; use resolve <expression>'):
                checked(source)

    def test_removed_keywords_cannot_be_reused_as_identifiers(self):
        for keyword in ('try', 'catch'):
            sources = [
                f'var {keyword}: Int = 1',
                f'let {keyword}: Int = 1',
                f'sig {keyword}() -> Unit {{}}',
                f'func {keyword}() {{}}',
                f'sig f(Int) -> Int {{}}\nfunc f({keyword}: Int) {{ return 1 }}',
                f'var x: Int = {keyword}',
            ]
            for source in sources:
                with self.subTest(source=source), self.assertRaises(SyntaxError):
                    parse(source)


class AssignmentRecoveryTests(unittest.TestCase):
    public_result = ResolveTests.public_result
    warning_messages = ResolveTests.warning_messages

    def test_old_value_visible_during_recovery_and_preserved_on_fatal_exit(self):
        for fallback, expected, statuses in (
            ("return x", 10.0, ["resolved"]),
            ("return 1", 1.0, ["resolved"]),
            ("return div(1.0,0.0)", 10.0, ["unresolved", "unresolved"]),
        ):
            with self.subTest(fallback=fallback):
                source = ("var x: Float = 10.0 x = resolve mul<Float>(1e308,1e308) "
                          f"{{ FloatOverflow {{ {fallback} }} }}")
                result, _ = self.public_result(source)
                self.assertEqual(result.environment["x"].value, expected)
                self.assertEqual([e.status.value for e in result.failure_history], statuses)
                if result.missing_value_error:
                    self.assertEqual(result.missing_value_error.cause_event_id, 2)
                    self.assertEqual(result.failure_history[1].caused_by, 1)

    def test_later_write_does_not_select_prior_overflow_or_clear_history(self):
        source = ("var x: Float = 10.0 mul<Float>(1e308,1e308) x = 20.0 "
                  "resolve div(1.0,0.0) { FloatOverflow { print<Int>(999) } }")
        result, out = self.public_result(source)
        self.assertEqual(out, "")
        self.assertEqual(result.environment["x"].value, 20.0)
        self.assertEqual([e.failure_id for e in result.unresolved_events],
                         [FailureId.FloatOverflow, FailureId.DivideByZero])
        self.assertFalse(result.value_recoveries)

    def test_same_failure_events_and_warnings_are_separate(self):
        source = ("add<Int>(9007199254740991,1) "
                  "resolve add<Int>(9007199254740991,2) { IntegerOverflow {} }")
        result, _ = self.public_result(source)
        older, later = result.failure_history
        self.assertNotEqual(older.event_id, later.event_id)
        self.assertEqual(result.unresolved_events, (older,))
        self.assertEqual(self.warning_messages(source), ["unhandled failures: IntegerOverflow"])

    def test_later_handler_cannot_recover_failed_write(self):
        result, out = self.public_result(
            "var x: Float = 10.0 x = div(1.0,0.0) "
            "resolve div(2.0,0.0) { DivideByZero { print<Int>(999) } }")
        self.assertEqual(out, "")
        self.assertEqual(result.environment["x"].value, 10.0)
        self.assertEqual(result.missing_value_error.cause_event_id, 1)
        self.assertEqual(len(result.failure_history), 1)

    def test_argument_and_return_stop_at_distinct_boundaries(self):
        prefix = ("sig calculate(Float, Float) -> Float { failure { DivideByZero, FloatOverflow, FloatUnderflow } } "
                  "func calculate(a: Float, b: Float) { print<Int>(77) return div(a,b) } var x: Float = 10.0 ")
        for expr, failure, out in (("calculate(mul<Float>(1e308,1e308),1)", "FloatOverflow", ""),
                                   ("calculate(1,0)", "DivideByZero", "77\n")):
            with self.subTest(expr=expr):
                result, stdout = self.public_result(prefix + f"x = resolve {expr} {{ {failure} {{ return 1 }} }}")
                self.assertEqual(stdout, out)
                self.assertIsNone(result.missing_value_error)
                self.assertEqual(result.environment["x"].value, 1.0)
                self.assertEqual(result.failure_history[0].failure_id.value, failure)

    def test_force_assignment_and_thunk_snapshot(self):
        source = ("sigtype CheckedInt() -> Int { failure { IntegerOverflow } } "
                  "var t: Thunk<CheckedInt> = thunk(add<Int>(9007199254740991,1)) "
                  "force(t) var x: Int = 10 x = resolve force(t) { IntegerOverflow { return 1 } }")
        result, _ = self.public_result(source)
        self.assertEqual(result.environment["x"].value, 1)
        self.assertIsInstance(result.environment["t"].value, ThunkValue)
        self.assertEqual([e.event_id for e in result.unresolved_events], [1])
        self.assertEqual(result.value_recoveries[0].failure_event_id, 2)

    def test_independent_pending_in_callee_survives_caller_assignment(self):
        result, out = self.public_result(
            "sig f() -> Int { failure { IntegerOverflow } } "
            "func f() { var x: Int = 7 add<Int>(9007199254740991,1) return x } "
            "var x: Int = 0 x = resolve add<Int>(9007199254740991,f()) { IntegerOverflow { return 3 } } "
            "print<Int>(x)")
        self.assertEqual(out, "3\n")
        handled, = result.failure_history
        self.assertEqual(handled.call_id, 2)
        self.assertEqual(result.unresolved_events, ())
        self.assertEqual(result.environment["x"].value, 3)
if __name__ == '__main__':
    unittest.main()
