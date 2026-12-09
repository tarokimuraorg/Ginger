from typing import Dict, Optional, Any
from dataclasses import dataclass, field, replace
from contextvars import ContextVar
from .ast import TypeRef
from .type_identity import type_identity_key
from .numeric import widen_value
from .symbols_builder import (build_symbols, normalize_types, ResolvedCall,
                              instantiated_signature_failures, guarantee_method)
from .typecheck import typecheck_program, resolve_typeref
from .diagnostics import Diagnostics
from .errors import EvalError
from .builtin import builtin_failure_contract
from ginger.runtime.thunk import ThunkValue
from ginger.runtime.context import RuntimeContext
from ginger.runtime.builtin_bridge import invoke_builtin
from ginger.runtime.value_contract import ValueContractViolation, validate_runtime_value
from ginger.runtime.results import EvalResult, ExecutionResult, NoValue, Value as ProducedValue
from ginger.runtime.failures import FailureContractViolation, FailureStatus
from ginger.runtime.value_origin import ValueOrigin, make_origin

from .ast import (
    ResolveExpr, HandlerReturnStmt,
    FuncDecl,
    VarDecl,
    AssignStmt,
    Expr,
    CallExpr,
    IdentExpr,
    IntLit,
    Int64Lit,
    FloatLit,
    StringLit,
    BlockStmt,
    ReturnStmt,
    ExprStmt,
    ResolveStmt,
    RequireGuarantees,
)


# =====================
# Runtime
# =====================
Value = Any

@dataclass(frozen=True)
class Cell:
    """Immutable binding record; payload contents are not deep-frozen."""
    value: Value
    mutable: bool   # Binding may be rebound to a new Cell: let=False, var=True
    typ: Optional[TypeRef] = None
    # Source of the most recent successful binding write, not a value property.
    write_pos: int | None = field(default=None, compare=False)
    write_id: int | None = field(default=None, compare=False)
    value_origin: ValueOrigin | None = field(default=None, compare=False)

@dataclass(frozen=True)
class UninitializedBinding:
    """Missing value with related events and an explicit failed-write cause.

    Only live failed parameters carry parameter_call_id; ordinary writes and
    Thunk snapshots cannot propagate a missing value through identifier reads.
    """
    mutable: bool
    typ: TypeRef
    related_event_ids: tuple[int, ...]
    cause_event_id: int
    parameter_call_id: int | None = None
    flow_id: int | None = field(default=None, compare=False)

Binding = Cell | UninitializedBinding


class FunctionEnv(dict):
    """Call-local type substitution, also preserved by existing Thunk snapshots."""
    def __init__(self, type_bindings, values=()):
        super().__init__(values)
        self.type_bindings = type_bindings
        self.call_frame_id = None

    def copy(self):
        snapshot = FunctionEnv(self.type_bindings, self)
        snapshot.call_frame_id = self.call_frame_id
        return snapshot


def thunk_snapshot(env):
    """Captured missing values stay fatal, even when forced in the owning call."""
    if env is None:
        return None
    snapshot = env.copy()
    for name, binding in snapshot.items():
        if isinstance(binding, UninitializedBinding):
            snapshot[name] = replace(binding, parameter_call_id=None)
    return snapshot


def instantiated_type(typ, env, syms):
    frame_id = getattr(env, "call_frame_id", None)
    bindings = (_active_runtime.get().get_call(frame_id).type_bindings
                if frame_id is not None else getattr(env, "type_bindings", {}))
    return resolve_typeref(typ, bindings, syms.typegroups)


@dataclass
class ReturnSignal(Exception):
    result: EvalResult
    typ: TypeRef

@dataclass
class HandlerReturnSignal(Exception):
    result: EvalResult
    typ: TypeRef

_statement_scope: ContextVar[str] = ContextVar("ginger_statement_scope", default="<program>")

_active_runtime: ContextVar[RuntimeContext] = ContextVar("ginger_runtime")
# Diagnostic-only call-site metadata scoped to one user-function invocation.
_active_call_site: ContextVar[int | None] = ContextVar("ginger_call_site", default=None)
_active_parameter_origins: ContextVar[tuple[ValueOrigin | None, ...]] = ContextVar(
    "ginger_parameter_origins", default=())


def trace_missing(result: EvalResult, kind: str, label: str,
                  *, source_pos: int | None = None) -> EvalResult:
    """Observe NoValue transit without modifying Ginger evaluation semantics."""
    if not isinstance(result.value_result, NoValue) or result.cause_event_id is None:
        return result
    context = _active_runtime.get()
    step_id = context.record_value_flow(
        context.current_call_id, result.cause_event_id, kind, label,
        previous_step_id=result.flow_id, source_pos=source_pos)
    return replace(result, flow_id=step_id)


def prepare_typed_value(value, source_type, target_type, *, boundary, implementation):
    """Validate before conversion and publication; types come from checked source."""
    context = _active_runtime.get()
    try:
        validate_runtime_value(value, source_type, implementation=implementation,
                               call_id=context.current_call_id, boundary_kind=boundary)
        prepared = widen_value(value, source_type, target_type)
        if prepared is value and source_type == target_type == TypeRef("String"):
            return prepared
        validate_runtime_value(prepared, target_type, implementation=implementation,
                               call_id=context.current_call_id, boundary_kind=boundary)
        return prepared
    except ValueContractViolation as violation:
        context.last_value_contract_violation = violation
        raise


def eval_program(prog) -> ExecutionResult:
    context = RuntimeContext()
    environment: Dict[str, Binding] = {}
    try:
        _eval_program_with_context(prog, context, environment)
    except (FailureContractViolation, ValueContractViolation):
        # Fatal to Ginger; preserve the stopped execution for the host API.
        pass
    return ExecutionResult.from_context(environment, context)


def _eval_program_with_context(prog, context: RuntimeContext, environment=None) -> Dict[str, Binding]:
    """Internal evaluator entry; retains exception control flow for runtime tests.

    Root and user calls retain their own frames and share one history.
    ContextVar scopes the active runtime during recursive evaluation; captured
    FunctionEnv snapshots retain frame IDs for type substitution. Always restore on failure.
    """
    token = _active_runtime.set(context)
    scope_token = _statement_scope.set("<program>")
    try:
        context.source_text = getattr(prog, "source_text", None)
        with context.call("<program>"):
            return _eval_program(prog, {} if environment is None else environment)
    finally:
        _statement_scope.reset(scope_token)
        _active_runtime.reset(token)


def _eval_program(prog, env) -> Dict[str, Binding]:
    
    syms = build_symbols(prog)
    prog = normalize_types(prog, syms.failuresets)
    # Keep the exact checked expressions alive for runtime boundary/dispatch types.
    typecheck_program(prog, Diagnostics(), syms=syms)

    for index, item in enumerate(prog.items):
        if isinstance(item, ResolveStmt):
            eval_resolve_statement(item, env, syms)
        elif isinstance(item, (VarDecl, AssignStmt)):
            record_incomplete(item, index, eval_binding_statement(item, env, syms))
        elif isinstance(item, ExprStmt):
            record_incomplete(item, index, eval_expr(item.expr, env=env, syms=syms))

    return env


def eval_resolve_statement(stmt: ResolveStmt, env, syms):
    """Recover the direct cause of the target's latest failed write."""
    if stmt.target not in env:
        raise EvalError(f"unknown identifier '{stmt.target}'")
    context = _active_runtime.get()
    write = context.binding_write(stmt.target)
    for event_id in write.cause_event_ids:
        event = context.get_event(event_id)
        if event.status is FailureStatus.RESOLVED:
            continue
        handler = next((h for h in stmt.handlers
                        if h.failure_name == event.failure_id.value), None)
        if handler is None:
            continue
        write_binding = env[stmt.target]
        local = env.copy()

        def recover():
            for index, decl in enumerate(stmt.declarations):
                record_incomplete(decl, index, eval_binding_statement(decl, local, syms))
            eval_block(handler.body, local, syms)

        with context.handler_binding_scope(stmt.target):
            try:
                context.run_handler(event_id, recover)
            finally:
                env[stmt.target] = local[stmt.target]
        if context.binding_write(stmt.target).successful_writes > write.successful_writes:
            context.resolve(event_id)
            before = write_binding if isinstance(write_binding, UninitializedBinding) else None
            context.record_value_recovery(
                context.current_call_id, event_id, "binding", stmt.target,
                previous_step_id=before.flow_id if before is not None else None,
                source_pos=getattr(stmt, "source_pos", None))
        return


def record_incomplete(stmt, index, result):
    if isinstance(result.value_result, NoValue):
        context = _active_runtime.get()
        call_id = context.current_call_id
        source_pos = getattr(stmt, "source_pos", None)
        if source_pos is None:
            source_pos = getattr(getattr(stmt, "expr", None), "source_pos", None)
        context.record_incomplete(call_id, _statement_scope.get(), index,
                                  type(stmt).__name__, result.related_event_ids,
                                  cause_event_id=result.cause_event_id,
                                  source_pos=source_pos, flow_id=result.flow_id)


def eval_binding_statement(stmt, env, syms, outer=None):
    """Publish the RHS value or failure state, without reading the old value."""
    if isinstance(stmt, VarDecl):
        typ, mutable = instantiated_type(stmt.typ, env, syms), stmt.mutable
    else:
        if stmt.name not in env:
            raise EvalError(f"unknown identifier '{stmt.name}'")
        cell = env[stmt.name]
        if not cell.mutable:
            raise EvalError(f"cannot assign to immutable binding '{stmt.name}'")
        typ = instantiated_type(syms.binding_types[id(stmt)], env, syms)
        mutable = cell.mutable
    result = eval_expr(stmt.expr, env, syms, outer)
    if isinstance(result.value_result, NoValue):
        result = trace_missing(result, "binding_write", stmt.name,
                               source_pos=getattr(stmt, "source_pos", None))
        _active_runtime.get().record_binding_write(stmt.name, (result.cause_event_id,))
        env[stmt.name] = UninitializedBinding(
            mutable, typ, result.related_event_ids, result.cause_event_id,
            flow_id=result.flow_id)
        return result
    value = prepare_typed_value(
        result.value_result.value, expression_type(stmt.expr, env, syms, outer), typ,
        boundary="binding_write", implementation=stmt.name)
    context = _active_runtime.get()
    write_id = context.record_binding_write(stmt.name)
    origin = make_origin(
        "binding_write", stmt.name, call_id=context.current_call_id,
        source_pos=getattr(stmt, "source_pos", None), write_id=write_id,
        parents=(result.value_origin,))
    env[stmt.name] = Cell(
        value=value, mutable=mutable, typ=typ,
        write_pos=getattr(stmt, "source_pos", None), write_id=write_id,
        value_origin=origin)
    return EvalResult(ProducedValue(None), result.related_event_ids)

def eval_expr(expr: Expr, env: Dict[str, Binding], syms, outer: Optional[Dict[str, Binding]] = None) -> EvalResult:

    if isinstance(expr, ResolveExpr):
        original = eval_expr(expr.expr, env, syms, outer)
        if isinstance(original.value_result, ProducedValue):
            return original
        context = _active_runtime.get()
        event_id = original.cause_event_id
        event = context.get_event(event_id)
        handler = next((h for h in expr.handlers
                        if h.failure_name == event.failure_id.value), None)
        if handler is None or event.status is FailureStatus.RESOLVED:
            return trace_missing(original, "resolve_unhandled", "resolve",
                                 source_pos=expr.source_pos)
        first_event = context.next_event_id
        with context.handler_binding_scope():
            try:
                context.run_handler(event_id, lambda: eval_block(handler.body, env.copy(), syms, outer))
            except HandlerReturnSignal as signal:
                replacement = signal
            else:
                raise EvalError("resolve expression handler completed without return")
        ids = tuple(dict.fromkeys((*original.related_event_ids,
            *(e.event_id for e in context.failure_history if e.event_id >= first_event),
            *replacement.result.related_event_ids)))
        if isinstance(replacement.result.value_result, NoValue):
            return trace_missing(
                EvalResult(NoValue(), ids, replacement.result.cause_event_id,
                           replacement.result.flow_id),
                "resolve_failed", "resolve", source_pos=expr.source_pos)
        value = prepare_typed_value(replacement.result.value_result.value, replacement.typ,
                                    expression_type(expr, env, syms),
                                    boundary="resolve_return", implementation="resolve")
        context.resolve(event_id)
        context.record_value_recovery(
            context.current_call_id, event_id, "expression", "resolve",
            previous_step_id=original.flow_id, source_pos=expr.source_pos)
        return EvalResult(
            ProducedValue(value), ids, value_origin=make_origin(
                "resolve_value", "resolve", call_id=context.current_call_id,
                source_pos=expr.source_pos,
                parents=(replacement.result.value_origin,)))

    if isinstance(expr, (IntLit, Int64Lit)):
        return EvalResult(
            ProducedValue(int(expr.value)),
            value_origin=make_origin("literal", type(expr).__name__))

    if isinstance(expr, StringLit):
        return EvalResult(ProducedValue(expr.value),
                          value_origin=make_origin("literal", "StringLit"))

    if isinstance(expr, FloatLit):
        return EvalResult(ProducedValue(float(expr.value)),
                          value_origin=make_origin("literal", "FloatLit"))

    if isinstance(expr, IdentExpr):
        binding = env.get(expr.name)
        if binding is None and outer is not None:
            binding = outer.get(expr.name)
        if isinstance(binding, UninitializedBinding):
            context = _active_runtime.get()
            if (binding is env.get(expr.name)
                    and binding.parameter_call_id is not None
                    and binding.parameter_call_id == context.current_call_id
                    and context.get_event(binding.cause_event_id).status is FailureStatus.UNRESOLVED):
                return trace_missing(
                    EvalResult(NoValue(), binding.related_event_ids,
                               binding.cause_event_id, binding.flow_id),
                    "parameter_read", expr.name, source_pos=expr.source_pos)
            use_id = context.record_failed_value_use(
                context.current_call_id, expr.name, binding.cause_event_id,
                source_pos=expr.source_pos, flow_id=binding.flow_id)
            raise EvalError(
                f"cannot read uninitialized binding '{expr.name}' "
                f"(cause event IDs: {binding.related_event_ids})",
                causal_trace=context.causal_graph.explain_value_use(use_id))
        if binding is not None:
            value = binding.value
            # Host-constructed unchecked ASTs retain their low-level semantics.
            if id(expr) in syms.expression_types:
                typ = expression_type(expr, env, syms, outer)
                value = prepare_typed_value(value, typ, typ, boundary="value_read",
                                            implementation=expr.name)
            return EvalResult(ProducedValue(value), value_origin=binding.value_origin)
        raise EvalError(f"unknown identifier '{expr.name}'")

    if isinstance(expr, CallExpr):
        return eval_call(expr, env, syms, outer=outer)

    raise EvalError(f"unsupported expr node: {expr!r}")

def expression_type(expr, env, syms, outer=None):
    return instantiated_type(syms.expression_types[id(expr)], env, syms)


def eval_user_func(fname: str, args: list[Value], syms, caller_env: Dict[str, Binding],
                   resolved: ResolvedCall) -> EvalResult:
    """
    Run a user-defined func body.
    - Parameters are bound positionally, preserving failed argument bindings.
    - Parameters are immutable; local declarations retain their let/var mutability.
    - Runtime lookup checks locals, then caller_env via outer; checked function
      bodies can reference only parameters and local declarations.
    - ReturnSignal ends the body, including a return whose expression produces NoValue.
    """
    if fname not in syms.funcs:
        raise EvalError(f"unknown func '{fname}'")
    
    fdecl: FuncDecl = syms.funcs[fname]

    if len(args) != len(fdecl.params):
        raise EvalError(
            f"argument count mismatch in call to {fname}: expected {len(fdecl.params)}, got {len(args)}"
        )
    
    # local env: bind_parameters
    local = FunctionEnv(resolved.type_bindings)

    for p, v, typ in zip(fdecl.params, args, resolved.parameter_types):
        local[p.name] = (v if isinstance(v, UninitializedBinding)
                         else Cell(value=v, mutable=False, typ=typ))

    context = _active_runtime.get()
    contract = instantiated_signature_failures(syms, fname, resolved.type_bindings)
    with context.call(fname, contract, type_bindings=resolved.type_bindings,
                      source_pos=_active_call_site.get()) as frame:
        local.call_frame_id = frame.call_id
        for (name, binding), arg_origin in zip(
                tuple(local.items()), _active_parameter_origins.get()):
            if isinstance(binding, Cell):
                local[name] = replace(
                    binding, value_origin=make_origin(
                        "parameter", name, call_id=frame.call_id,
                        source_pos=frame.source_pos, parents=(arg_origin,)))
        for name, binding in local.items():
            if isinstance(binding, UninitializedBinding):
                flow_id = context.record_value_flow(
                    frame.call_id, binding.cause_event_id, "parameter", name,
                    previous_step_id=binding.flow_id, source_pos=frame.source_pos)
                local[name] = replace(
                    binding, parameter_call_id=frame.call_id, flow_id=flow_id)
        token = _statement_scope.set(fname)
        try:
            return_source = TypeRef("Unit")
            try:
                result = eval_block(fdecl.body, env=local, syms=syms, outer=caller_env)
            except ReturnSignal as rs:
                result, return_source = rs.result, rs.typ
                # Reaching return ends the function even when no value was produced.
            if isinstance(result.value_result, ProducedValue):
                result = EvalResult(
                    ProducedValue(prepare_typed_value(
                        result.value_result.value, return_source, resolved.return_type,
                        boundary="function_return", implementation=fname)),
                    result.related_event_ids,
                    value_origin=make_origin(
                        "return", fname, call_id=frame.call_id,
                        source_pos=frame.source_pos,
                        parents=(result.value_origin,)))
            ids = tuple(dict.fromkeys((*result.related_event_ids,
                                       *context.unresolved_pending(frame.call_id))))
            context.validate_function_exit(frame.call_id)
            return trace_missing(
                EvalResult(result.value_result, ids, result.cause_event_id,
                           result.flow_id, value_origin=result.value_origin),
                "function_result", fname, source_pos=frame.source_pos)
        finally:
            _statement_scope.reset(token)


def eval_call(expr: CallExpr, env: Dict[str, Binding], syms, outer: Optional[Dict[str, Binding]] = None):

    # 引数評価
    # --- thunk (遅延)---
    if expr.callee == "thunk":
        if len(expr.args) != 1:
            raise EvalError("thunk expects exactly 1 argument")
        arg_expr = expr.args[0].expr
        contract = expression_type(expr, env, syms, outer).latent_failures
        return EvalResult(ProducedValue(ThunkValue(arg_expr, thunk_snapshot(env), outer, contract)))
    
    # --- force (強制実行)---
    if expr.callee == "force":
        if len(expr.args) != 1:
            raise EvalError("force expects exactly 1 argument")
        result = eval_expr(expr.args[0].expr, env, syms, outer)
        if isinstance(result.value_result, NoValue):
            return trace_missing(result, "force_argument", "force",
                                 source_pos=expr.source_pos)
        v = result.value_result.value
        thunk_type = expression_type(expr.args[0].expr, env, syms, outer)
        v = prepare_typed_value(v, thunk_type, thunk_type,
                                boundary="force_argument", implementation="force")
        context = _active_runtime.get()
        first_event_id = context.next_event_id
        forced = eval_expr(v.expr, v.env, syms, v.outer)
        # The latent effect describes failures produced by this evaluation.
        # Reading a captured uninitialized binding raises EvalError above;
        # it does not produce a new event or reach this contract check.
        event_ids = tuple(event.event_id for event in context.failure_history
                          if event.event_id >= first_event_id)
        public_contract = expression_type(expr.args[0].expr, env, syms, outer).latent_failures
        for contract in (v.potential_failure_contract, public_contract):
            for event_id in event_ids:
                event = context.get_event(event_id)
                if event.status is FailureStatus.UNRESOLVED and event.failure_id not in contract:
                    context.fail_contract(
                        failure_id=event.failure_id, origin=event.origin,
                        violating_call_id=context.current_call_id,
                        violating_function_or_builtin="force",
                        declared_contract=contract, boundary_kind="thunk",
                        event_id=event_id)
        if isinstance(forced.value_result, ProducedValue):
            try:
                validate_runtime_value(
                    forced.value_result.value, expression_type(expr, env, syms, outer),
                    implementation="force", call_id=context.current_call_id,
                    boundary_kind="thunk")
            except ValueContractViolation as violation:
                context.last_value_contract_violation = violation
                raise
        return trace_missing(
            EvalResult(forced.value_result, tuple(dict.fromkeys(
                (*result.related_event_ids, *forced.related_event_ids))),
                forced.cause_event_id, forced.flow_id,
                value_origin=forced.value_origin),
            "force_result", "force", source_pos=expr.source_pos)

    is_user_func = expr.callee in syms.funcs
    argument_results = []
    argument_sources = []
    related_ids = []
    for argument in expr.args:
        result = eval_expr(argument.expr, env, syms, outer)
        related_ids.extend(result.related_event_ids)
        arg_expr = argument.expr
        if isinstance(arg_expr, IdentExpr):
            source_binding = env.get(arg_expr.name)
            if source_binding is None and outer is not None:
                source_binding = outer.get(arg_expr.name)
            argument_sources.append((
                "binding", arg_expr.name, arg_expr.source_pos,
                source_binding.write_pos if isinstance(source_binding, Cell) else None))
        elif isinstance(arg_expr, CallExpr):
            argument_sources.append((
                "expression", arg_expr.callee, arg_expr.source_pos, None))
        else:
            argument_sources.append((
                "expression", type(arg_expr).__name__,
                getattr(arg_expr, "source_pos", None), None))
        if isinstance(result.value_result, NoValue) and not is_user_func:
            return trace_missing(
                EvalResult(NoValue(), tuple(dict.fromkeys(related_ids)),
                           result.cause_event_id, result.flow_id),
                "skipped_builtin", expr.callee, source_pos=expr.source_pos)
        argument_results.append(result)

    actual_types = [expression_type(a.expr, env, syms, outer) for a in expr.args]
    checked = syms.resolved_calls[id(expr)]
    # Only substitute already inferred symbolic types for a generic function
    # frame. Never infer again from runtime values or from the caller's target.
    resolved = replace(
        checked,
        type_bindings={name: instantiated_type(typ, env, syms) for name, typ in checked.type_bindings.items()},
        parameter_types=tuple(instantiated_type(typ, env, syms) for typ in checked.parameter_types),
        return_type=instantiated_type(checked.return_type, env, syms),
    )
    if resolved.deferred_guarantee is not None:
        requirement = next(r for r in syms.sigs[expr.callee].requires
                           if isinstance(r, RequireGuarantees)
                           and r.guarantee_name == resolved.deferred_guarantee)
        selected_type = resolved.type_bindings[requirement.type_var]
        owner = guarantee_method(syms.guarantees, resolved.deferred_guarantee, resolved.deferred_method)
        resolved = replace(resolved, implementation=syms.impls.get(
            (type_identity_key(selected_type), owner[0], resolved.deferred_method)))
    if checked.argument_order:
        indices = sorted(range(len(argument_results)), key=checked.argument_order.__getitem__)
        argument_results = [argument_results[i] for i in indices]
        argument_sources = [argument_sources[i] for i in indices]
        actual_types = [actual_types[i] for i in indices]
    # Only user calls reach this boundary with NoValue. The diagnostic flow
    # identifies the argument without introducing a dummy Ginger value.
    args = []
    for result, actual, parameter in zip(
            argument_results, actual_types, resolved.parameter_types):
        if isinstance(result.value_result, NoValue):
            result = trace_missing(result, "argument", expr.callee,
                                   source_pos=expr.source_pos)
            args.append(UninitializedBinding(
                False, parameter, result.related_event_ids, result.cause_event_id,
                flow_id=result.flow_id))
        else:
            args.append(prepare_typed_value(
                result.value_result.value, actual, parameter,
                boundary="call_argument", implementation=expr.callee))

    if expr.callee in syms.funcs:
        site_token = _active_call_site.set(expr.source_pos)
        origin_token = _active_parameter_origins.set(
            tuple(item.value_origin for item in argument_results))
        try:
            result = eval_user_func(expr.callee, args, syms, env, resolved)
        finally:
            _active_parameter_origins.reset(origin_token)
            _active_call_site.reset(site_token)
        if isinstance(result.value_result, ProducedValue):
            return EvalResult(
                result.value_result,
                tuple(dict.fromkeys((*related_ids, *result.related_event_ids))),
                value_origin=make_origin(
                    "call", expr.callee,
                    call_id=_active_runtime.get().current_call_id,
                    source_pos=expr.source_pos, parents=(result.value_origin,)))
        return trace_missing(
            EvalResult(result.value_result,
                       tuple(dict.fromkeys((*related_ids, *result.related_event_ids))),
                       result.cause_event_id, result.flow_id),
            "call_result", expr.callee, source_pos=expr.source_pos)

    if resolved.implementation is None:
        raise EvalError(f"function '{expr.callee}' has no resolved runtime implementation")
    sig = syms.sigs[expr.callee]
    declared = instantiated_signature_failures(syms, expr.callee, resolved.type_bindings)
    contract = builtin_failure_contract(declared,
                                       resolved.implementation,
                                       direct_builtin=sig.builtin is not None)
    context = _active_runtime.get()
    result = invoke_builtin(resolved.implementation, args, contract, context, context.current_call_id,
                            return_type=resolved.return_type, parameter_types=resolved.parameter_types,
                            comparison_projection=resolved.comparison_projection,
                            source_pos=expr.source_pos)
    if isinstance(result.value_result, NoValue) and result.cause_event_id is not None:
        # All these operands were successfully evaluated before this builtin
        # emitted this event. Do not record values or infer root causes.
        for index, (kind, label, use_pos, write_pos) in enumerate(argument_sources, 1):
            context.record_failure_input(
                context.current_call_id, result.cause_event_id, index,
                kind, label, use_pos=use_pos, last_write_pos=write_pos,
                value_origin=argument_results[index - 1].value_origin)
    if isinstance(result.value_result, ProducedValue):
        return EvalResult(
            result.value_result,
            tuple(dict.fromkeys((*related_ids, *result.related_event_ids))),
            value_origin=make_origin(
                "builtin", expr.callee, call_id=context.current_call_id,
                source_pos=expr.source_pos,
                parents=tuple(item.value_origin for item in argument_results)))
    return trace_missing(
        EvalResult(result.value_result,
                   tuple(dict.fromkeys((*related_ids, *result.related_event_ids))),
                   result.cause_event_id, result.flow_id),
        "builtin_result", expr.callee, source_pos=expr.source_pos)


def eval_block(block: BlockStmt, env: Dict[str, Binding], syms, outer: Optional[Dict[str, Binding]] = None) -> EvalResult:
    for index, st in enumerate(block.stmts):
        if isinstance(st, (VarDecl, AssignStmt)):
            result = eval_binding_statement(st, env, syms, outer)
        elif isinstance(st, ResolveStmt):
            eval_resolve_statement(st, env, syms)
            continue
        elif isinstance(st, (ReturnStmt, HandlerReturnStmt)):
            result = eval_expr(st.expr, env=env, syms=syms, outer=outer)
            result = trace_missing(
                result, "handler_return" if isinstance(st, HandlerReturnStmt)
                else "return", "return", source_pos=st.source_pos)
            record_incomplete(st, index, result)
            # Value and NoValue both end the owning function or expression
            # handler; distinct signals keep nested return boundaries separate.
            signal = HandlerReturnSignal if isinstance(st, HandlerReturnStmt) else ReturnSignal
            raise signal(result, expression_type(st.expr, env, syms, outer))
        elif isinstance(st, ExprStmt):
            result = eval_expr(st.expr, env=env, syms=syms, outer=outer)
        else:
            raise EvalError(f"unsupported statement in func body: {st!r}")
        record_incomplete(st, index, result)
    # Reaching the end is normal Unit completion, independent of pending failures.
    return EvalResult(ProducedValue(None))
