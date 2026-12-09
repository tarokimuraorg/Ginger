"""Read-only execution map derived from existing runtime records.

Call nesting, explicit failure causation, and value-dependency edges are
different relationships. In particular, chronological proximity or a shared
call frame is not evidence that one failure caused another.
"""

from dataclasses import dataclass
from typing import Iterable, Mapping

from .context import CallFrame, IncompleteStatement
from .failures import FailureEvent


@dataclass(frozen=True)
class CausalNode:
    node_id: str
    kind: str
    label: str
    status: str | None = None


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

    @classmethod
    def from_history(
        cls,
        call_frames: Mapping[int, CallFrame],
        failures: Iterable[FailureEvent],
        incomplete: Iterable[IncompleteStatement] = (),
    ) -> "CausalGraph":
        calls = sorted(call_frames.values(), key=lambda frame: frame.call_id)
        events = sorted(failures, key=lambda event: event.event_id)
        statements = tuple(incomplete)
        nodes: list[CausalNode] = []
        edges: list[CausalEdge] = []

        call_ids = {frame.call_id for frame in calls}
        event_ids = {event.event_id for event in events}

        for frame in calls:
            node_id = f"call:{frame.call_id}"
            nodes.append(CausalNode(node_id, "call", frame.function_name))
            if frame.parent_call_id is not None:
                if frame.parent_call_id not in call_ids:
                    raise ValueError("call frame references an unknown parent")
                edges.append(CausalEdge(
                    f"call:{frame.parent_call_id}", node_id, "calls"))

        for event in events:
            node_id = f"failure:{event.event_id}"
            nodes.append(CausalNode(
                node_id, "failure",
                f"{event.failure_id.value} at {event.origin}", event.status.value))
            if event.call_id not in call_ids:
                raise ValueError("failure references an unknown call frame")
            edges.append(CausalEdge(
                f"call:{event.call_id}", node_id, "records_failure"))
            if event.caused_by is not None:
                if event.caused_by not in event_ids:
                    raise ValueError("failure references an unknown cause")
                edges.append(CausalEdge(
                    f"failure:{event.caused_by}", node_id, "causes"))

        for ordinal, statement in enumerate(statements, start=1):
            if statement.call_id not in call_ids:
                raise ValueError("incomplete statement references an unknown call frame")
            node_id = f"incomplete:{ordinal}"
            nodes.append(CausalNode(
                node_id, "incomplete_statement",
                f"{statement.scope}[{statement.statement_index}] "
                f"{statement.statement_kind}"))
            edges.append(CausalEdge(
                f"call:{statement.call_id}", node_id, "executes"))
            for event_id in dict.fromkeys(statement.related_event_ids):
                if event_id not in event_ids:
                    raise ValueError("incomplete statement references an unknown event")
                kind = ("prevents_value"
                        if event_id == statement.cause_event_id else "related_to")
                edges.append(CausalEdge(f"failure:{event_id}", node_id, kind))

        return cls(tuple(nodes), tuple(edges))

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
        """Explicit caused_by chain only, ordered from oldest to newest."""
        index = {node.node_id: node for node in self.nodes}
        node_id = f"failure:{event_id}"
        if node_id not in index:
            raise KeyError(event_id)
        parents = {edge.target: edge.source for edge in self.edges
                   if edge.kind == "causes"}
        path = []
        seen = set()
        while node_id is not None:
            if node_id in seen:
                raise ValueError("failure cause graph contains a cycle")
            seen.add(node_id)
            path.append(index[node_id])
            node_id = parents.get(node_id)
        return tuple(reversed(path))

    def to_dot(self) -> str:
        """Export a Graphviz DOT map, without requiring Graphviz at runtime."""
        def quoted(value: str) -> str:
            return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'

        lines = ["digraph GingerExecution {"]
        for node in self.nodes:
            label = node.label + (f" [{node.status}]" if node.status else "")
            lines.append(f"  {quoted(node.node_id)} [label={quoted(label)}];")
        for edge in self.edges:
            lines.append(
                f"  {quoted(edge.source)} -> {quoted(edge.target)} "
                f"[label={quoted(edge.kind)}];")
        lines.append("}")
        return "\n".join(lines)
