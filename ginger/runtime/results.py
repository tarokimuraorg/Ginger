"""Evaluation values and public execution snapshots."""

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Mapping

from .failures import FailureEvent, FailureStatus
from .value_contract import ValueContractViolationSnapshot
from .context import (CallFrame, IncompleteStatement, FailedValueUse,
                      ValueFlowStep, ValueRecovery, FailureInput)
from .value_origin import ValueOrigin
from ginger.core.failure_spec import FailureId, FailureSet


from ginger.errors import MissingValueError

@dataclass(frozen=True)
class Value:
    """A successfully produced value, including None for Ginger Unit."""

    value: Any


@dataclass(frozen=True)
class NoValue:
    """An evaluation that did not produce a value; never a Ginger value."""


@dataclass(frozen=True)
class EvalResult:
    """Value outcome and related event references, not a live unresolved set.

    References can include failures from earlier successful subexpressions.
    Later resolution changes event status without rewriting this snapshot.
    cause_event_id identifies the event that prevented a value, independently
    of unrelated pending events. Propagation copies it; it is never inferred
    from reference order. Successful results have no direct cause.
    """

    value_result: Value | NoValue
    related_event_ids: tuple[int, ...] = ()
    cause_event_id: int | None = None
    # Diagnostic provenance only: not a Ginger value or semantic result.
    flow_id: int | None = field(default=None, compare=False)
    value_origin: ValueOrigin | None = field(default=None, compare=False)

    def __post_init__(self):
        if not isinstance(self.value_result, (Value, NoValue)):
            raise TypeError("value_result must be Value or NoValue")
        object.__setattr__(self, "related_event_ids", tuple(self.related_event_ids))
        if isinstance(self.value_result, NoValue) and self.cause_event_id is None:
            raise ValueError("a failure result requires a cause event")
        if self.flow_id is not None and not isinstance(self.value_result, NoValue):
            raise ValueError("successful results cannot carry a missing-value flow")
        if self.cause_event_id is not None:
            if not isinstance(self.value_result, NoValue):
                raise ValueError("a successful result cannot have a failure cause")
            if self.cause_event_id not in self.related_event_ids:
                raise ValueError("failure cause must be a related event")


@dataclass(frozen=True)
class ContractViolationSnapshot:
    failure_id: FailureId
    origin: str
    violating_call_id: int
    violating_function_or_builtin: str
    declared_contract: FailureSet
    boundary_kind: str
    event_id: int | None

    @classmethod
    def from_violation(cls, violation):
        return cls(**{name: getattr(violation, name) for name in cls.__dataclass_fields__})

    def __str__(self):
        declared = ', '.join(sorted(fid.value for fid in self.declared_contract))
        return (f'Failure contract violation; failure: {self.failure_id.value}; '
                f'origin: {self.origin}; boundary: {self.boundary_kind} '
                f'{self.violating_function_or_builtin}; call: {self.violating_call_id}; '
                f'declared failures: {{{declared}}}; event: {self.event_id}')


@dataclass(frozen=True)
class ExecutionResult:
    """Execution snapshot; environment values are deliberately shallow-copied."""

    environment: Mapping[str, Any]
    failure_history: tuple[FailureEvent, ...]
    incomplete_statements: tuple[IncompleteStatement, ...] = ()
    call_frames: Mapping[int, CallFrame] = field(default_factory=dict)
    contract_violation: ContractViolationSnapshot | None = None
    value_contract_violation: ValueContractViolationSnapshot | None = None
    failed_value_uses: tuple[FailedValueUse, ...] = ()
    source_text: str | None = field(default=None, repr=False, compare=False)
    value_flow_steps: tuple[ValueFlowStep, ...] = field(default=(), compare=False)
    value_recoveries: tuple[ValueRecovery, ...] = field(default=(), compare=False)
    failure_inputs: tuple[FailureInput, ...] = field(default=(), compare=False)

    missing_value_error: MissingValueError | None = None
    terminal_failure_event_id: int | None = None

    def __post_init__(self):
        object.__setattr__(self, "environment", MappingProxyType(dict(self.environment)))
        object.__setattr__(self, "failure_history", tuple(self.failure_history))
        object.__setattr__(self, "incomplete_statements", tuple(self.incomplete_statements))
        object.__setattr__(self, "failed_value_uses", tuple(self.failed_value_uses))
        object.__setattr__(self, "value_flow_steps", tuple(self.value_flow_steps))
        object.__setattr__(self, "value_recoveries", tuple(self.value_recoveries))
        object.__setattr__(self, "failure_inputs", tuple(self.failure_inputs))
        object.__setattr__(self, "call_frames", MappingProxyType(dict(self.call_frames)))

    @classmethod
    def from_context(cls, environment, context):
        violation = context.last_contract_violation
        value_violation = context.last_value_contract_violation
        return cls(environment, context.failure_history, context.incomplete_statements,
                   context.call_frames,
                   ContractViolationSnapshot.from_violation(violation) if violation else None,
                   ValueContractViolationSnapshot.from_violation(value_violation) if value_violation else None,
                   context.failed_value_uses, context.source_text,
                   context.value_flow_steps, context.value_recoveries,
                   context.failure_inputs, terminal_failure_event_id=context.terminal_failure_event_id)

    @property
    def unresolved_events(self) -> tuple[FailureEvent, ...]:
        return tuple(event for event in self.failure_history
                     if event.status is FailureStatus.UNRESOLVED)

    @property
    def causal_graph(self):
        """A read-only execution map derived from this result snapshot."""
        from .causal_graph import CausalGraph
        return CausalGraph.from_history(
            self.call_frames, self.failure_history, self.incomplete_statements,
            source_text=self.source_text, failed_value_uses=self.failed_value_uses,
            value_flow_steps=self.value_flow_steps, value_recoveries=self.value_recoveries,
            failure_inputs=self.failure_inputs)

    def explain_failure(self, event_id: int) -> str:
        """Human-readable trace for one recorded failure event."""
        return self.causal_graph.explain_failure(event_id)

    def explain_incomplete(self, ordinal: int) -> str:
        """Human-readable trace for one incomplete statement (1-based)."""
        return self.causal_graph.explain_incomplete(ordinal)

    def explain_value_use(self, ordinal: int) -> str:
        """Trace a failed binding read (1-based)."""
        return self.causal_graph.explain_value_use(ordinal)

    def explain_recovery(self, ordinal: int) -> str:
        """Describe an observed handler-produced replacement value (1-based)."""
        return self.causal_graph.explain_recovery(ordinal)
