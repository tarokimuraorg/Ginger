"""Read-only execution map derived from existing runtime records.

Call nesting, explicit failure causation, and value-dependency edges are
different relationships. In particular, chronological proximity or a shared
call frame is not evidence that one failure caused another.
"""

from bisect import bisect_right
from dataclasses import dataclass
from functools import cached_property
from typing import Iterable, Mapping

from .context import (CallFrame, IncompleteStatement, FailedValueUse,
                      ValueFlowStep, ValueRecovery, FailureInput)
from .failures import FailureEvent
from .value_origin import ValueOrigin, MAX_ORIGIN_DEPTH, MAX_ORIGIN_PARENTS


@dataclass(frozen=True)
class CausalNode:
    node_id: str
    kind: str
    label: str
    status: str | None = None
    source_pos: int | None = None


@dataclass(frozen=True)
class CausalEdge:
    source: str
    target: str
    kind: str


@dataclass(frozen=True)
class CausalGraph:
    """Immutable snapshot of calls, failures, and incomplete statements.

    IDs are local to one execution. The graph contains only relationships
    explicitly recorded by the runtime, not guessed causal dependencies.
    """

    nodes: tuple[CausalNode, ...]
    edges: tuple[CausalEdge, ...]
    source_text: str | None = None

    @cached_property
    def _line_starts(self) -> tuple[int, ...]:
        # Store offsets only; duplicating every source line can be costly.
        starts = [0]
        for index, char in enumerate(self.source_text or ""):
            if char == "\n":
                starts.append(index + 1)
        return tuple(starts)

    def source_location(self, pos: int | None) -> str | None:
        """Resolve character offsets with indexed lines and bounded excerpts."""
        if pos is None or self.source_text is None:
            return None
        if pos < 0 or pos > len(self.source_text):
            return None
        starts = self._line_starts
        line_index = bisect_right(starts, pos) - 1
        line_start = starts[line_index]
        line_end = starts[line_index + 1] - 1 if line_index + 1 < len(starts) else len(self.source_text)
        if line_end > line_start and self.source_text[line_end - 1] == "\r":
            line_end -= 1
        column = pos - line_start + 1
        length = line_end - line_start
        if length > 160:
            # Copy only the excerpt, not a potentially enormous source line.
            excerpt_start = min(max(column - 41, 0), length - 160)
            snippet = self.source_text[line_start + excerpt_start:line_start + excerpt_start + 160]
            excerpt = ("..." if excerpt_start else "") + snippet + (
                "..." if excerpt_start + 160 < length else "")
        else:
            excerpt = self.source_text[line_start:line_end]
        return f"line {line_index + 1}, column {column}: {excerpt.strip()}"

    @classmethod
    def from_history(
        cls,
        call_frames: Mapping[int, CallFrame],
        failures: Iterable[FailureEvent],
        incomplete: Iterable[IncompleteStatement] = (),
        *,
        source_text: str | None = None,
        failed_value_uses: Iterable[FailedValueUse] = (),
        value_flow_steps: Iterable[ValueFlowStep] = (),
        value_recoveries: Iterable[ValueRecovery] = (),
        failure_inputs: Iterable[FailureInput] = (),
    ) -> "CausalGraph":
        calls = sorted(call_frames.values(), key=lambda frame: frame.call_id)
        events = sorted(failures, key=lambda event: event.event_id)
        statements = tuple(incomplete)
        flows = tuple(value_flow_steps)
        recoveries = tuple(value_recoveries)
        inputs = tuple(failure_inputs)
        nodes: list[CausalNode] = []
        edges: list[CausalEdge] = []

        call_ids = {frame.call_id for frame in calls}
        event_ids = {event.event_id for event in events}
        flow_ids = {flow.step_id for flow in flows}
        flow_causes = {flow.step_id: flow.failure_event_id for flow in flows}
        if len(flow_ids) != len(flows):
            raise ValueError("duplicate missing-value flow step ID")

        for frame in calls:
            node_id = f"call:{frame.call_id}"
            nodes.append(CausalNode(
                node_id, "call", frame.function_name, source_pos=frame.source_pos))
            if frame.parent_call_id is not None:
                if frame.parent_call_id not in call_ids:
                    raise ValueError("call frame references an unknown parent")
                edges.append(CausalEdge(
                    f"call:{frame.parent_call_id}", node_id, "calls"))

        for event in events:
            node_id = f"failure:{event.event_id}"
            nodes.append(CausalNode(
                node_id, "failure",
                f"{event.failure_id.value} at {event.origin}",
                event.status.value, event.source_pos))
            if event.call_id not in call_ids:
                raise ValueError("failure references an unknown call frame")
            edges.append(CausalEdge(
                f"call:{event.call_id}", node_id, "records_failure"))
            if event.caused_by is not None:
                if event.caused_by not in event_ids:
                    raise ValueError("failure references an unknown cause")
                # caused_by is currently set by run_handler: it records the
                # handler's target, NOT proof of a data/semantic cause.
                edges.append(CausalEdge(
                    f"failure:{event.caused_by}", node_id, "handling_context"))

        for step in flows:
            if step.call_id not in call_ids or step.failure_event_id not in event_ids:
                raise ValueError("value flow references an unknown call or failure")
            node_id = f"flow:{step.step_id}"
            nodes.append(CausalNode(
                node_id, "value_flow", f"{step.kind}: {step.label}",
                source_pos=step.source_pos))
            edges.append(CausalEdge(
                f"call:{step.call_id}", node_id, "observes_flow"))
            if step.previous_step_id is not None:
                if (step.previous_step_id not in flow_ids
                        or step.previous_step_id >= step.step_id
                        or flow_causes[step.previous_step_id] != step.failure_event_id):
                    raise ValueError("invalid missing-value flow predecessor")
                edges.append(CausalEdge(
                    f"flow:{step.previous_step_id}", node_id, "propagates_to"))
            else:
                edges.append(CausalEdge(
                    f"failure:{step.failure_event_id}", node_id, "starts_missing_flow"))

        for recovery in recoveries:
            if recovery.call_id not in call_ids or recovery.failure_event_id not in event_ids:
                raise ValueError("recovery references an unknown call or failure")
            node_id = f"recovery:{recovery.recovery_id}"
            nodes.append(CausalNode(
                node_id, "value_recovery", f"{recovery.kind}: {recovery.label}",
                source_pos=recovery.source_pos))
            edges.append(CausalEdge(
                f"call:{recovery.call_id}", node_id, "records_recovery"))
            edges.append(CausalEdge(
                f"failure:{recovery.failure_event_id}", node_id, "recovered_value"))
            if recovery.previous_step_id is not None:
                if (recovery.previous_step_id not in flow_ids
                        or flow_causes[recovery.previous_step_id] != recovery.failure_event_id):
                    raise ValueError("recovery references a different missing-value flow")
                edges.append(CausalEdge(
                    f"flow:{recovery.previous_step_id}", node_id, "replaced_by"))

        def add_value_origin(origin: ValueOrigin, input_id: int,
                             path: str, depth: int) -> str:
            node_id = f"origin:{input_id}:{path}"
            provenance_label = origin.kind + ": " + origin.label
            if origin.write_id is not None:
                provenance_label += f" [write #{origin.write_id}]"
            if origin.call_id is not None:
                provenance_label += f" [call #{origin.call_id}]"
            if origin.truncated or (depth >= MAX_ORIGIN_DEPTH and origin.parents):
                provenance_label += " [lineage truncated]"
            nodes.append(CausalNode(
                node_id, "value_origin", provenance_label, source_pos=origin.source_pos))
            if depth < MAX_ORIGIN_DEPTH:
                for index, parent in enumerate(origin.parents[:MAX_ORIGIN_PARENTS], 1):
                    parent_id = add_value_origin(
                        parent, input_id, f"{path}.{index}", depth + 1)
                    edges.append(CausalEdge(parent_id, node_id, "contributed_value"))
            return node_id

        seen_inputs = set()
        seen_indices = set()
        events_by_id = {event.event_id: event for event in events}
        for operand in sorted(inputs, key=lambda item: item.input_id):
            if operand.input_id in seen_inputs or operand.input_id < 1:
                raise ValueError("duplicate or invalid failure input ID")
            seen_inputs.add(operand.input_id)
            if (operand.failure_event_id not in event_ids
                    or operand.call_id not in call_ids
                    or events_by_id[operand.failure_event_id].call_id != operand.call_id):
                raise ValueError("failure input refers to another event or call")
            pair = (operand.failure_event_id, operand.argument_index)
            if operand.argument_index < 1 or pair in seen_indices:
                raise ValueError("duplicate or invalid failure argument index")
            seen_indices.add(pair)
            node_id = f"input:{operand.input_id}"
            nodes.append(CausalNode(
                node_id, "observed_input",
                f"arg {operand.argument_index}: {operand.kind} {operand.label}",
                source_pos=operand.use_pos))
            edges.append(CausalEdge(
                node_id, f"failure:{operand.failure_event_id}", "used_as_input"))
            if operand.value_origin is not None:
                source_id = add_value_origin(operand.value_origin, operand.input_id,
                                             "root", 1)
                edges.append(CausalEdge(source_id, node_id, "provided_value"))
            if operand.last_write_pos is not None:
                site_id = f"write_site:{operand.input_id}"
                nodes.append(CausalNode(
                    site_id, "binding_write_site",
                    f"latest write location of {operand.label}",
                    source_pos=operand.last_write_pos))
                edges.append(CausalEdge(site_id, node_id, "last_write_site"))

        for ordinal, statement in enumerate(statements, start=1):
            if statement.call_id not in call_ids:
                raise ValueError("incomplete statement references an unknown call frame")
            node_id = f"incomplete:{ordinal}"
            nodes.append(CausalNode(
                node_id, "incomplete_statement",
                f"{statement.scope}[{statement.statement_index}] "
                f"{statement.statement_kind}", source_pos=statement.source_pos))
            edges.append(CausalEdge(
                f"call:{statement.call_id}", node_id, "executes"))
            if statement.flow_id is not None:
                if (statement.flow_id not in flow_ids
                        or flow_causes[statement.flow_id] != statement.cause_event_id):
                    raise ValueError("incomplete statement refers to an invalid value flow")
                edges.append(CausalEdge(
                    f"flow:{statement.flow_id}", node_id, "reported_missing_at"))
            for event_id in dict.fromkeys(statement.related_event_ids):
                if event_id not in event_ids:
                    raise ValueError("incomplete statement references an unknown event")
                kind = ("prevents_value"
                        if event_id == statement.cause_event_id else "related_to")
                edges.append(CausalEdge(f"failure:{event_id}", node_id, kind))

        for ordinal, use in enumerate(failed_value_uses, start=1):
            if use.call_id not in call_ids:
                raise ValueError("failed value use references an unknown call frame")
            if use.cause_event_id not in event_ids:
                raise ValueError("failed value use references an unknown cause")
            node_id = f"value_use:{ordinal}"
            nodes.append(CausalNode(
                node_id, "value_use", f"binding '{use.name}'",
                source_pos=use.source_pos))
            edges.append(CausalEdge(
                f"call:{use.call_id}", node_id, "requires_value"))
            edges.append(CausalEdge(
                f"failure:{use.cause_event_id}", node_id, "prevents_value"))
            if use.flow_id is not None:
                if (use.flow_id not in flow_ids
                        or flow_causes[use.flow_id] != use.cause_event_id):
                    raise ValueError("failed value use refers to an invalid value flow")
                edges.append(CausalEdge(
                    f"flow:{use.flow_id}", node_id, "attempted_use_at"))

        return cls(tuple(nodes), tuple(edges), source_text)

    def call_path(self, event_id: int) -> tuple[CausalNode, ...]:
        """Call stack ending at an event (nesting, not proof of causation)."""
        index = {node.node_id: node for node in self.nodes}
        failure_id = f"failure:{event_id}"
        if failure_id not in index:
            raise KeyError(event_id)
        origins = [edge.source for edge in self.edges
                   if edge.kind == "records_failure" and edge.target == failure_id]
        if len(origins) != 1:
            raise ValueError("failure must have exactly one origin call")
        parents = {edge.target: edge.source for edge in self.edges
                   if edge.kind == "calls"}
        path = [index[failure_id]]
        call_id = origins[0]
        seen = set()
        while call_id is not None:
            if call_id in seen:
                raise ValueError("call graph contains a cycle")
            seen.add(call_id)
            path.append(index[call_id])
            call_id = parents.get(call_id)
        return tuple(reversed(path))

    def cause_chain(self, event_id: int) -> tuple[CausalNode, ...]:
        """Only real failure-to-failure causal edges, never handler context.

        At present there are no explicit inter-failure causal edges in the
        runtime. Keep this API reserved for evidence-backed causality.
        """
        index = {node.node_id: node for node in self.nodes}
        node_id = f"failure:{event_id}"
        if node_id not in index:
            raise KeyError(event_id)
        return (index[node_id],)

    def handling_chain(self, event_id: int) -> tuple[CausalNode, ...]:
        """Observed nesting of failure handlers, not a root-cause chain."""
        index = {node.node_id: node for node in self.nodes}
        node_id = f"failure:{event_id}"
        if node_id not in index:
            raise KeyError(event_id)
        parents = {edge.target: edge.source for edge in self.edges
                   if edge.kind == "handling_context"}
        path = []
        seen = set()
        while node_id is not None:
            if node_id in seen:
                raise ValueError("failure handling graph contains a cycle")
            seen.add(node_id)
            path.append(index[node_id])
            node_id = parents.get(node_id)
        return tuple(reversed(path))

    def flow_path(self, step_id: int) -> tuple[CausalNode, ...]:
        """Observed propagation steps, in order; no causal claims about other failures."""
        index = {node.node_id: node for node in self.nodes}
        node_id = f"flow:{step_id}"
        if node_id not in index:
            raise KeyError(step_id)
        parents = {edge.target: edge.source for edge in self.edges
                   if edge.kind == "propagates_to"}
        path = []
        seen = set()
        while node_id is not None:
            if node_id in seen:
                raise ValueError("missing-value flow contains a cycle")
            seen.add(node_id)
            path.append(index[node_id])
            node_id = parents.get(node_id)
        return tuple(reversed(path))

    def _explain_flow(self, step_id: int) -> str:
        entries = []
        for node in self.flow_path(step_id):
            location = self.source_location(node.source_pos)
            entries.append("    " + node.label + (
                f" ({location})" if location is not None else ""))
        return "  Missing-value route:\n" + "\n".join(entries)

    def explain_recovery(self, ordinal: int) -> str:
        """A value was replaced; this says nothing about external effects."""
        node_id = f"recovery:{ordinal}"
        recoveries = {node.node_id: node for node in self.nodes
                      if node.kind == "value_recovery"}
        if node_id not in recoveries:
            raise KeyError(ordinal)
        node = recoveries[node_id]
        incoming = [edge.source for edge in self.edges
                    if edge.target == node_id and edge.kind == "recovered_value"]
        if len(incoming) != 1:
            raise ValueError("recovery must refer to exactly one failure")
        event_id = int(incoming[0].split(":")[1])
        lines = [
            f"Value recovery #{ordinal}: {node.label}",
            f"  Handled failure: failure:{event_id}",
        ]
        location = self.source_location(node.source_pos)
        if location is not None:
            lines.append(f"  Resolve source: {location}")
        upstream = [edge.source for edge in self.edges
                    if edge.target == node_id and edge.kind == "replaced_by"]
        if upstream:
            lines.append(self._explain_flow(int(upstream[0].split(":")[1])))
        return "\n".join(lines)

    def explain_failure(self, event_id: int, *, value_use: str | None = None,
                        value_pos: int | None = None) -> str:
        """Explain an observed failure using only recorded evidence.

        The call path is execution context, not a causal dependency claim.
        Only explicit caused_by links form the cause chain.
        """
        path = self.call_path(event_id)
        failure = path[-1]
        handling = self.handling_chain(event_id)
        calls = " -> ".join(node.label for node in path[:-1])
        lines = [
            f"Failure #{event_id}: {failure.label} [{failure.status}]",
            f"  Call path: {calls}",
        ]
        for frame in path[:-1]:
            call_location = self.source_location(frame.source_pos)
            if call_location:
                lines.append(f"  Called {frame.label} at: {call_location}")
        origin_location = self.source_location(failure.source_pos)
        if origin_location:
            lines.append(f"  Origin source: {origin_location}")
        # Build the incoming index once, rather than rescanning the entire
        # execution graph for every node of each bounded value lineage.
        incoming: dict[tuple[str, str], list[str]] = {}
        for edge in self.edges:
            if edge.kind in ("used_as_input", "last_write_site",
                             "provided_value", "contributed_value"):
                incoming.setdefault((edge.kind, edge.target), []).append(edge.source)
        inputs = sorted(
            incoming.get(("used_as_input", f"failure:{event_id}"), ()),
            key=lambda node_id: int(node_id.split(":")[1]))
        if inputs:
            index = {node.node_id: node for node in self.nodes}
            lines.append("  Observed inputs (not proven causes):")
            for input_id in inputs:
                node = index[input_id]
                use_location = self.source_location(node.source_pos)
                lines.append("    " + node.label +
                             (f" at {use_location}" if use_location else ""))
                write_sites = incoming.get(("last_write_site", input_id), ())
                for site in write_sites:
                    last_write_location = self.source_location(index[site].source_pos)
                    if last_write_location is not None:
                        lines.append(f"      Latest successful write: {last_write_location}")
                # Display the recorded, bounded value lineage. These are
                # contributing data sources, not proofs of a root cause.
                sources = incoming.get(("provided_value", input_id), ())
                def describe_origin(node_id: str, level: int):
                    origin_node = index[node_id]
                    location = self.source_location(origin_node.source_pos)
                    lines.append("      " + "  " * level + origin_node.label
                                 + (f" at {location}" if location else ""))
                    for parent in incoming.get(("contributed_value", node_id), ()):
                        describe_origin(parent, level + 1)
                for source_id in sources:
                    lines.append("      Value lineage (bounded, not causal blame):")
                    describe_origin(source_id, 0)
        if len(handling) > 1:
            lines.append(
                "  Handling context (not a causal claim): "
                + " -> ".join(node.node_id for node in handling))
        if value_use is not None:
            lines.append(f"  Value required at: {value_use}")
        use_location = self.source_location(value_pos)
        if use_location:
            lines.append(f"  Value source: {use_location}")
        return "\n".join(lines)

    def explain_incomplete(self, ordinal: int) -> str:
        """Trace a recorded incomplete statement without guessing its cause."""
        node_id = f"incomplete:{ordinal}"
        statements = {node.node_id: node for node in self.nodes
                      if node.kind == "incomplete_statement"}
        if node_id not in statements:
            raise KeyError(ordinal)
        statement = statements[node_id]
        direct = [edge.source for edge in self.edges
                  if edge.target == node_id and edge.kind == "prevents_value"]
        if direct:
            if len(direct) != 1:
                raise ValueError("incomplete statement has multiple direct causes")
            event_id = int(direct[0].split(":")[1])
            text = self.explain_failure(
                event_id, value_use=statement.label, value_pos=statement.source_pos)
            upstream = [edge.source for edge in self.edges
                        if edge.target == node_id and edge.kind == "reported_missing_at"]
            if upstream:
                text += "\n" + self._explain_flow(int(upstream[0].split(":")[1]))
            return text
        related = [edge.source for edge in self.edges
                   if edge.target == node_id and edge.kind == "related_to"]
        return (f"Missing value at: {statement.label}\n"
                "  Direct cause: not recorded\n"
                "  Related events (not necessarily causal): "
                + (", ".join(related) if related else "none"))

    def explain_value_use(self, ordinal: int) -> str:
        """Trace one failed read back to its recorded direct failure."""
        node_id = f"value_use:{ordinal}"
        uses = {node.node_id: node for node in self.nodes
                if node.kind == "value_use"}
        if node_id not in uses:
            raise KeyError(ordinal)
        edges = [edge for edge in self.edges
                 if edge.target == node_id and edge.kind == "prevents_value"]
        if len(edges) != 1:
            raise ValueError("failed value use must have exactly one cause")
        event_id = int(edges[0].source.split(":")[1])
        node = uses[node_id]
        text = self.explain_failure(
            event_id, value_use=node.label, value_pos=node.source_pos)
        upstream = [edge.source for edge in self.edges
                    if edge.target == node_id and edge.kind == "attempted_use_at"]
        if upstream:
            text += "\n" + self._explain_flow(int(upstream[0].split(":")[1]))
        return text

    def to_dot(self) -> str:
        """Export a Graphviz DOT map, without requiring Graphviz at runtime."""
        def quoted(value: str) -> str:
            return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'

        lines = ["digraph GingerExecution {"]
        for node in self.nodes:
            label = node.label + (f" [{node.status}]" if node.status else "")
            location = self.source_location(node.source_pos)
            if location is not None:
                label += "\\n" + location
            lines.append(f"  {quoted(node.node_id)} [label={quoted(label)}];")
        for edge in self.edges:
            lines.append(
                f"  {quoted(edge.source)} -> {quoted(edge.target)} "
                f"[label={quoted(edge.kind)}];")
        lines.append("}")
        return "\n".join(lines)
