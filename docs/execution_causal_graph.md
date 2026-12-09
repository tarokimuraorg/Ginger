# Execution causal graph (initial implementation)

Status: experimental, read-only runtime diagnostics on the current Python
interpreter, integrated with the existing main semantics from PR #108.
Reading an uninitialized binding propagates `NoValue`; binding `resolve`
recovers its original event only when the handler completes with a valid final
binding value. The causal graph records these events without changing failure
contracts, handler eligibility, evaluation order, or runtime semantics.

## Purpose

An execution may contain failures even if a later statement returns a normal
value. The graph records **what the runtime actually observed**, rather than
guessing that all failures in a function caused its result. Every execution
owns independent call IDs and failure event IDs.

The public API is `ExecutionResult.causal_graph`:

```python
from ginger.pipeline import run

result = run("var x: Float = div(1.0, 0.0)")
graph = result.causal_graph

print([node.label for node in graph.call_path(1)])
print([node.label for node in graph.cause_chain(1)])  # proven inter-failure causes only
print([node.label for node in graph.handling_chain(1)])  # handler nesting, not causation
print(graph.to_dot())

# Readable diagnosis for the first failed value-producing statement
print(result.explain_incomplete(1))
# Or inspect any recorded failure by its event ID
print(result.explain_failure(1))
```

An incomplete statement diagnostic uses the recorded *direct* `cause_event_id`
when available. If it is missing, the output explicitly says the direct cause
was not recorded; it does not promote merely related failures to causes.

### Missing values and fatal boundary violations

An ordinary read of an uninitialized binding now propagates `NoValue` and
does **not** raise `EvalError`. Query the incomplete-statement diagnostics
or the individual failure event for the exact cause and observed route:

```python
from ginger.pipeline import run

result = run("var x: Float = div(1.0, 0.0)\\nprint<Float>(x)")
print(result.explain_incomplete(2))
print(result.explain_failure(1))
```

The CLI does not fabricate a fatal error for this missing read. A genuine
`FailureContractViolation` with an event ID is still reported as a fatal
boundary error, including the causal explanation. `EvalError.causal_trace`
remains optional diagnostic metadata for actual fatal errors that have such
runtime evidence.

`to_dot()` returns text for Graphviz; Graphviz is not installed or executed by
Ginger. Paths are immutable snapshots of the same execution, with IDs local to
that execution.

## Nodes and edges

| Node kind | Meaning |
| --- | --- |
| `call` | One call frame (including `<program>`) |
| `failure` | One failure occurrence, with origin and resolved/unresolved status |
| `incomplete_statement` | A statement that finished without a value |

| Edge kind | Meaning |
| --- | --- |
| `calls` | A call frame nested under its caller |
| `records_failure` | The call frame in which a failure originated |
| `handling_context` | A failure occurred while handling another failure; **not proof of causation** |
| `executes` | Call frame containing an incomplete statement |
| `prevents_value` | The **direct** failure event that prevented the statement's value |
| `related_to` | Another event referenced by that statement; **not** evidence of causation |

Call nesting, handler nesting, and chronology do **not** imply that one failure
caused another. The existing runtime sets `FailureEvent.caused_by` when a
handler is active, which is a *control-flow context*, not evidence that the
original failure caused the later operation to fail. The graph therefore
exposes `handling_context` edges and `handling_chain()` separately from
`cause_chain()`. At present there is no proven failure-to-failure causation
record; `cause_chain(event_id)` contains only that event.

Likewise, `related_event_ids` may include failures from successful
subexpressions; only `cause_event_id` represents a direct missing-value cause.

## Source-aware diagnosis (phase 3)

The parser retains character offsets for calls, operators, binding writes,
and identifier reads; lowering preserves the source offset of arithmetic
operators. User-function call frames retain the caller's expression position,
so nested call paths show the source position of each call. Runtime failures
record the **failing expression's** position, not only the builtin
implementation name. Source locations are reported with
1-based line and column numbers and a short source-line excerpt.

The graph includes `value_flow` nodes for the read of a binding that has no
value. For an ordinary missing read, `binding_read` observes the original
failure ID and the identifier's exact source position; `propagates_to` links
it to the previous missing-value step. When the value is passed onward, the
last step is linked to the incomplete statement by `reported_missing_at`.
For example:

```ginger
var x: Float = div(1.0, 0.0)
print<Float>(x)
```

The second statement completes without a printed value and records a missing
value trace. `result.explain_incomplete(2)` shows both the original failure
location and the identifier transit on line 2. The diagnostic-only `value_use`
API remains available for explicitly recorded failed-value-use evidence, but
ordinary missing reads no longer generate fatal `value_use` records.

Directly constructed ASTs or host-injected failures may lack source text or
offsets; these are reported *without* fabricated line/column positions.
Each source offset is counted in Unicode characters, not UTF-8 bytes. The
source line excerpt is capped at 160 characters and centered near the
recorded source location to keep diagnostics bounded.

## NoValue propagation and value recovery (phase 4)

The graph now records **only observed missing-value transit** across a handful
of execution boundaries. It does not create a node for every successful
calculation. Each `ValueFlowStep` is linked to the same original failure
event ID and to the exact preceding transit step, if any.

- `builtin_result`: a failed builtin returned `NoValue`.
- `skipped_builtin`: a builtin was not invoked because an argument had no
  value. This does **not** claim the skipped builtin failed.
- `argument` / `parameter` / `parameter_read`: a missing argument was
  passed into a user function and read from that parameter.
- `binding_read`: an ordinary uninitialized binding was read and propagated
  its existing `NoValue` without inventing a new failure.
- `return` / `function_result` / `call_result`: a failed return passed
  across the function boundary and was received by its caller.
- `force_argument` / `force_result`: a missing value affected a thunk
  force operation.
- `binding_write`: the destination binding could not receive a normal value.
- `resolve_unhandled` / `resolve_failed`: a resolve expression did not
  produce a replacement (including a handler whose own result is NoValue).

The resulting graph uses `starts_missing_flow` from the failure event to the
first observed step, and `propagates_to` between steps. An incomplete statement
can be linked by `reported_missing_at`, and an explicitly recorded failed
value use by `attempted_use_at`. Existing `prevents_value` edges still identify the exact
direct failure cause. This is evidence about *where a missing value traveled*;
not evidence about what caused the underlying arithmetic error.

```python
result = run("var x: Float = div(1.0,0.0)")
print([(step.kind, step.label) for step in result.value_flow_steps])
print([node.label for node in result.causal_graph.flow_path(2)])
print(result.explain_incomplete(1))
```

When a `resolve` handler **actually produces a valid replacement value**, a
separate `ValueRecovery` record is appended, linked through
`recovered_value` (failure to recovery) and optionally `replaced_by` (missing
flow to recovery). Read `result.value_recoveries` or
`result.explain_recovery(1)`. A handler merely running or producing another
`NoValue` is not recorded as a successful recovery. **Value recovery does
not imply that a side effect succeeded, that I/O was rolled back, or that the
original failure never occurred.**

The new optional `flow_id` on evaluator results and uninitialized bindings is
**diagnostic metadata only**; the Ginger value and the existing `resolve`,
contract-checking, and evaluation rules remain unchanged.

## Inputs observed at the failing builtin (phase 5)

When a builtin **actually emits a recorded failure event**, the evaluator
captures a small, immutable input-site snapshot for each successfully evaluated
argument. These are accessible via `result.failure_inputs` and appear in
`result.explain_failure(event_id)`.

For example:

```ginger
var a: Float = add<Float>(5.0, 10.0)
var b: Float = div(a, 0.0)
```

The `DivideByZero` diagnosis can identify `a` as an observed input, the
source location at which it was read, and the **most recent successful binding
write** that supplied its value. This is a location in the program, not a
globally unique write-execution ID; repeated calls may refer to the same
source line in different executions.

The graph uses `observed_input` nodes linked to the failure by
`used_as_input`. Where a successful binding write location is known, a
`binding_write_site` node is linked to that input by `last_write_site`.

**These are data-use relationships, not proven root causes.** An argument
being observed by a failing division does not mean that argument was incorrect.
The graph deliberately does not promote `used_as_input` to `causes`.

This is a *bounded-by-failures* diagnostic: no input-history nodes are added
for fully successful builtins. Normal operand values (including strings or
other user data) are **never copied into the input snapshots**. A direct
identifier's most recent successful write location is retained as lightweight,
non-semantic `Cell` metadata; this is *not* yet a full provenance chain of
successful expressions, function arguments, or side effects. Missing source
metadata remains missing rather than being guessed.

## Bounded successful-value lineage (phase 6)

A successful value may carry a small immutable `ValueOrigin` tree in
interpreter metadata. It records how the value was produced by literals,
successful builtins, function parameters/returns/calls, `resolve` replacement,
and successful binding writes. **It does not carry any operand payload.**

When a builtin produces an actual failure event, each recorded `FailureInput`
captures the provenance snapshot of that operand. Only at that point is the
tree materialized as `value_origin` nodes and `contributed_value` edges
in the execution graph. `value_origin -> observed_input` uses
`provided_value`. None of these relationships is a proven error cause.

A successful binding write is assigned a **per-execution write ID**.
This distinguishes two writes executed on the same source line or inside
separate calls. The latest live `Cell` retains its compact provenance,
rather than accumulating a permanent global log of every successful write.

```ginger
var a: Float = add<Float>(5.0, 10.0)
var b: Float = mul<Float>(a, 2.0)
var c: Float = div(b, 0.0)
```

On `DivideByZero`, `result.explain_failure(1)` can show that input `b`
was last written by the multiplication, which itself consumed `a` from
an earlier addition. This describes *data lineage*, not what caused the
division-by-zero bug.

**Boundedness is explicit:** each origin is capped at 5 levels and at most
3 parent branches at a node. Truncation is reported in the diagnostic.
Normal successful operations do not allocate global graph history entries,
though their currently live values do carry this bounded metadata.
This is not a complete instruction trace, and a truncated lineage must
not be interpreted as exhaustive. Existing call/event history retention
remains governed by the separate design discussion in Issue #114.

## Scope limits

Source positions do not yet constitute a complete data-flow graph: ordinary
successfully evaluated expression dependencies, side-effect outcomes, file
paths, and arbitrary unexpected Python exceptions are not traced. Source
locations are attached to the *observed* failing builtin call or operator;
they are not guesses about the root bug inside the implementation.

## Boundaries

- Existing `FailureEvent` records and `CallFrame` IDs are reused without
  copying or re-registering events.
- Resolving a failure preserves the event and its ID; a newly obtained graph
  reflects its latest status, while an older graph remains a snapshot.
- The graph does not claim to know which handler resolved an event: the current
  runtime retains status but not a dedicated handler-execution event.
- Graph construction is on demand. The interpreter already retains all
  `CallFrame` and `FailureEvent` snapshots, so memory usage still grows with
  the number of calls and failures. This change does not claim to solve
  unbounded execution-history retention.
- The graph is *not* a complete instruction-by-instruction trace. Successful
  arithmetic operations and I/O effects are not represented unless existing
  runtime history explicitly records them.
- A separate `MissingValueError` exception is not implemented. Ordinary
  missing reads already propagate `NoValue`, and the graph uses incomplete
  statements and direct cause IDs to explain the observed execution.

Future versions can record handler invocation IDs, side-effect outcomes, and
additional data-dependency edges without assigning failures to variable values
or changing the semantics of `resolve`.
