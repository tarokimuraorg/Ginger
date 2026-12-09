"""Execution bookkeeping and boundary contract validation."""

from collections import ChainMap
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from contextvars import ContextVar
from types import MappingProxyType
from typing import Mapping, TYPE_CHECKING

from ginger.extension import ThunkHandle

if TYPE_CHECKING:
    from .thunk import ThunkValue

from ginger.ast import TypeRef
from ginger.core.failure_spec import EMPTY_FAILURES, FailureId, FailureSet
from .failures import FailureEvent, FailureStatus, FailureContractViolation
from .value_contract import ValueContractViolation
from .value_origin import ValueOrigin


@dataclass(frozen=True)
class _HandleEntry:
    thunk: "ThunkValue"
    public_type: TypeRef


@dataclass(frozen=True)
class CallFrame:
    """Call state, separate from the evaluator's variable/type environment."""

    call_id: int
    parent_call_id: int | None
    function_name: str
    declared_failure_contract: FailureSet = EMPTY_FAILURES
    # Retained propagation references, including events resolved later.
    pending_event_ids: tuple[int, ...] = ()
    # Ginger types inferred at the call site; deferred operations use these.
    type_bindings: Mapping[str, TypeRef] = field(default_factory=dict)
    # Position of the caller's expression, diagnostic metadata only.
    source_pos: int | None = field(default=None, compare=False)

    def __post_init__(self):
        object.__setattr__(self, "declared_failure_contract", frozenset(self.declared_failure_contract))
        object.__setattr__(self, "pending_event_ids", tuple(self.pending_event_ids))
        object.__setattr__(self, "type_bindings", MappingProxyType(dict(self.type_bindings)))


@dataclass(frozen=True)
class IncompleteStatement:
    call_id: int
    scope: str
    statement_index: int
    statement_kind: str
    related_event_ids: tuple[int, ...]
    # A direct NoValue cause; other related events are not necessarily causal.
    cause_event_id: int | None = None
    source_pos: int | None = field(default=None, compare=False)
    flow_id: int | None = field(default=None, compare=False)


@dataclass(frozen=True)
class FailedValueUse:
    call_id: int
    name: str
    cause_event_id: int
    source_pos: int | None = field(default=None, compare=False)
    flow_id: int | None = field(default=None, compare=False)


@dataclass(frozen=True)
class ValueFlowStep:
    """One observed transit of the same missing value, not an instruction log."""
    step_id: int
    call_id: int
    failure_event_id: int
    kind: str
    label: str
    previous_step_id: int | None = None
    source_pos: int | None = field(default=None, compare=False)


@dataclass(frozen=True)
class ValueRecovery:
    """A handler actually produced a replacement value, not an I/O rollback."""
    recovery_id: int
    call_id: int
    failure_event_id: int
    kind: str
    label: str
    previous_step_id: int | None = None
    source_pos: int | None = field(default=None, compare=False)


@dataclass(frozen=True)
class FailureInput:
    """Input evaluated for a builtin that actually emitted a failure event.

    This is a use-site snapshot, not evidence that the input caused a bug.
    Source positions identify code sites, not persistent write event IDs.
    Input values are intentionally not retained.
    """
    input_id: int
    failure_event_id: int
    call_id: int
    argument_index: int
    kind: str
    label: str
    use_pos: int | None = field(default=None, compare=False)
    last_write_pos: int | None = field(default=None, compare=False)
    value_origin: ValueOrigin | None = field(default=None, compare=False)


@dataclass(frozen=True)
class BindingWrite:
    """Latest completed write and cumulative successful publications."""
    cause_event_ids: tuple[int, ...] = ()
    successful_writes: int = 0


class RuntimeContext:
    """Own IDs and ordered history for one execution.

    Public records are immutable snapshots. Read get_event/get_call again after
    an update. Resolution replaces a record under the same ID; it never deletes
    history. IDs are local to this context, not globally unique.
    """

    def __init__(self):
        self.source_text: str | None = None
        self.last_value_contract_violation: ValueContractViolation | None = None
        self.last_contract_violation: FailureContractViolation | None = None
        self._thunk_handles: dict[ThunkHandle, _HandleEntry] = {}
        self._next_event_id = 1
        self._next_call_id = 1
        self._next_successful_write_id = 1
        self._events: dict[int, FailureEvent] = {}
        self._calls: dict[int, CallFrame] = {}
        self._incomplete_statements: list[IncompleteStatement] = []
        self._failed_value_uses: list[FailedValueUse] = []
        self._value_flow_steps: list[ValueFlowStep] = []
        self._value_recoveries: list[ValueRecovery] = []
        self._failure_inputs: list[FailureInput] = []
        self._binding_writes: dict[tuple[int, str], BindingWrite] = {}
        self._handler_writes = {}
        self._current_call: ContextVar[int | None] = ContextVar("ginger_current_call", default=None)
        self._handling_event: ContextVar[int | None] = ContextVar("ginger_handling_event", default=None)
        self._binding_recoveries: set[int] = set()

    @contextmanager
    def handler_binding_scope(self, target=None):
        """Isolate handler-local writes while retaining enclosing reads and callee history."""
        call_id = self.current_call_id
        previous = self._handler_writes.get(call_id)
        parent = self._binding_writes if previous is None else previous
        writes = ChainMap({}, parent)
        self._handler_writes[call_id] = writes
        try:
            yield
        finally:
            key = (call_id, target)
            if key in writes.maps[0]:
                parent[key] = writes[key]
            if previous is None:
                del self._handler_writes[call_id]
            else:
                self._handler_writes[call_id] = previous

    def binding_write(self, name: str) -> BindingWrite:
        writes = self._handler_writes.get(self.current_call_id, self._binding_writes)
        return writes.get((self.current_call_id, name), BindingWrite())

    def record_binding_write(self, name: str, cause_event_ids: tuple[int, ...] = ()) -> int | None:
        previous = self.binding_write(name)
        for event_id in cause_event_ids:
            self.get_event(event_id)
        writes = self._handler_writes.get(self.current_call_id, self._binding_writes)
        writes[self.current_call_id, name] = BindingWrite(
            tuple(cause_event_ids), previous.successful_writes + (not cause_event_ids))
        if cause_event_ids:
            return None
        write_id = self._next_successful_write_id
        self._next_successful_write_id += 1
        return write_id

    def _issue_thunk_handle(self, thunk: "ThunkValue", public_type: TypeRef) -> ThunkHandle:
        """Register an already validated internal value at its concrete boundary type."""
        handle = ThunkHandle()
        self._thunk_handles[handle] = _HandleEntry(thunk, public_type)
        return handle

    def _resolve_thunk_handle(self, handle: ThunkHandle) -> _HandleEntry | None:
        # Issued handles are exact objects; subclasses cannot override lookup hashing.
        if type(handle) is not ThunkHandle:
            return None
        return self._thunk_handles.get(handle)

    @property
    def current_call_id(self) -> int | None:
        return self._current_call.get()

    def unresolved_pending(self, call_id: int) -> tuple[int, ...]:
        """Filter retained frame references by their current event status."""
        return tuple(event_id for event_id in self.get_call(call_id).pending_event_ids
                     if self.get_event(event_id).status is FailureStatus.UNRESOLVED)

    def call(self, function_name: str, declared_failure_contract: FailureSet = EMPTY_FAILURES,
             *, type_bindings: Mapping[str, TypeRef] | None = None,
             source_pos: int | None = None):
        """Activate a retained frame and propagate unresolved references to its parent.

        Propagation is skipped for fatal contract violations, but not other exceptions.
        """
        return _CallScope(self, function_name, declared_failure_contract, type_bindings, source_pos)

    @property
    def incomplete_statements(self) -> tuple[IncompleteStatement, ...]:
        return tuple(self._incomplete_statements)

    def record_incomplete(self, call_id: int, scope: str, index: int,
                          kind: str, event_ids: tuple[int, ...],
                          *, cause_event_id: int | None = None,
                          source_pos: int | None = None,
                          flow_id: int | None = None) -> None:
        self.get_call(call_id)
        if flow_id is not None:
            self._validate_flow(flow_id, cause_event_id)
        if not event_ids:
            raise ValueError("incomplete statement requires a failure cause")
        for event_id in event_ids:
            self.get_event(event_id)
        if cause_event_id is not None and cause_event_id not in event_ids:
            raise ValueError("direct cause must be a related event")
        self._incomplete_statements.append(IncompleteStatement(
            call_id, scope, index, kind, tuple(event_ids), cause_event_id, source_pos, flow_id))

    @property
    def failed_value_uses(self) -> tuple[FailedValueUse, ...]:
        return tuple(self._failed_value_uses)

    def record_failed_value_use(self, call_id: int, name: str,
                                cause_event_id: int, *, source_pos: int | None = None,
                                flow_id: int | None = None) -> int:
        self.get_call(call_id)
        self.get_event(cause_event_id)
        if flow_id is not None:
            self._validate_flow(flow_id, cause_event_id)
        self._failed_value_uses.append(
            FailedValueUse(call_id, name, cause_event_id, source_pos, flow_id))
        return len(self._failed_value_uses)

    @property
    def value_flow_steps(self) -> tuple[ValueFlowStep, ...]:
        return tuple(self._value_flow_steps)

    @property
    def value_recoveries(self) -> tuple[ValueRecovery, ...]:
        return tuple(self._value_recoveries)

    def _validate_flow(self, step_id: int, failure_event_id: int | None) -> None:
        if not 1 <= step_id <= len(self._value_flow_steps):
            raise ValueError("missing-value flow references an unknown step")
        if self._value_flow_steps[step_id - 1].failure_event_id != failure_event_id:
            raise ValueError("missing-value flow refers to a different failure")

    def record_value_flow(self, call_id: int, failure_event_id: int, kind: str,
                          label: str, *, previous_step_id: int | None = None,
                          source_pos: int | None = None) -> int:
        self.get_call(call_id)
        self.get_event(failure_event_id)
        if previous_step_id is not None:
            self._validate_flow(previous_step_id, failure_event_id)
        step_id = len(self._value_flow_steps) + 1
        self._value_flow_steps.append(ValueFlowStep(
            step_id, call_id, failure_event_id, kind, label, previous_step_id,
            source_pos))
        return step_id

    def record_value_recovery(self, call_id: int, failure_event_id: int,
                              kind: str, label: str, *,
                              previous_step_id: int | None = None,
                              source_pos: int | None = None) -> int:
        self.get_call(call_id)
        self.get_event(failure_event_id)
        if previous_step_id is not None:
            self._validate_flow(previous_step_id, failure_event_id)
        recovery_id = len(self._value_recoveries) + 1
        self._value_recoveries.append(ValueRecovery(
            recovery_id, call_id, failure_event_id, kind, label,
            previous_step_id, source_pos))
        return recovery_id

    @property
    def failure_inputs(self) -> tuple[FailureInput, ...]:
        return tuple(self._failure_inputs)

    def record_failure_input(self, call_id: int, failure_event_id: int,
                             argument_index: int, kind: str, label: str, *,
                             use_pos: int | None = None,
                             last_write_pos: int | None = None,
                             value_origin: ValueOrigin | None = None) -> int:
        """Capture only a *failed* builtin's evaluated input source metadata."""
        self.get_call(call_id)
        event = self.get_event(failure_event_id)
        if event.call_id != call_id:
            raise ValueError("failure input belongs to a different call")
        if argument_index < 1:
            raise ValueError("failure input argument index must be positive")
        input_id = len(self._failure_inputs) + 1
        self._failure_inputs.append(FailureInput(
            input_id, failure_event_id, call_id, argument_index, kind,
            label, use_pos, last_write_pos, value_origin))
        return input_id

    @property
    def next_event_id(self) -> int:
        return self._next_event_id

    @property
    def next_call_id(self) -> int:
        return self._next_call_id

    @property
    def failure_history(self) -> tuple[FailureEvent, ...]:
        return tuple(self._events.values())

    @property
    def causal_graph(self):
        """Read-only snapshot of recorded runtime relationships."""
        from .causal_graph import CausalGraph
        return CausalGraph.from_history(
            self.call_frames, self.failure_history, self.incomplete_statements,
            source_text=self.source_text, failed_value_uses=self.failed_value_uses,
            value_flow_steps=self.value_flow_steps, value_recoveries=self.value_recoveries,
            failure_inputs=self.failure_inputs)

    @property
    def call_frames(self) -> Mapping[int, CallFrame]:
        return MappingProxyType(self._calls)

    def get_event(self, event_id: int) -> FailureEvent:
        return self._events[event_id]

    def get_call(self, call_id: int) -> CallFrame:
        return self._calls[call_id]

    def create_call(self, function_name: str, *, parent_call_id: int | None = None,
                    declared_failure_contract: FailureSet = EMPTY_FAILURES,
                    type_bindings: Mapping[str, TypeRef] | None = None,
                    source_pos: int | None = None) -> CallFrame:
        if parent_call_id is not None:
            self.get_call(parent_call_id)
        frame = CallFrame(self._next_call_id, parent_call_id, function_name,
                          frozenset(declared_failure_contract),
                          type_bindings={} if type_bindings is None else type_bindings,
                          source_pos=source_pos)
        self._calls[frame.call_id] = frame
        self._next_call_id += 1
        return frame

    def register_failure(self, failure_id: FailureId, *, origin: str,
                         call_id: int, source_pos: int | None = None) -> FailureEvent:
        self.get_call(call_id)
        event = FailureEvent(self._next_event_id, failure_id, origin, call_id,
                             caused_by=self._handling_event.get(), source_pos=source_pos)
        self._events[event.event_id] = event
        self._next_event_id += 1
        self.add_pending(call_id, event.event_id)
        return event

    def add_pending(self, call_id: int, event_id: int) -> None:
        """Reference an existing event, without copying or re-registering it.

        This is a bookkeeping primitive, not automatic function propagation.
        """
        frame = self.get_call(call_id)
        event = self.get_event(event_id)
        if event.status is FailureStatus.RESOLVED:
            raise ValueError("a resolved event cannot be pending")
        if event_id not in frame.pending_event_ids:
            self._calls[call_id] = replace(
                frame, pending_event_ids=frame.pending_event_ids + (event_id,))

    def fail_contract(self, **details):
        violation = FailureContractViolation(**details)
        self.last_contract_violation = violation
        raise violation

    def validate_function_exit(self, call_id: int) -> None:
        """Validate this frame's unresolved references against its declared contract.

        The evaluator calls this after normal body completion or ReturnSignal,
        not when a fatal exception interrupts the body.
        """
        frame = self.get_call(call_id)
        for event_id in self.unresolved_pending(call_id):
            event = self.get_event(event_id)
            if event.failure_id not in frame.declared_failure_contract:
                self.fail_contract(
                    failure_id=event.failure_id, origin=event.origin,
                    violating_call_id=call_id,
                    violating_function_or_builtin=frame.function_name,
                    declared_contract=frame.declared_failure_contract,
                    boundary_kind="function", event_id=event_id)

    def resolve(self, event_id: int) -> FailureEvent:
        event = self.get_event(event_id)
        # The enclosing handler owns the final decision for its event.
        if event.status is FailureStatus.UNRESOLVED and event_id not in self._binding_recoveries:
            event = replace(event, status=FailureStatus.RESOLVED)
            self._events[event_id] = event
            # Keep frame references as propagation history. Live pending is
            # obtained through unresolved_pending, using event status as truth.
        return event

    def run_handler(self, event_id: int, handler, *, binding_recovery=False):
        """Run with cause attribution, without changing resolution status."""
        self.get_event(event_id)
        owns_recovery = binding_recovery and event_id not in self._binding_recoveries
        if owns_recovery:
            self._binding_recoveries.add(event_id)
        token = self._handling_event.set(event_id)
        try:
            result = handler()
        finally:
            self._handling_event.reset(token)
            if owns_recovery:
                self._binding_recoveries.remove(event_id)
        return result


class _CallScope:
    """Class-based scope: do not mutate frozen RaisedFailure traceback fields."""

    def __init__(self, context, name, contract, type_bindings, source_pos):
        self.context, self.name, self.contract = context, name, contract
        self.type_bindings = type_bindings
        self.source_pos = source_pos

    def __enter__(self):
        self.parent = self.context.current_call_id
        self.frame = self.context.create_call(self.name, parent_call_id=self.parent,
                                              declared_failure_contract=self.contract,
                                              type_bindings=self.type_bindings,
                                              source_pos=self.source_pos)
        self.token = self.context._current_call.set(self.frame.call_id)
        return self.frame

    def __exit__(self, exc_type, exc, traceback):
        try:
            if self.parent is not None and not isinstance(exc, (FailureContractViolation, ValueContractViolation)):
                for event_id in self.context.unresolved_pending(self.frame.call_id):
                    self.context.add_pending(self.parent, event_id)
        finally:
            self.context._current_call.reset(self.token)
        return False
