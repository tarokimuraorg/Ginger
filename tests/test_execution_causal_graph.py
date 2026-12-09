import unittest

from ginger.core.failure_spec import FailureId
from ginger.pipeline import run
from ginger.runtime.causal_graph import CausalEdge
from ginger.runtime.context import RuntimeContext
from ginger.runtime.failures import FailureStatus
from ginger.runtime.results import ExecutionResult


class ExecutionCausalGraphTests(unittest.TestCase):
    def test_call_nesting_and_repeated_failure_events_are_distinct(self):
        context = RuntimeContext()
        root = context.create_call("<program>")
        first_call = context.create_call("calculate", parent_call_id=root.call_id)
        second_call = context.create_call("calculate", parent_call_id=root.call_id)
        first = context.register_failure(
            FailureId.IntegerOverflow, origin="add", call_id=first_call.call_id)
        second = context.register_failure(
            FailureId.IntegerOverflow, origin="add", call_id=second_call.call_id)

        graph = ExecutionResult.from_context({}, context).causal_graph
        self.assertEqual(
            [node.label for node in graph.call_path(first.event_id)],
            ["<program>", "calculate", "IntegerOverflow at add"])
        self.assertEqual(
            [node.node_id for node in graph.call_path(second.event_id)],
            ["call:1", "call:3", "failure:2"])
        self.assertEqual(graph.cause_chain(first.event_id)[0].node_id, "failure:1")
        self.assertNotIn(
            CausalEdge("failure:1", "failure:2", "causes"), graph.edges)

    def test_explicit_causation_is_not_inferred_from_timing(self):
        context = RuntimeContext()
        frame = context.create_call("handler")
        original = context.register_failure(
            FailureId.DivideByZero, origin="div", call_id=frame.call_id)
        independent = context.register_failure(
            FailureId.IntegerOverflow, origin="add", call_id=frame.call_id)
        created = context.run_handler(original.event_id, lambda: context.register_failure(
            FailureId.IntegerOverflow, origin="handler:add", call_id=frame.call_id))

        graph = ExecutionResult.from_context({}, context).causal_graph
        self.assertEqual(
            [node.node_id for node in graph.cause_chain(created.event_id)],
            ["failure:1", "failure:3"])
        self.assertEqual(
            [node.node_id for node in graph.cause_chain(independent.event_id)],
            ["failure:2"])
        self.assertIn(CausalEdge("failure:1", "failure:3", "causes"), graph.edges)
        self.assertNotIn(CausalEdge("failure:2", "failure:3", "causes"), graph.edges)

    def test_incomplete_statement_distinguishes_direct_cause_from_related_events(self):
        context = RuntimeContext()
        frame = context.create_call("<program>")
        unrelated = context.register_failure(
            FailureId.IntegerOverflow, origin="prior:add", call_id=frame.call_id)
        direct = context.register_failure(
            FailureId.DivideByZero, origin="div", call_id=frame.call_id)
        context.record_incomplete(
            frame.call_id, "<program>", 0, "VarDecl",
            (unrelated.event_id, direct.event_id), cause_event_id=direct.event_id)

        result = ExecutionResult.from_context({}, context)
        graph = result.causal_graph
        self.assertIn(CausalEdge(
            "failure:1", "incomplete:1", "related_to"), graph.edges)
        self.assertIn(CausalEdge(
            "failure:2", "incomplete:1", "prevents_value"), graph.edges)
        self.assertNotIn(CausalEdge(
            "failure:1", "incomplete:1", "prevents_value"), graph.edges)
        with self.assertRaisesRegex(ValueError, "direct cause"):
            context.record_incomplete(
                frame.call_id, "<program>", 1, "VarDecl",
                (unrelated.event_id,), cause_event_id=direct.event_id)

    def test_graph_keeps_resolution_snapshot_and_supports_dot_export(self):
        context = RuntimeContext()
        frame = context.create_call('calculate"test')
        event = context.register_failure(
            FailureId.IntegerOverflow, origin='add"test', call_id=frame.call_id)
        previous = ExecutionResult.from_context({}, context).causal_graph
        context.resolve(event.event_id)
        current = ExecutionResult.from_context({}, context).causal_graph

        self.assertEqual(previous.call_path(1)[-1].status, "unresolved")
        self.assertEqual(current.call_path(1)[-1].status, "resolved")
        self.assertEqual(context.get_event(1).status, FailureStatus.RESOLVED)
        self.assertIn('calculate\\"test', current.to_dot())
        self.assertIn('records_failure', current.to_dot())
        self.assertIn('failure:1', current.to_dot())
        with self.assertRaises(KeyError):
            current.call_path(999)

    def test_program_evaluation_records_direct_missing_value_cause(self):
        result = run("var x: Float = div(1.0, 0.0)")
        self.assertEqual(len(result.failure_history), 1)
        self.assertEqual(result.incomplete_statements[0].cause_event_id, 1)
        self.assertIn(
            CausalEdge("failure:1", "incomplete:1", "prevents_value"),
            result.causal_graph.edges)
        self.assertEqual(
            [node.kind for node in result.causal_graph.call_path(1)],
            ["call", "failure"])


if __name__ == "__main__":
    unittest.main()
