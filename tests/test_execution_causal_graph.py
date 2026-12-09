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

    def test_handler_context_is_not_mislabelled_as_causation(self):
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
            [node.node_id for node in graph.handling_chain(created.event_id)],
            ["failure:1", "failure:3"])
        self.assertEqual(
            [node.node_id for node in graph.handling_chain(independent.event_id)],
            ["failure:2"])
        self.assertIn(CausalEdge("failure:1", "failure:3", "handling_context"), graph.edges)
        self.assertEqual(
            [node.node_id for node in graph.cause_chain(created.event_id)],
            ["failure:3"])
        self.assertNotIn(CausalEdge("failure:1", "failure:3", "causes"), graph.edges)
        self.assertNotIn(CausalEdge("failure:2", "failure:3", "handling_context"), graph.edges)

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


class CausalDiagnosticTests(unittest.TestCase):
    def test_incomplete_statement_diagnostic_names_direct_cause(self):
        result = run("var x: Float = div(1.0, 0.0)")
        text = result.explain_incomplete(1)
        self.assertIn("Failure #1: DivideByZero", text)
        self.assertIn("Call path: <program>", text)
        self.assertIn("Value required at: <program>[0] VarDecl", text)
        self.assertIn("core.float.div", text)
        with self.assertRaises(KeyError):
            result.explain_incomplete(2)

    def test_uninitialized_read_propagates_causal_missing_value(self):
        # Since PR #108, a missing binding propagates NoValue instead of
        # throwing EvalError. The graph must keep the exact cause and route.
        source = """
sig f() -> Float {
    failure { DivideByZero, FloatOverflow, FloatUnderflow }
}
func f() {
    var x: Float = div(1.0, 0.0)
    return x
}
var result: Float = f()
"""
        result = run(source)
        self.assertIsNone(result.contract_violation)
        self.assertEqual(len(result.failure_history), 1)
        # The local write, the missing return, and the caller's binding
        # are separate incomplete observations of the same failure event.
        self.assertEqual(len(result.incomplete_statements), 3)
        self.assertEqual(result.failed_value_uses, ())
        trace = result.explain_incomplete(3)
        self.assertIn("Failure #1: DivideByZero", trace)
        self.assertIn("Call path: <program> -> f", trace)
        self.assertIn("binding_read: x", trace)
        self.assertIn("Missing-value route:", trace)
        self.assertNotIn("IntegerOverflow", trace)

    def test_contract_violation_can_explain_exact_failure(self):
        import io
        from contextlib import redirect_stderr
        from ginger.cli import report_result
        from ginger.runtime.failures import FailureContractViolation

        context = RuntimeContext()
        frame = context.create_call("unsafe")
        context.register_failure(
            FailureId.IntegerOverflow, origin="core.int.add", call_id=frame.call_id)
        with self.assertRaises(FailureContractViolation):
            context.validate_function_exit(frame.call_id)
        result = ExecutionResult.from_context({}, context)
        stream = io.StringIO()
        with redirect_stderr(stream):
            exit_code = report_result(result)
        self.assertEqual(exit_code, 1)
        self.assertIn("Failure contract violation", stream.getvalue())
        self.assertIn("Failure #1: IntegerOverflow", stream.getvalue())
        self.assertIn("Call path: unsafe", stream.getvalue())

    def test_cli_missing_value_read_is_nonfatal(self):
        import io
        import tempfile
        from contextlib import redirect_stderr
        from pathlib import Path
        from unittest.mock import patch
        from ginger.cli import main

        source = "var x: Float = div(1.0,0.0)\nprint<Float>(x)"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cause.ginger"
            path.write_text(source, encoding="utf-8")
            stream = io.StringIO()
            with patch("sys.argv", ["ginger", "run", str(path)]), redirect_stderr(stream):
                status = main()
        # NoValue is nonfatal; diagnostic traces remain accessible through
        # ExecutionResult, not as a fabricated fatal CLI read error.
        self.assertEqual(status, 0)
        self.assertNotIn("uninitialized binding", stream.getvalue())
        self.assertIn("Failure #1: DivideByZero", run(source).explain_incomplete(2))

    def test_handler_context_diagnostic_does_not_claim_causation(self):
        context = RuntimeContext()
        frame = context.create_call("calculate")
        root = context.register_failure(
            FailureId.DivideByZero, origin="core.float.div", call_id=frame.call_id)
        context.register_failure(
            FailureId.IntegerOverflow, origin="unrelated", call_id=frame.call_id)
        child = context.run_handler(root.event_id, lambda: context.register_failure(
            FailureId.IOErr, origin="io", call_id=frame.call_id))
        text = ExecutionResult.from_context({}, context).explain_failure(child.event_id)
        self.assertIn(
            "Handling context (not a causal claim): failure:1 -> failure:3",
            text)
        self.assertNotIn("Explicit cause chain:", text)
        self.assertNotIn("failure:2", text)



class SourceAwareCausalTraceTests(unittest.TestCase):
    def test_missing_value_read_links_origin_and_transit_by_source_position(self):
        from ginger.eval import _eval_program_with_context
        from ginger.pipeline import compile

        source = "var x: Float = div(1.0, 0.0)\nprint<Float>(x)"
        context = RuntimeContext()
        environment = _eval_program_with_context(compile(source), context, {})
        self.assertEqual(context.failed_value_uses, ())
        reads = [step for step in context.value_flow_steps
                 if step.kind == "binding_read" and step.label == "x"]
        self.assertEqual(len(reads), 1)
        read, = reads
        self.assertEqual(read.source_pos, source.rindex("x)"))
        self.assertEqual(read.failure_event_id, 1)
        self.assertIsNotNone(read.previous_step_id)

        graph = context.causal_graph
        self.assertIn(
            CausalEdge(f"flow:{read.previous_step_id}",
                       f"flow:{read.step_id}", "propagates_to"),
            graph.edges)
        self.assertIn(
            CausalEdge("call:1", f"flow:{read.step_id}", "observes_flow"),
            graph.edges)
        result = ExecutionResult.from_context(environment, context)
        trace = result.explain_incomplete(2)
        self.assertIn("Origin source: line 1, column 16:", trace)
        self.assertIn("binding_read: x", trace)
        self.assertIn("line 2, column 14:", trace)
        self.assertIn("Missing-value route:", trace)
        self.assertIn('line 1, column 16:', graph.to_dot())
        self.assertIn('line 2, column 14:', graph.to_dot())

    def test_operator_lowering_keeps_exact_source_operator_position(self):
        source = "var x: Float = 1.0 / 0.0"
        result = run(source)
        self.assertEqual(len(result.failure_history), 1)
        self.assertEqual(result.failure_history[0].source_pos, source.index("/"))
        trace = result.explain_incomplete(1)
        self.assertIn("Origin source: line 1, column 20:", trace)
        self.assertIn("Value source: line 1, column 1:", trace)

    def test_nested_calls_and_repeated_executions_retain_distinct_locations(self):
        source = """
sig risky() -> Float { failure { DivideByZero, FloatOverflow, FloatUnderflow } }
func risky() { return div(1.0,0.0) }
var a: Float = risky()
var b: Float = risky()
"""
        result = run(source)
        self.assertEqual(len(result.failure_history), 2)
        graph = result.causal_graph
        self.assertEqual(
            [node.label for node in graph.call_path(1)][:-1],
            ["<program>", "risky"])
        self.assertEqual(
            [node.label for node in graph.call_path(2)][:-1],
            ["<program>", "risky"])
        self.assertNotEqual(
            graph.call_path(1)[-2].node_id, graph.call_path(2)[-2].node_id)
        self.assertIn("Origin source: line 3, column 23:", result.explain_failure(1))
        self.assertIn("Origin source: line 3, column 23:", result.explain_failure(2))
        self.assertIn("Value source: line 4, column 1:", result.explain_incomplete(2))
        self.assertIn("Value source: line 5, column 1:", result.explain_incomplete(4))

    def test_source_locations_do_not_change_failure_event_semantic_equality(self):
        left = run("var x: Float = div(1.0,0.0)")
        right = run("var x: Float =  div(1.0,0.0)")
        self.assertNotEqual(
            left.failure_history[0].source_pos, right.failure_history[0].source_pos)
        self.assertEqual(left.failure_history, right.failure_history)

    def test_programmatically_constructed_ast_has_no_fake_source_position(self):
        from ginger.ast import Program, VarDecl, TypeRef, CallExpr, PosArg, FloatLit
        from ginger.eval import eval_program

        expression = CallExpr("div", [PosArg(FloatLit(1.0)), PosArg(FloatLit(0.0))], "pos")
        result = eval_program(Program([VarDecl(True, TypeRef("Float"), "x", expression)]))
        self.assertEqual(len(result.failure_history), 1)
        self.assertNotIn("Origin source:", result.explain_failure(1))

    def test_explicit_resolve_does_not_erase_source_and_causation(self):
        source = """var x: Float = resolve div(1.0,0.0) {
    DivideByZero { return 5.0 }
}"""
        result = run(source)
        self.assertEqual(result.failure_history[0].status, FailureStatus.RESOLVED)
        self.assertIn("Origin source: line 1, column 24:", result.explain_failure(1))
        self.assertEqual(result.failed_value_uses, ())



class CausalReviewRegressionTests(unittest.TestCase):
    def test_handler_failure_is_context_not_proven_cause(self):
        source = """var x: Float = resolve div(1.0,0.0) {
    DivideByZero {
        print<Float>(div(2.0,0.0))
        return 5.0
    }
}"""
        result = run(source)
        graph = result.causal_graph
        self.assertEqual(len(result.failure_history), 2)
        self.assertEqual(
            [node.node_id for node in graph.handling_chain(2)],
            ["failure:1", "failure:2"])
        self.assertEqual(
            [node.node_id for node in graph.cause_chain(2)],
            ["failure:2"])
        self.assertIn(
            CausalEdge("failure:1", "failure:2", "handling_context"),
            graph.edges)
        self.assertNotIn(
            CausalEdge("failure:1", "failure:2", "causes"), graph.edges)
        self.assertIn("not a causal claim", result.explain_failure(2))
        self.assertIn("Origin source: line 3, column 22", result.explain_failure(2))

    def test_nested_call_sites_are_retained_separately_from_failure_origin(self):
        source = """sig inner() -> Float { failure { DivideByZero, FloatOverflow, FloatUnderflow } }
func inner() { return div(1.0,0.0) }
sig outer() -> Float { failure { DivideByZero, FloatOverflow, FloatUnderflow } }
func outer() { return inner() }
var x: Float = outer()"""
        result = run(source)
        self.assertEqual(len(result.failure_history), 1)
        graph = result.causal_graph
        self.assertEqual(
            [node.label for node in graph.call_path(1)],
            ["<program>", "outer", "inner", "DivideByZero at core.float.div"])
        trace = result.explain_failure(1)
        self.assertIn("Called outer at: line 5, column 16", trace)
        self.assertIn("Called inner at: line 4, column 23", trace)
        self.assertIn("Origin source: line 2, column 23", trace)
        self.assertNotIn("Handling context", trace)

    def test_call_site_metadata_does_not_change_frame_equality(self):
        from ginger.runtime.context import CallFrame
        first = CallFrame(1, None, "f", source_pos=15)
        second = CallFrame(1, None, "f", source_pos=20)
        self.assertEqual(first, second)

    def test_long_source_line_is_bounded_and_points_near_failure(self):
        context = RuntimeContext()
        context.source_text = 'let x: String = "' + 'Z' * 3000 + '"; div(1.0,0.0)'
        frame = context.create_call("<program>")
        context.register_failure(
            FailureId.DivideByZero, origin="core.float.div",
            call_id=frame.call_id, source_pos=context.source_text.index("div("))
        description = ExecutionResult.from_context({}, context).explain_failure(1)
        line = next(line for line in description.splitlines()
                    if "Origin source:" in line)
        self.assertIn("div(1.0,0.0)", line)
        self.assertLess(len(line), 240)
        self.assertNotIn("Z" * 300, line)



class MissingValueFlowTests(unittest.TestCase):
    def test_simple_missing_value_is_traced_to_binding_write(self):
        result = run("var x: Float = div(1.0, 0.0)")
        self.assertEqual(
            [(step.kind, step.label) for step in result.value_flow_steps],
            [("builtin_result", "div"), ("binding_write", "x")])
        graph = result.causal_graph
        self.assertIn(
            CausalEdge("failure:1", "flow:1", "starts_missing_flow"),
            graph.edges)
        self.assertIn(
            CausalEdge("flow:1", "flow:2", "propagates_to"), graph.edges)
        self.assertIn(
            CausalEdge("flow:2", "incomplete:1", "reported_missing_at"),
            graph.edges)
        self.assertIn("Missing-value route:", result.explain_incomplete(1))

    def test_missing_value_is_passed_through_function_argument_and_return(self):
        source = """
sig relay(Float) -> Float {
    failure { DivideByZero, FloatOverflow, FloatUnderflow }
}
func relay(p: Float) { return p }
var x: Float = relay(div(1.0, 0.0))
"""
        result = run(source)
        self.assertEqual(len(result.failure_history), 1)
        kinds = [step.kind for step in result.value_flow_steps]
        self.assertEqual(
            kinds,
            ["builtin_result", "argument", "parameter", "parameter_read",
             "return", "function_result", "call_result", "binding_write"])
        graph = result.causal_graph
        self.assertEqual(
            [node.label for node in graph.flow_path(len(kinds))],
            [f"{step.kind}: {step.label}" for step in result.value_flow_steps])
        self.assertIn("parameter: p", result.explain_incomplete(2))
        self.assertIn("call_result: relay", result.explain_incomplete(2))

    def test_skipped_builtin_does_not_run_after_missing_argument(self):
        result = run("var x: Float = add<Float>(div(1.0,0.0), 2.0)")
        self.assertEqual(len(result.failure_history), 1)
        self.assertEqual(
            [step.kind for step in result.value_flow_steps],
            ["builtin_result", "skipped_builtin", "binding_write"])
        self.assertIn("skipped_builtin: add", result.explain_incomplete(1))

    def test_missing_read_trace_includes_missing_value_route(self):
        result = run("var x: Float = div(1.0,0.0)\nprint<Float>(x)")
        text = result.explain_incomplete(2)
        self.assertIn("Missing-value route:", text)
        self.assertIn("builtin_result: div", text)
        self.assertIn("binding_write: x", text)
        self.assertIn("binding_read: x", text)

    def test_expression_resolve_records_only_replacement_value(self):
        result = run("""var x: Float = resolve div(1.0,0.0) {
    DivideByZero { return 5.0 }
}""")
        self.assertEqual(result.failure_history[0].status, FailureStatus.RESOLVED)
        self.assertEqual(len(result.value_recoveries), 1)
        graph = result.causal_graph
        self.assertIn(
            CausalEdge("failure:1", "recovery:1", "recovered_value"), graph.edges)
        self.assertIn(
            CausalEdge("flow:1", "recovery:1", "replaced_by"), graph.edges)
        description = result.explain_recovery(1)
        self.assertIn("Value recovery #1: expression: resolve", description)
        self.assertIn("Resolve source: line 1, column 16", description)
        self.assertIn("Missing-value route:", description)
        self.assertEqual(result.value_flow_steps[0].kind, "builtin_result")
        with self.assertRaises(KeyError):
            result.explain_recovery(2)

    def test_binding_resolve_records_only_successful_replacement(self):
        result = run("""var x: Float = div(1.0,0.0)
resolve x { DivideByZero { x = 5.0 } }""")
        self.assertEqual(result.failure_history[0].status, FailureStatus.RESOLVED)
        self.assertEqual(len(result.value_recoveries), 1)
        self.assertEqual(result.value_recoveries[0].kind, "binding")
        graph = result.causal_graph
        self.assertIn(
            CausalEdge("flow:2", "recovery:1", "replaced_by"), graph.edges)
        self.assertIn("Resolve source: line 2, column 1", result.explain_recovery(1))

    def test_binding_recovery_records_only_original_event_with_valid_final_value(self):
        # A failure originating in the handler remains independent even when
        # the last write to the recovered binding is a valid value.
        result = run("""var x: Float = div(1.0,0.0)
resolve x { DivideByZero {
    x = div(2.0,0.0)
    x = 5.0
} }""")
        self.assertEqual(
            [event.status for event in result.failure_history],
            [FailureStatus.RESOLVED, FailureStatus.UNRESOLVED])
        self.assertEqual(len(result.value_recoveries), 1)
        self.assertEqual(result.value_recoveries[0].failure_event_id, 1)
        graph = result.causal_graph
        self.assertIn(
            CausalEdge("failure:1", "recovery:1", "recovered_value"),
            graph.edges)
        self.assertNotIn(
            CausalEdge("failure:2", "recovery:1", "recovered_value"),
            graph.edges)

    def test_transient_success_before_final_novalue_is_not_recovery(self):
        # PR #108: final binding state, not successful-write count, decides.
        result = run("""var x: Float = div(1.0,0.0)
resolve x { DivideByZero {
    x = 5.0
    x = div(2.0,0.0)
} }""")
        self.assertEqual(
            [event.status for event in result.failure_history],
            [FailureStatus.UNRESOLVED, FailureStatus.UNRESOLVED])
        self.assertEqual(result.value_recoveries, ())
        self.assertFalse(any(node.kind == "value_recovery"
                             for node in result.causal_graph.nodes))

    def test_successful_calls_have_no_missing_value_traffic(self):
        result = run("var x: Int = add<Int>(1,2)")
        self.assertEqual(result.value_flow_steps, ())
        self.assertEqual(result.value_recoveries, ())

    def test_provenance_is_not_part_of_evalresult_equality(self):
        from ginger.runtime.results import EvalResult, NoValue
        a = EvalResult(NoValue(), (1,), 1, flow_id=3)
        b = EvalResult(NoValue(), (1,), 1, flow_id=4)
        self.assertEqual(a, b)


    def test_handler_producing_another_missing_value_is_not_recovery(self):
        source = """var x: Float = resolve div(1.0,0.0) {
    DivideByZero { return div(2.0,0.0) }
}"""
        result = run(source)
        self.assertEqual(len(result.failure_history), 2)
        self.assertEqual(result.value_recoveries, ())
        graph = result.causal_graph
        self.assertIn(
            CausalEdge("failure:1", "failure:2", "handling_context"),
            graph.edges)
        self.assertFalse(any(edge.kind == "recovered_value" for edge in graph.edges))
        self.assertIn("resolve_failed: resolve", result.explain_incomplete(2))

    def test_unhandled_resolve_does_not_record_recovery(self):
        result = run("var x: Float = resolve div(1.0,0.0) {}")
        self.assertEqual(result.value_recoveries, ())
        self.assertEqual(
            [step.kind for step in result.value_flow_steps],
            ["builtin_result", "resolve_unhandled", "binding_write"])

    def test_unrecovered_statement_handler_does_not_record_recovery(self):
        result = run("""var x: Float = div(1.0,0.0)
resolve x { DivideByZero { print<Int>(1) } }""")
        self.assertEqual(result.value_recoveries, ())
        self.assertEqual(result.failure_history[0].status, FailureStatus.UNRESOLVED)

    def test_unrelated_successful_return_is_not_labelled_as_missing_value(self):
        source = """
sig ignore(Float) -> Float {
    failure { DivideByZero, FloatOverflow, FloatUnderflow }
}
func ignore(p: Float) { return 10.0 }
var x: Float = ignore(div(1.0, 0.0))
"""
        result = run(source)
        self.assertEqual(len(result.failure_history), 1)
        self.assertEqual(result.failure_history[0].status, FailureStatus.UNRESOLVED)
        self.assertEqual(
            [step.kind for step in result.value_flow_steps],
            ["builtin_result", "argument", "parameter"])
        self.assertEqual(result.incomplete_statements, ())
        self.assertEqual(result.value_recoveries, ())
        self.assertFalse(any(
            edge.kind == "prevents_value" and edge.target.startswith("incomplete:")
            for edge in result.causal_graph.edges))


class ObservedSuccessfulInputTests(unittest.TestCase):
    def test_failed_builtin_links_its_normal_operands_without_claiming_cause(self):
        source = """var a: Float = add<Float>(5.0, 10.0)
var b: Float = div(a, 0.0)"""
        result = run(source)
        self.assertEqual(len(result.failure_history), 1)
        self.assertEqual(len(result.failure_inputs), 2)
        first, second = result.failure_inputs
        self.assertEqual((first.failure_event_id, first.argument_index), (1, 1))
        self.assertEqual((first.kind, first.label), ("binding", "a"))
        self.assertEqual(first.use_pos, source.index("div(a,") + 4)
        self.assertEqual(first.last_write_pos, source.index("var a:"))
        self.assertEqual((second.kind, second.label), ("expression", "FloatLit"))
        self.assertIsNone(second.last_write_pos)
        graph = result.causal_graph
        self.assertIn(
            CausalEdge("input:1", "failure:1", "used_as_input"), graph.edges)
        self.assertIn(
            CausalEdge("write_site:1", "input:1", "last_write_site"), graph.edges)
        self.assertNotIn(
            CausalEdge("input:1", "failure:1", "causes"), graph.edges)
        diagnostic = result.explain_failure(1)
        self.assertIn("Observed inputs (not proven causes):", diagnostic)
        self.assertIn("arg 1: binding a", diagnostic)
        self.assertIn("Latest successful write: line 1, column 1", diagnostic)
        self.assertIn("line 2, column 20", diagnostic)

    def test_failure_input_points_to_latest_successful_assignment_not_declaration(self):
        source = """var a: Float = 1.0
a = 3.0
var b: Float = div(a,0.0)"""
        result = run(source)
        self.assertEqual(result.failure_inputs[0].last_write_pos, source.index("a = 3.0"))
        text = result.explain_failure(1)
        self.assertIn("Latest successful write: line 2, column 1", text)
        self.assertNotIn("Latest successful write: line 1, column 1", text)

    def test_repeated_failure_events_keep_independent_operand_snapshots(self):
        source = """sig risky(Float) -> Float {
    failure { DivideByZero, FloatOverflow, FloatUnderflow }
}
func risky(p: Float) { return div(p, 0.0) }
var a: Float = 1.0
var b: Float = risky(a)
var c: Float = risky(a)"""
        result = run(source)
        self.assertEqual(len(result.failure_history), 2)
        self.assertEqual(len(result.failure_inputs), 4)
        self.assertEqual(
            [operand.failure_event_id for operand in result.failure_inputs],
            [1, 1, 2, 2])
        self.assertEqual(
            [operand.label for operand in result.failure_inputs],
            ["p", "FloatLit", "p", "FloatLit"])
        graph = result.causal_graph
        self.assertIn(CausalEdge("input:1", "failure:1", "used_as_input"), graph.edges)
        self.assertIn(CausalEdge("input:3", "failure:2", "used_as_input"), graph.edges)
        self.assertNotIn(CausalEdge("input:1", "failure:2", "used_as_input"), graph.edges)
        self.assertEqual(result.failure_inputs[0].last_write_pos, None)

    def test_successful_computations_do_not_accumulate_input_events(self):
        result = run("""var a: Float = add<Float>(1.0, 2.0)
var b: Float = mul<Float>(a, 3.0)""")
        self.assertEqual(result.failure_history, ())
        self.assertEqual(result.failure_inputs, ())

    def test_failure_input_validation_does_not_cross_call_boundaries(self):
        context = RuntimeContext()
        first = context.create_call("first")
        second = context.create_call("second")
        event = context.register_failure(
            FailureId.IntegerOverflow, origin="add", call_id=first.call_id)
        with self.assertRaisesRegex(ValueError, "different call"):
            context.record_failure_input(second.call_id, event.event_id, 1, "binding", "x")
        with self.assertRaisesRegex(ValueError, "positive"):
            context.record_failure_input(first.call_id, event.event_id, 0, "binding", "x")
        self.assertEqual(context.failure_inputs, ())

    def test_failed_builtin_input_history_does_not_copy_operand_values(self):
        source = 'var secret: String = "private"\nvar x: Float = div(1.0,0.0)'
        result = run(source)
        self.assertEqual(len(result.failure_inputs), 2)
        self.assertNotIn("private", repr(result.failure_inputs))


class BoundedSuccessfulLineageTests(unittest.TestCase):
    def test_observed_input_traces_two_successful_computations(self):
        source = """var a: Float = add<Float>(5.0, 10.0)
var b: Float = mul<Float>(a, 2.0)
var c: Float = div(b, 0.0)"""
        result = run(source)
        self.assertEqual(len(result.failure_history), 1)
        self.assertEqual(len(result.failure_inputs), 2)
        origin = result.failure_inputs[0].value_origin
        self.assertIsNotNone(origin)
        self.assertEqual((origin.kind, origin.label, origin.write_id),
                         ("binding_write", "b", 2))
        self.assertEqual((origin.parents[0].kind, origin.parents[0].label),
                         ("builtin", "mul"))
        self.assertEqual((origin.parents[0].parents[0].kind,
                          origin.parents[0].parents[0].write_id),
                         ("binding_write", 1))
        self.assertEqual(origin.parents[0].parents[0].parents[0].label, "add")
        graph = result.causal_graph
        self.assertIn(
            CausalEdge("origin:1:root", "input:1", "provided_value"), graph.edges)
        self.assertIn(
            CausalEdge("origin:1:root.1", "origin:1:root", "contributed_value"),
            graph.edges)
        trace = result.explain_failure(1)
        self.assertIn("Value lineage (bounded, not causal blame):", trace)
        self.assertIn("binding_write: b [write #2]", trace)
        self.assertIn("binding_write: a [write #1]", trace)
        self.assertNotIn("contributed_value -> failure", trace)

    def test_dynamic_writes_disambiguate_repeated_source_sites(self):
        source = """sig make(Float) -> Float { failure { FloatOverflow, FloatUnderflow } }
func make(p: Float) { return add<Float>(p, 1.0) }
var a: Float = make(1.0)
var b: Float = make(2.0)
var x: Float = div(a,0.0)
var y: Float = div(b,0.0)"""
        result = run(source)
        self.assertEqual(len(result.failure_history), 2)
        left = result.failure_inputs[0].value_origin
        right = result.failure_inputs[2].value_origin
        self.assertNotEqual(left.write_id, right.write_id)
        self.assertNotEqual(
            left.parents[0].parents[0].call_id,
            right.parents[0].parents[0].call_id)
        # Both calls executed the same source line, but the instances differ.
        self.assertIn("call: make", result.explain_failure(1))
        self.assertIn("call: make", result.explain_failure(2))

    def test_latest_reassignment_replaces_value_lineage(self):
        source = """var a: Float = add<Float>(1.0, 2.0)
a = 5.0
var b: Float = div(a,0.0)"""
        result = run(source)
        origin = result.failure_inputs[0].value_origin
        self.assertEqual(origin.kind, "binding_write")
        self.assertEqual(origin.source_pos, source.index("a = 5.0"))
        self.assertEqual(origin.parents[0].kind, "literal")
        self.assertFalse(any("builtin: add" in node.label
                             for node in result.causal_graph.nodes
                             if node.kind == "value_origin"))

    def test_lineage_bounded_for_long_successful_chain(self):
        lines = ["var a: Float = 1.0"]
        for _ in range(22):
            lines.append("a = add<Float>(a, 1.0)")
        lines.append("var x: Float = div(a, 0.0)")
        result = run("\n".join(lines))
        self.assertEqual(len(result.failure_inputs), 2)
        origin_nodes = [node for node in result.causal_graph.nodes
                        if node.kind == "value_origin"]
        self.assertLessEqual(len(origin_nodes), 125)
        self.assertTrue(any("lineage truncated" in node.label for node in origin_nodes))
        self.assertEqual(len(result.failure_history), 1)

    def test_no_operand_payload_is_stored_in_origin_records(self):
        result = run('var private: String = "my-private-value"\n'
                     'var x: Float = div(1.0,0.0)')
        self.assertNotIn("my-private-value", repr(result.failure_inputs))
        self.assertNotIn("my-private-value", repr(result.causal_graph.nodes))

    def test_success_only_execution_has_no_persisted_lineage_graph(self):
        result = run("""var a: Float = add<Float>(1.0,2.0)
var b: Float = add<Float>(a,3.0)""")
        self.assertEqual(result.failure_inputs, ())
        self.assertFalse(any(node.kind == "value_origin"
                             for node in result.causal_graph.nodes))
        self.assertIsNotNone(result.environment["b"].value_origin)



if __name__ == "__main__":
    unittest.main()
