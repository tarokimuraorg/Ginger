import unittest
from unittest.mock import Mock, patch

from ginger.builtin import BUILTINS
from ginger.core.failure_spec import FailureId
from ginger.pipeline import run
from ginger.runtime.failures import FailureStatus, RaisedFailure


class ResultPropagationTests(unittest.TestCase):
    def test_recover_same_event_across_undeclared_function(self):
        result = run("""
            sig calculate(Float) -> Float {}
            func calculate(x: Float) { return div(x, 0.0) }
            sig process(Float) -> Float { failure { DivideByZero } }
            func process(x: Float) { return calculate(x) }
            var x: Float = resolve process(5.0) { DivideByZero { return 1.0 } }
        """)
        self.assertEqual(result.environment["x"].value, 1.0)
        event, = result.failure_history
        frames = list(result.call_frames.values())
        self.assertEqual([f.function_name for f in frames], ["<program>", "process", "calculate"])
        self.assertEqual([f.pending_event_ids for f in frames], [(event.event_id,)] * 3)
        self.assertEqual((event.call_id, event.origin, event.status),
                         (frames[-1].call_id, "core.float.div", FailureStatus.RESOLVED))
        self.assertEqual(result.value_recoveries[0].failure_event_id, event.event_id)

    def test_argument_failure_skips_later_arguments_and_callee(self):
        result = run("""
            sig process(Float, Float, Float) -> Float { failure { DivideByZero } }
            func process(a: Float, b: Float, c: Float) { return a }
            sig later() -> Float {}
            func later() { return 9.0 }
            var x: Float = resolve process(resolve div(2.0,0.0) { DivideByZero { return 4.0 } }, div(1.0,0.0), later()) { DivideByZero { return 7.0 } }
        """)
        self.assertEqual(result.environment["x"].value, 7.0)
        self.assertEqual([r.failure_event_id for r in result.value_recoveries], [1, 2])
        self.assertEqual([f.function_name for f in result.call_frames.values()], ["<program>"])
        self.assertEqual(result.unresolved_events, ())

    def test_unmatched_handler_propagates_and_success_skips_handler(self):
        result = run("""
            sig relay(Float) -> Float { failure { DivideByZero } }
            func relay(x: Float) {
                return resolve div(4.0,x) { FloatOverflow { return 8.0 } }
            }
            let normal: Float = resolve relay(2.0) { DivideByZero { return 3.0 } }
            let recovered: Float = resolve relay(0.0) { DivideByZero { return 3.0 } }
        """)
        self.assertEqual(result.environment["normal"].value, 2.0)
        self.assertEqual(result.environment["recovered"].value, 3.0)
        event, = result.failure_history
        self.assertEqual(event.origin, "core.float.div")
        recovery, = result.value_recoveries
        self.assertEqual(recovery.failure_event_id, event.event_id)

    def test_outer_handler_recovers_failure_from_inner_handler(self):
        result = run("""
            sig retry() -> Float { failure { DivideByZero } }
            func retry() {
                return resolve div(1.0,0.0) {
                    DivideByZero { return div(2.0,0.0) }
                }
            }
            var x: Float = resolve retry() { DivideByZero { return 3.0 } }
        """)
        self.assertEqual(result.environment["x"].value, 3.0)
        original, retry = result.failure_history
        self.assertEqual(retry.caused_by, original.event_id)
        self.assertEqual(result.unresolved_events, (original,))
        self.assertEqual(result.value_recoveries[0].failure_event_id, retry.event_id)

    def test_force_propagates_undeclared_builtin_event_to_outer_handler(self):
        printer = Mock(side_effect=[RaisedFailure(FailureId.IOErr), None])
        with patch.dict(BUILTINS, {"core.int.print": printer}):
            result = run("""
                sigtype Saved() -> Unit {}
                sig process(Thunk<Saved>) -> Unit { failure { IOErr } }
                func process(t: Thunk<Saved>) { force(t) print<Int>(2) }
                let t: Thunk<Saved> = thunk(print<Int>(1))
                resolve process(t) { IOErr { print<Int>(3) } }
            """)
        self.assertEqual([call.args for call in printer.call_args_list], [(1,), (3,)])
        event, = result.failure_history
        self.assertEqual((event.failure_id, event.status), (FailureId.IOErr, FailureStatus.RESOLVED))

    def test_host_errors_and_invalid_values_do_not_enter_handler(self):
        source = 'var x: Float = resolve div(1.0,2.0) { DivideByZero { return 7.0 } }'
        with patch.dict(BUILTINS, {"core.float.div": Mock(side_effect=RuntimeError("host error"))}):
            with self.assertRaisesRegex(RuntimeError, "host error"):
                run(source)
        with patch.dict(BUILTINS, {"core.float.div": Mock(side_effect=RaisedFailure("InvalidFailure"))}):
            with self.assertRaises(ValueError):
                run(source)
        with patch.dict(BUILTINS, {"core.float.div": Mock(return_value=True)}):
            result = run(source)
        self.assertEqual(result.value_contract_violation.reason, "wrong_python_type")
        self.assertEqual(result.failure_history, ())
        self.assertNotIn("x", result.environment)
