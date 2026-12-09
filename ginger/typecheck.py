import re
from itertools import product
from dataclasses import dataclass, replace
from typing import Dict, Optional, Sequence
from .errors import TypecheckError
from .type_identity import bind_type, type_identity_key
from .string_value import STRING_MAX_LENGTH
from .numeric import float_value_error, can_widen, INT_MIN, INT_MAX, INT64_MIN, INT64_MAX
from .builtin import builtin_failure_contract
from .symbols_builder import (build_symbols, thunk_result, normalize_types, ResolvedCall,
                              _same_type, signature_contract, cmp_signature_contract, guarantee_satisfies, guarantee_method)
from ginger.core.failure_spec import FailureId, FailureSet, EMPTY_FAILURES
from ginger.core.failure_contract import (
    CandidateFailure, FailureContract, contains_variable, substitute_contract, union_contracts, uncovered_contract,
)
from .diagnostics import Diagnostics

from .ast import (
    ResolveExpr, HandlerReturnStmt,
    VarDecl,
    AssignStmt,
    RequireClause,
    RequireIn,
    RequireGuarantees,
    Expr,
    CallExpr,
    IdentExpr,
    IntLit,
    Int64Lit,
    FloatLit,
    StringLit,
    ExprStmt,
    ResolveStmt,
    FuncDecl,
    ReturnStmt,
    TypeRef,
)

@dataclass(frozen=True)
class FreshCause:
    # Effect indices are local to one analysis (including resolve expressions).
    analysis: object
    write_index: int
    failure: FailureId


@dataclass(frozen=True)
class ValueProof:
    guaranteed: bool = False
    fresh_causes: frozenset[FreshCause] = frozenset()

    def holds_for(self, cause):
        return self.guaranteed or cause in self.fresh_causes


@dataclass(frozen=True)
class Binding:
    ty: TypeRef
    mutable: bool   # let=False, var=True
    latest_write_failures: FailureSet = EMPTY_FAILURES
    value: ValueProof = ValueProof()
    forced_value: ValueProof = ValueProof()

def same_type(a: TypeRef, b: TypeRef) -> bool:
    return _same_type(a, b)

def compatible(actual, declared):
    return same_type(actual, declared) or can_widen(actual, declared)


def effect_expr(expr: Expr, env: Dict[str, Binding], syms) -> FailureSet:
    # Concrete call sites retain the existing FailureSet interface. A generic
    # expression's conservative projection is useful for latent upper bounds.
    return symbolic_effect_expr(expr, env, syms).potential_failures()


def latent_contract(typ: TypeRef) -> FailureContract:
    return FailureContract(typ.latent_failures or EMPTY_FAILURES, typ.latent_conditions)


def symbolic_effect_expr(expr: Expr, env: Dict[str, Binding], syms) -> FailureContract:
    if isinstance(expr, (IntLit, Int64Lit, FloatLit, StringLit, IdentExpr)):
        return FailureContract()
    if isinstance(expr, ResolveExpr):
        return union_contracts(symbolic_effect_expr(expr.expr, env, syms), *(
            analyze_local_statements(h.body.stmts, env.copy(), syms,
                                     preserve_occurrences=True) for h in expr.handlers))
    if isinstance(expr, CallExpr):
        return symbolic_effect_call(expr, env, syms)


def satisfies_effect_requirements(typ, requirements, syms):
    for req in requirements:
        if isinstance(req, RequireIn) and typ not in syms.typegroups[req.group_name]:
            return False
        if isinstance(req, RequireGuarantees) and req.guarantee_name not in syms.type_guarantees.get(typ, ()):
            return False
    return True


class _UnresolvedOpaqueMember(Exception):
    """Structural membership cannot be disproved for a symbolic opaque type."""


def _structural_member_bindings(subject, member, bindings=None):
    """Match a symbolic type subject against one concrete typegroup member.

    Returning None proves a structural mismatch; unknown constraints remain
    conservatively reachable. The matcher never treats a type name as a glob.
    """
    bindings = {} if bindings is None else dict(bindings)
    if isinstance(subject, str):
        previous = bindings.get(subject)
        if previous is not None and previous != member:
            return None
        bindings[subject] = member
        return bindings
    if not isinstance(subject, TypeRef):
        return None
    if subject.symbolic:
        return _structural_member_bindings(subject.name, member, bindings)
    if subject.sigtype_name is not None:
        # Thunk<Saved> is opaque as a value, but its identity is canonical:
        # compare the contract name and type arguments, not its latent effect.
        # Returning None without comparing used to erase reachable failures
        # for Box<U, Thunk<Saved>> and other nested Thunk subjects.
        if contains_variable(subject):
            # A symbolic opaque contract cannot prove non-membership.
            # Leave such a failure condition intact at the caller boundary.
            raise _UnresolvedOpaqueMember
        return bindings if type_identity_key(subject) == member else None
    if isinstance(member, str):
        if subject.args or subject.name != member:
            return None
        return bindings
    if not isinstance(member, tuple) or len(member) != 2:
        return None
    name, args = member
    if subject.name != name or len(subject.args) != len(args):
        return None
    for pattern, concrete in zip(subject.args, args):
        bindings = _structural_member_bindings(pattern, concrete, bindings)
        if bindings is None:
            return None
    return bindings


def _requirements_allow_bindings(requirements, bindings, syms):
    """Only eliminate candidates disproved by known, concrete type constraints."""
    for requirement in requirements:
        subject = requirement.type_var
        if isinstance(subject, str):
            key = bindings.get(subject)
        elif isinstance(subject, TypeRef):
            concrete = bind_type(subject, {
                name: type_from_identity(key) for name, key in bindings.items()
            })
            key = None if contains_variable(concrete) else type_identity_key(concrete)
        else:
            key = None
        if key is None:
            continue
        if isinstance(requirement, RequireIn):
            if key not in syms.typegroups[requirement.group_name]:
                return False
        elif isinstance(requirement, RequireGuarantees):
            capabilities = syms.type_guarantees.get(key, ())
            if not any(guarantee_satisfies(
                    syms.guarantees, owned, requirement.guarantee_name)
                    for owned in capabilities):
                return False
    return True


def _conditional_declarations_cover_unconditional(failure_id, declared, requires, syms):
    """Prove every admissible instantiation satisfies *some* declaration.

    Only explicit finite RequireIn bounds establish a closed candidate space.
    Check the structural declared subject under each concrete assignment,
    rather than assuming that only a bare U can cover an unconditional effect.
    Unknown variables and incomplete/large domains never discharge a failure.
    """
    conditions = [clause for clause in declared.conditional
                  if clause.failure_id == failure_id]
    if not conditions:
        return False

    def subject_variables(subject):
        if isinstance(subject, str):
            return {subject}
        if not isinstance(subject, TypeRef):
            return set()
        if subject.symbolic:
            return {subject.name}
        result = set()
        for argument in (*subject.args, *subject.sigtype_args):
            result.update(subject_variables(argument))
        return result

    mentioned = set().union(*(subject_variables(c.type_var) for c in conditions))
    bounds = {}
    for req in requires:
        if (isinstance(req, RequireIn) and isinstance(req.type_var, str)
                and req.type_var in mentioned):
            bounds.setdefault(req.type_var, []).append(
                syms.typegroups[req.group_name])
    if not bounds:
        return False

    domains = []
    for variable in sorted(bounds):
        domain = set.intersection(*(set(group) for group in bounds[variable]))
        if not domain:
            return False  # Do not prove coverage from an empty candidate set.
        domains.append((variable, tuple(domain)))

    # Avoid a combinatorial explosion in static checking. An unproven
    # conditional must be retained, never treated as impossible.
    combinations = 1
    for _, domain in domains:
        combinations *= len(domain)
        if combinations > 1024:
            return False

    viable = False
    for values in product(*(domain for _, domain in domains)):
        binding_keys = dict(zip((name for name, _ in domains), values))
        if not _requirements_allow_bindings(requires, binding_keys, syms):
            continue
        viable = True
        replacements = {
            name: type_from_identity(key) for name, key in binding_keys.items()
        }
        def clause_matches(clause):
            subject = (TypeRef(clause.type_var, declared_variable=True)
                       if isinstance(clause.type_var, str) else clause.type_var)
            concrete = bind_type(subject, replacements)
            return (not contains_variable(concrete)
                    and clause.matches(type_identity_key(concrete), syms.typegroups))
        if not any(clause_matches(clause) for clause in conditions):
            return False
    return viable


def reachable_signature_contract(contract, requirements, syms):
    clauses = set()
    for clause in contract.conditional:
        if isinstance(clause.type_var, TypeRef) and clause.type_var.sigtype_name is not None:
            # A Thunk/SigType identity has an independent normalization path.
            # Do not treat an unsupported match as proof of impossibility.
            clauses.add(clause)
            continue
        members = syms.typegroups[clause.group_name]
        try:
            candidates = {
                member: bindings for member in members
                if (bindings := _structural_member_bindings(clause.type_var, member)) is not None
            }
        except _UnresolvedOpaqueMember:
            # Unresolved structure is not evidence that the condition is
            # unreachable. Keep the entire condition rather than dropping it.
            clauses.add(clause)
            continue
        if not candidates:
            # A concrete or structural subject cannot inhabit this group.
            continue
        reachable = {
            member for member, bindings in candidates.items()
            if _requirements_allow_bindings(requirements, bindings, syms)
        }
        if not reachable:
            # Proven unreachable under the caller's available constraints.
            continue
        if isinstance(clause.type_var, TypeRef):
            # When there is only one symbolic variable, project each exact
            # group member onto that variable (Box<U> -> U=Int). For two or
            # more variables keep the *whole concrete member* associated with
            # its structural subject (Pair<U,V> -> Pair<Int,String>), so a
            # later coverage check can evaluate correlated U and V together.
            matches = [candidates[member] for member in reachable]
            if matches and all(len(binding) == 1 for binding in matches):
                variables = {next(iter(binding)) for binding in matches}
                if len(variables) == 1:
                    variable, = variables
                    clauses.update(CandidateFailure(
                        clause.failure_id, variable, binding[variable])
                        for binding in matches)
                    continue
            clauses.update(CandidateFailure(
                clause.failure_id, clause.type_var, member)
                for member in reachable)
        elif reachable == members:
            clauses.add(clause)
        else:
            clauses.update(CandidateFailure(
                clause.failure_id, clause.type_var, member) for member in reachable)
    return FailureContract(contract.unconditional, frozenset(clauses))


def type_from_identity(key):
    if isinstance(key, str):
        return TypeRef(key)
    name, args = key
    return TypeRef(name, tuple(type_from_identity(arg) for arg in args))


def symbolic_effect_call(call: CallExpr, env: Dict[str, Binding], syms) -> FailureContract:

    if call.callee not in syms.sigs:
        raise TypecheckError(f"call to undeclared function '{call.callee}'")
    
    sig = syms.sigs[call.callee]
    if call.callee == "thunk":
        return FailureContract()
    if call.callee == "force":
        arg = call.args[0].expr
        # Use the type checked with its original context, including generic calls.
        typ = syms.expression_types.get(id(arg))
        if typ is None:
            typ = type_expr(arg, None, env, syms)
        contract = latent_contract(normalize_types(typ, syms.failuresets))
        return union_contracts(symbolic_effect_expr(arg, env, syms), contract)

    if len(call.args) != len(sig.params):
        raise TypecheckError(
            f"argument count mismatch in call to {sig.name}: expected {len(sig.params)}, got {len(call.args)}"
            )
    
    # 引数側のeffect
    arg_effects: list[FailureContract] = []

    for a in call.args:
        # pos only
        arg_effects.append(symbolic_effect_expr(a.expr, env, syms))

    if id(call) not in syms.resolved_calls:
        type_expr(call, None, env, syms)
    resolved = syms.resolved_calls[id(call)]
    callee_eff = substitute_contract(signature_contract(syms, call.callee),
                                     resolved.type_bindings, syms.typegroups)
    callee_eff = reachable_signature_contract(callee_eff, resolved.caller_requirements, syms)
    if call.callee not in syms.funcs:
        implementation_effect = builtin_failure_contract(
            EMPTY_FAILURES, resolved.implementation, direct_builtin=sig.builtin is not None)
        if resolved.deferred_guarantee is not None:
            # Inherited methods dispatch through their declaring guarantee.
            # Collect effects from that same implementation set, not the
            # child's name, or generic callers can silently lose failures.
            owner = guarantee_method(
                syms.guarantees, resolved.deferred_guarantee, resolved.deferred_method
            )
            if owner is None:
                raise TypecheckError(
                    f"unknown inherited method '{resolved.deferred_method}' "
                    f"in guarantee '{resolved.deferred_guarantee}'"
                )
            for typ, guarantee, method in syms.impls:
                if (guarantee != owner[0] or method != resolved.deferred_method
                        or resolved.deferred_guarantee not in syms.type_guarantees.get(typ, ())
                        or not satisfies_effect_requirements(typ, resolved.deferred_requirements, syms)):
                    continue
                implementation, projection = syms.resolve_method(
                    typ, guarantee, method, resolved.comparison_projection)
                candidate_failures = builtin_failure_contract(EMPTY_FAILURES, implementation, direct_builtin=False)
                if projection is not None:
                    cmp_effect = cmp_signature_contract(syms, type_from_identity(typ))
                    candidate_failures |= cmp_effect.concrete_failures()
                clauses = frozenset(CandidateFailure(fid, resolved.deferred_type_var, typ)
                                    for fid in candidate_failures)
                extra = uncovered_contract(FailureContract(conditional=clauses), callee_eff, syms.typegroups)
                callee_eff = union_contracts(callee_eff, extra)
        elif resolved.comparison_projection is not None:
            callee_eff = union_contracts(callee_eff, cmp_signature_contract(
                syms, resolved.parameter_types[0]))
        callee_eff = union_contracts(callee_eff, FailureContract(implementation_effect))

    return union_contracts(callee_eff, *arg_effects)

# =====================
# Type inference helpers
# =====================

def resolve_typeref(t: TypeRef, tmap: Dict[str, TypeRef], typegroups=None) -> TypeRef:
    if t.sigtype_name is not None:
        return t
    if t.symbolic:
        if t.name not in tmap:
            raise TypecheckError(f"cannot determine type variable '{t.name}'")
        return tmap[t.name]
    return TypeRef(t.name, tuple(resolve_typeref(a, tmap, typegroups) for a in t.args))

# =====================
# Typechecking
# =====================

def resolve_failure_ids(item, env):
    if item.target not in env:
        raise TypecheckError(f"unknown identifier '{item.target}' in resolve")
    binding = env[item.target]
    if not binding.mutable:
        raise TypecheckError(f"cannot resolve immutable binding '{item.target}'; target must be var")
    resolve_failures = set()
    for handler in item.handlers:
        try:
            fid = FailureId(handler.failure_name)
        except ValueError:
            raise TypecheckError(f"unknown failure '{handler.failure_name}' in resolve") from None
        if fid in resolve_failures:
            raise TypecheckError(f"duplicate failure '{handler.failure_name}' in resolve")
        if binding.latest_write_failures and fid not in binding.latest_write_failures:
            raise TypecheckError(
                f"cannot resolve '{handler.failure_name}': latest write of '{item.target}' "
                f"has no declared or inferred {handler.failure_name} failure"
            )
        resolve_failures.add(fid)
    return resolve_failures


def typecheck_program(prog, diags: Diagnostics, *, syms=None) -> Dict[str, Binding]:

    if syms is None:
        syms = build_symbols(prog)
        prog = normalize_types(prog, syms.failuresets)
    typecheck_func_bodies(syms)
    env: Dict[str, Binding] = {}
    statements = [item for item in prog.items if isinstance(item, (ResolveStmt, VarDecl, AssignStmt, ExprStmt))]
    analyze_local_statements(statements, env, syms,
                             lambda st, local: typecheck_binding_or_expression(st, local, syms),
                             diagnostics=diags)
    return env


def typecheck_binding_or_expression(stmt, env, syms, requirements=()) -> FailureSet:
    """Check the existing statements shared by top level and resolve blocks."""
    if isinstance(stmt, VarDecl):
        if stmt.name in env:
            raise TypecheckError(f"variable '{stmt.name}' already defined")
        type_expr(stmt.expr, expected=stmt.typ, env=env, syms=syms, requirements=requirements)
        eff = effect_expr(stmt.expr, env=env, syms=syms)
        env[stmt.name] = Binding(stmt.typ, stmt.mutable, eff)
        return eff
    if isinstance(stmt, AssignStmt):
        if stmt.name not in env:
            raise TypecheckError(f"unknown identifier '{stmt.name}'")
        binding = env[stmt.name]
        if not binding.mutable:
            raise TypecheckError(f"cannot assign to immutable binding '{stmt.name}'")
        syms.binding_types[id(stmt)] = binding.ty
        type_expr(stmt.expr, expected=binding.ty, env=env, syms=syms, requirements=requirements)
        eff = effect_expr(stmt.expr, env=env, syms=syms)
        env[stmt.name] = Binding(binding.ty, binding.mutable, eff)
        return eff
    if isinstance(stmt, ExprStmt):
        typ = type_expr(stmt.expr, expected=None, env=env, syms=syms, requirements=requirements)
        if not same_type(typ, TypeRef("Unit")):
            raise TypecheckError(f"only Unit expression are allowed as statements, got '{typ}'")
        return effect_expr(stmt.expr, env=env, syms=syms)
    raise TypecheckError(f"unsupported statement in resolve handler: {stmt!r}")

def typecheck_func_bodies(syms) -> None:

    # func のローカル束縛・式・return 型を sig に照合する
    for item in syms.funcs.values():
        
        if not isinstance(item, FuncDecl):
            continue
        
        if item.name not in syms.sigs:
            # build_symbols で弾かれている想定だが保険として
            raise TypecheckError(f"func '{item.name}' has no corresponding sig '{item.name}'")
        
        sig = syms.sigs[item.name]

        requirements = sig.requires

        # 関数ローカル環境（引数束縛）
        fenv: Dict[str, Binding] = {}

        for p in item.params:
            fenv[p.name] = Binding(ty=p.typ, mutable=False)

        # ブロックを走査して return 型を集める
        ret_types: list[TypeRef] = []

        def check_local(st, env):
            if isinstance(st, ReturnStmt):
                rt = type_expr(st.expr, expected=sig.ret if sig.ret.name == "Thunk" else None, env=env, syms=syms, requirements=requirements)
                ret_types.append(sig.ret if can_widen(rt, sig.ret) else rt)
            elif isinstance(st, ExprStmt):
                type_expr(st.expr, expected=None, env=env, syms=syms, requirements=requirements)
            else:
                typecheck_binding_or_expression(st, env, syms, requirements=requirements)

        analyze_local_statements(item.body.stmts, fenv, syms, check_local)

        # returnがない場合は Unit に相当するものを返す
        if not ret_types:
            if sig.ret.name != "Unit":
                raise TypecheckError(f"func '{item.name}' must return '{sig.ret.name}', but has no return (implicit Unit)")
            # sig が Unit なら OK
            continue
        
        # return がある場合：型が揃っていることを確認（今は return は1種類であることを要求）
        first = ret_types[0]

        if any(not same_type(t, first) for t in ret_types):
            raise TypecheckError(f"func '{item.name}' has inconsistent return types: {ret_types}")
        
        if not compatible(first, sig.ret):
            raise TypecheckError(
                f"func '{item.name}' return type mismatch: sig expects '{sig.ret.name}', got '{first}'"
            )

    # Keep all existing type checks (including unreachable statements) ahead of effects.
    typecheck_func_failures(syms)


def may_leave_independent_pending(expr, syms, sources, visiting=frozenset()):
    """A successful value can carry pending events unrelated to its write.

    Return-only callees may ignore failed actuals. Without a strict path proof
    for those arguments, a multi-statement callee, or an opaque thunk, retain
    the contract conservatively.
    """
    if isinstance(expr, ResolveExpr):
        return True
    if not isinstance(expr, CallExpr) or expr.callee == "thunk":
        return False
    if expr.callee == "force":
        arg = expr.args[0].expr
        source = sources.get(arg.name) if isinstance(arg, IdentExpr) else arg
        if not isinstance(source, CallExpr) or source.callee != "thunk":
            return True
        return may_leave_independent_pending(source.args[0].expr, syms, {}, visiting)
    if any(may_leave_independent_pending(a.expr, syms, sources, visiting) for a in expr.args):
        return True
    if expr.callee in syms.funcs:
        if expr.callee in visiting:
            return True
        body = syms.funcs[expr.callee].body.stmts
        # Multiple failed actuals, or an ignored failed actual, can survive
        # independently of the returned value. Prove only the simple strict
        # path before any body operation can fail; otherwise stay conservative.
        failing = [a.name if expr.arg_style == "named" else p.name for p, a in zip(syms.funcs[expr.callee].params, expr.args)
                   if symbolic_effect_expr(a.expr, {}, syms).potential_failures()]
        if failing:
            first = body[0].expr if len(body) == 1 and isinstance(body[0], ReturnStmt) else None
            while (isinstance(first, CallExpr) and first.callee not in syms.funcs
                   and first.callee not in {"thunk", "force"} and first.args):
                first = first.args[0].expr
            if len(failing) != 1 or not isinstance(first, IdentExpr) or first.name != failing[0]:
                return True
        return (len(body) != 1 or not isinstance(body[0], ReturnStmt)
                or may_leave_independent_pending(body[0].expr, syms, {}, visiting | {expr.callee}))
    return False


def required_value_inputs(expr, syms):
    """Bindings that had values if this call generated a fresh failure."""
    if not isinstance(expr, CallExpr) or expr.callee in {"thunk", "force"}:
        return set()
    # A nested argument could fail before the implementation is reached.
    if not all(isinstance(a.expr, (IdentExpr, IntLit, Int64Lit, FloatLit, StringLit))
               for a in expr.args):
        return set()
    inputs = {i: a.expr.name for i, a in enumerate(expr.args) if isinstance(a.expr, IdentExpr)}
    func = syms.funcs.get(expr.callee)
    if func is None:
        return set(inputs.values())
    # A return-only wrapper around a strict builtin has the same prerequisite
    # for the parameters used by that builtin. Other callees can ignore NoValue.
    if len(func.body.stmts) != 1 or not isinstance(func.body.stmts[0], ReturnStmt):
        return set()
    returned = func.body.stmts[0].expr
    if not isinstance(returned, CallExpr) or returned.callee in syms.funcs:
        return set()
    required = required_value_inputs(returned, syms)
    return {name for i, name in inputs.items()
            if (expr.args[i].name if expr.arg_style == "named" else func.params[i].name) in required}


def analyze_local_statements(statements, env, syms, check=None, *, preserve_occurrences=False,
                             diagnostics=None):
    """Track latest writes per execution path, keeping effects from earlier writes."""
    analysis = object()
    effects = []
    origins = []
    independent = []

    def known_replacement_value(expr, scope):
        if isinstance(expr, IdentExpr) and expr.name in scope:
            return scope[expr.name].value
        if isinstance(expr, CallExpr):
            if expr.callee == "thunk":
                return ValueProof(True)
            if expr.callee == "force" and len(expr.args) == 1:
                return forced_value(expr.args[0].expr, scope)
            func = syms.funcs.get(expr.callee)
            if func and len(func.body.stmts) == 1 and len(expr.args) == len(func.params):
                ret = func.body.stmts[0]
                if isinstance(ret, ReturnStmt) and isinstance(ret.expr, IdentExpr):
                    for param, arg in zip(func.params, expr.args):
                        name = arg.name if expr.arg_style == "named" else param.name
                        if name == ret.expr.name:
                            return known_replacement_value(arg.expr, scope)
        return ValueProof(isinstance(expr, (IntLit, Int64Lit, FloatLit, StringLit)))

    def forced_value(expr, scope):
        if isinstance(expr, IdentExpr) and expr.name in scope:
            return scope[expr.name].forced_value
        if isinstance(expr, CallExpr) and expr.callee == "thunk" and len(expr.args) == 1:
            body = expr.args[0].expr
            if isinstance(body, (IdentExpr, IntLit, Int64Lit, FloatLit, StringLit)):
                return known_replacement_value(body, scope)
        return ValueProof()

    def statement(st, scope, latest, sources, protected, path_start, selected=None):
        if isinstance(st, ResolveStmt):
            return resolve(st, scope, latest, sources, protected, path_start, selected)
        if isinstance(st, AssignStmt) and st.name in protected:
            raise TypecheckError(f"cannot assign to outer binding '{st.name}' in resolve handler")
        # Snapshot the RHS before the type-check callback updates the target.
        guaranteed = known_replacement_value(st.expr, scope)
        forced = forced_value(st.expr, scope)
        if check:
            check(st, scope)
        contract = symbolic_effect_expr(st.expr, scope, syms)
        independent.append(diagnostics is None and may_leave_independent_pending(st.expr, syms, sources))
        if isinstance(st, (VarDecl, AssignStmt)):
            typ = st.typ if isinstance(st, VarDecl) else scope[st.name].ty
            mutable = st.mutable if isinstance(st, VarDecl) else scope[st.name].mutable
            scope[st.name] = Binding(typ, mutable, contract.potential_failures(), guaranteed, forced)
            latest[st.name] = {len(effects)}
            sources[st.name] = st.expr
        origins.append(id(st))
        effects.append(contract)

    def resolve(st, scope, latest, sources, protected, path_start, selected):
        handled = resolve_failure_ids(st, scope)
        incoming = latest[st.target]
        binding = scope[st.target]
        possible_failures = set(binding.latest_write_failures)
        possible_writes = set(incoming)
        recovers_selected = None
        forbidden = protected | (scope.keys() - {st.target})
        # Check common declarations even when no handler could execute them.
        for handler in st.handlers or [None]:
            start = len(effects)
            local, writes, values = scope.copy(), latest.copy(), sources.copy()
            cause = None
            if handler and len(incoming) == 1:
                index, = incoming
                fid = FailureId(handler.failure_name)
                cause = FreshCause(analysis, index, fid)
                if fid in binding.latest_write_failures:
                    # Only a fresh event from this write proves strict operands.
                    # Propagated events do not satisfy this condition.
                    for name in required_value_inputs(sources.get(st.target), syms):
                        operand = local[name]
                        if not operand.mutable:
                            proof = operand.value
                            local[name] = replace(operand, value=replace(
                                proof, fresh_causes=proof.fresh_causes | {cause}))
            for decl in st.declarations:
                statement(decl, local, writes, values, forbidden, start)
            if handler is not None:
                # This fact belongs only to this alternative. A later target
                # write changes the effect index, even for the same FailureId.
                for child in handler.body.stmts:
                    recovered = statement(child, local, writes, values, forbidden, start, cause)
                    if recovered is not None:
                        local[st.target] = replace(local[st.target], value=recovered)
                    if check and isinstance(child, ExprStmt) and diagnostics is None:
                        typ = syms.expression_types[id(child.expr)]
                        if not same_type(typ, TypeRef("Unit")):
                            raise TypecheckError(f"only Unit expression are allowed as statements, got '{typ}'")
            # A write with no fresh effects can still propagate NoValue.
            # Diagnostics retain their existing latest-write coverage rule.
            if (handler is None or binding.value.guaranteed
                    or (diagnostics is not None and not binding.latest_write_failures)):
                del effects[start:]
                del independent[start:]
                del origins[start:]
                continue
            possible_failures.update(local[st.target].latest_write_failures)
            possible_writes.update(writes[st.target])
            final_value = local[st.target].value
            direct_recovery = writes[st.target] != incoming and final_value.holds_for(cause)
            if (diagnostics is None and not preserve_occurrences and len(incoming) == 1
                    and direct_recovery):
                # Report a guaranteed recovery to the enclosing handler; only
                # the owner of the original effect may actually subtract it.
                if selected == cause:
                    recovers_selected = final_value
                index, = incoming
                # A nested handler cannot discharge an earlier write on paths
                # where its enclosing handler never ran.
                if index >= path_start and not independent[index]:
                    fid = FailureId(handler.failure_name)
                    old = effects[index]
                    effects[index] = FailureContract(old.unconditional - {fid},
                        frozenset(c for c in old.conditional if c.failure_id != fid))
        if diagnostics is not None:
            for index in incoming:
                if index < path_start:
                    continue
                old = effects[index]
                effects[index] = FailureContract(old.potential_failures() - handled)
        if possible_writes != incoming:
            # On paths where the old value proof holds, resolve is a no-op.
            scope[st.target] = replace(binding, latest_write_failures=frozenset(possible_failures))
            sources.pop(st.target, None)
        latest[st.target] = possible_writes

        return recovers_selected

    latest = {name: set() for name in env}
    sources = {}
    for st in statements:
        statement(st, env, latest, sources, frozenset(), 0)
        if isinstance(st, (ReturnStmt, HandlerReturnStmt)) and not check:
            break
    if diagnostics is not None:
        # One warning per source statement, including common declarations
        # checked on several alternative handler paths.
        warnings = {}
        for origin, contract in zip(origins, effects):
            warnings[origin] = warnings.get(origin, EMPTY_FAILURES) | contract.potential_failures()
        for failures in warnings.values():
            if failures:
                names = ", ".join(sorted(fid.value for fid in failures))
                diagnostics.warn("UNHANDLED_FAILURES", f"unhandled failures: {names}")
    return union_contracts(*effects)


def typecheck_func_failures(syms) -> None:
    for fname, func in syms.funcs.items():
        env = {p.name: Binding(ty=p.typ, mutable=False) for p in func.params}
        inferred_failures = analyze_local_statements(func.body.stmts, env, syms)
        declared_failures = signature_contract(syms, fname)
        missing = uncovered_contract(inferred_failures, declared_failures, syms.typegroups)
        if missing.unconditional:
            # A callee's unconditional failure may be conditional at a generic
            # caller when the caller admits only a proven finite set of types.
            # Keep it unless every reachable type is covered by the declaration.
            remaining = frozenset(
                fid for fid in missing.unconditional
                if not _conditional_declarations_cover_unconditional(
                    fid, declared_failures, syms.sigs[fname].requires, syms))
            missing = FailureContract(remaining, missing.conditional)
        if missing.potential_failures():
            def describe(contract):
                names = [f.value for f in contract.unconditional]
                names += [f"{c.failure_id.value} when {c.type_var} in {c.group_name}"
                          for c in contract.conditional if not isinstance(c, CandidateFailure)]
                names += [f"{c.failure_id.value} when {c.type_var} is {c.concrete_type}"
                          for c in contract.conditional if isinstance(c, CandidateFailure)]
                return ", ".join(sorted(names)) or "Never"
            names = describe(missing)
            declared = describe(declared_failures)
            raise TypecheckError(
                f"func '{fname}' may propagate undeclared failures: {names}; "
                f"declared failures: {declared}"
            )

def type_expr(expr, expected, env, syms, requirements=()):
    typ = _type_expr(expr, expected, env, syms, requirements)
    if expected is not None and not compatible(typ, expected):
        raise TypecheckError(f"type mismatch: expected {expected}, got {typ}")
    syms.expression_types[id(expr)] = typ
    return typ

def _type_expr(expr: Expr, expected: Optional[TypeRef], env: Dict[str, Binding], syms, requirements: Sequence[RequireClause] = ()) -> TypeRef:


    if isinstance(expr, ResolveExpr):
        typ = type_expr(expr.expr, expected, env, syms, requirements)
        seen = set()
        for handler in expr.handlers:
            try:
                fid = FailureId(handler.failure_name)
            except ValueError:
                raise TypecheckError(f"unknown failure '{handler.failure_name}' in resolve") from None
            if fid in seen:
                raise TypecheckError(f"duplicate failure '{handler.failure_name}' in resolve")
            seen.add(fid)
            if not any(isinstance(st, HandlerReturnStmt) for st in handler.body.stmts):
                raise TypecheckError(f"resolve expression handler '{handler.failure_name}' requires return")

            def check_handler(st, local):
                if isinstance(st, AssignStmt) and st.name in env:
                    raise TypecheckError(f"cannot assign to outer binding '{st.name}' in resolve expression handler")
                if isinstance(st, HandlerReturnStmt):
                    type_expr(st.expr, typ, local, syms, requirements)
                else:
                    typecheck_binding_or_expression(st, local, syms, requirements)
            analyze_local_statements(handler.body.stmts, env.copy(), syms, check_handler)
        return typ

    # literals
    if isinstance(expr, StringLit):
        length = len(expr.value)
        if length > STRING_MAX_LENGTH:
            raise TypecheckError(f"String literal length {length} exceeds {STRING_MAX_LENGTH}")
        t = TypeRef("String")
        if expected is not None and not compatible(t, expected):
            raise TypecheckError(f"type mismatch: expected {expected}, got {t}")
        return t

    if isinstance(expr, (IntLit, Int64Lit)):
    
        is64 = isinstance(expr, Int64Lit)
        t = TypeRef("Int64" if is64 else "Int")
        low, high = (INT64_MIN, INT64_MAX) if is64 else (INT_MIN, INT_MAX)
        if not low <= expr.value <= high:
            raise TypecheckError(f"{t.name} literal out of range: {expr.value} (expected {low}..{high})")

        if expected is not None and not compatible(t, expected):
            raise TypecheckError(f"type mismatch: expected {expected}, got {t}")

        return t

    if isinstance(expr, FloatLit):
        value_error = float_value_error(expr.value)
        if value_error == "non_finite":
            raise TypecheckError("Float literal must be finite")
        # Inspect the significand before conversion: nonzero may round to zero.
        nonzero_source = (expr.source_text is not None and
                          any(c in "123456789" for c in re.split("[eE]", expr.source_text)[0]))
        if expr.value == 0.0 and nonzero_source:
            raise TypecheckError("Nonzero Float literal must not round to zero")
        
        t = TypeRef("Float")

        if expected is not None and not compatible(t, expected):
            raise TypecheckError(f"type mismatch: expected {expected}, got {t}")

        return t

    # identifier
    if isinstance(expr, IdentExpr):
        
        if expr.name not in env:
            raise TypecheckError(f"unknown identifier '{expr.name}'")
        
        t = env[expr.name].ty

        if expected is not None and not compatible(t, expected):
            raise TypecheckError(f"type mismatch: expected {expected}, got {t}")
    
        return t

    # call
    if isinstance(expr, CallExpr):
        return type_call(expr, expected, env, syms, requirements=requirements)
    
def collect_type_evidence(formal: TypeRef, actual: TypeRef, evidence):
    """Match constructor arguments recursively; validate latent contracts separately."""
    if formal.symbolic:
        evidence.setdefault(formal.name, []).append(actual)
        return
    if formal.name != actual.name or len(formal.args) != len(actual.args):
        if can_widen(actual, formal):
            return
        raise TypecheckError(f"type mismatch: expected {formal}, got {actual}")
    for formal_arg, actual_arg in zip(formal.args, actual.args):
        collect_type_evidence(formal_arg, actual_arg, evidence)


def reconcile_type_evidence(name: str, evidence: list[TypeRef]) -> TypeRef:
    """Choose a unique observed type accepting all evidence via safe widening."""
    observed = []
    for typ in evidence:
        if not any(same_type(typ, prior) for prior in observed):
            observed.append(typ)
    candidates = [candidate for candidate in observed
                  if all(same_type(actual, candidate) or can_widen(actual, candidate)
                         for actual in observed)]
    if not candidates:
        names = " and ".join(sorted(t.name for t in observed))
        raise TypecheckError(f"cannot reconcile {names} for type variable '{name}'")
    if len(candidates) != 1:
        raise TypecheckError(f"ambiguous evidence for type variable '{name}': {candidates}")
    return candidates[0]


def infer_call_bindings(sig, actual_types):
    evidence: Dict[str, list[TypeRef]] = {}
    for formal, actual in zip(sig.params, actual_types):
        try:
            collect_type_evidence(formal, actual, evidence)
        except TypecheckError as error:
            if sig.name == "div":
                raise TypecheckError("division expects Float operands. Write 1.0/2.0 or use toFloat(...).") from error
            raise
    tmap = {name: reconcile_type_evidence(name, candidates)
            for name, candidates in evidence.items()}
    for name in sig.type_params:
        if name not in tmap:
            raise TypecheckError(f"cannot determine type variable '{name}' in call to {sig.name}")
    return tmap


def type_call(call: CallExpr,expected: Optional[TypeRef],env: Dict[str, Binding],syms,requirements: Sequence[RequireClause] = ()) -> TypeRef:


    if call.callee in ("thunk", "force") and call.type_args is not None:
        raise TypecheckError(f"{call.callee} does not accept explicit type arguments")

    if call.callee in ("thunk", "force") and call.arg_style != "pos":
        raise TypecheckError("named arguments are not allowed for thunk/force")

    # =====================
    # special: thunk
    # =====================
    if call.callee == "thunk":
        if len(call.args) != 1:
            raise TypecheckError(
                f"argument count mismatch in call to thunk: expected 1, got {len(call.args)}"
            )
        arg_expr = call.args[0].expr

        if expected is None or not expected.sigtype_name:
            raise TypecheckError("thunk requires an explicit Thunk<SigTypeName> context")
        expected = normalize_types(expected, syms.failuresets)
        result_type = thunk_result(expected, syms)
        result = type_expr(arg_expr, result_type, env, syms, requirements)
        if not same_type(result, result_type):
            raise TypecheckError(f"Thunk result type mismatch: expected {result_type}, got {result}")
        effect = symbolic_effect_expr(arg_expr, env, syms)
        if uncovered_contract(effect, latent_contract(expected), syms.typegroups).potential_failures():
            raise TypecheckError(f"type mismatch: Thunk expression exceeds failure contract '{expected.sigtype_name}'")
        return expected

    # =====================
    # special: force
    # =====================
    if call.callee == "force":
        if len(call.args) != 1:
            raise TypecheckError(
                f"argument count mismatch in call to force: expected 1, got {len(call.args)}"
            )
        arg_expr = call.args[0].expr
        t = type_expr(arg_expr, None, env, syms, requirements)

        if t.name != "Thunk":
            raise TypecheckError("force expects Thunk")

        result_type = thunk_result(t, syms)
        if expected is not None and not compatible(result_type, expected):
            raise TypecheckError(f"type mismatch: expected {expected}, got {result_type}")

        return result_type

    # =====================
    # normal sig call
    # =====================
    if call.callee not in syms.sigs:
        raise TypecheckError(f"call to undeclared sig '{call.callee}'")

    sig = syms.sigs[call.callee]

    if len(call.args) != len(sig.params):
        raise TypecheckError(
            f"argument count mismatch in call to {sig.name}: "
            f"expected {len(sig.params)}, got {len(call.args)}"
        )

    if sig.type_params and call.type_args is None and not call.from_operator:
        raise TypecheckError(f"explicit type arguments required for {sig.name}")

    tmap = {}
    formals = sig.params
    if call.type_args is not None:
        if len(call.type_args) != len(sig.type_params):
            raise TypecheckError(f"type argument count mismatch in call to {sig.name}: "
                                 f"expected {len(sig.type_params)}, got {len(call.type_args)}")
        tmap = dict(zip(sig.type_params, call.type_args))
        formals = tuple(bind_type(t, tmap) for t in sig.params)

    argument_order = ()
    if call.arg_style == "named":
        if not sig.type_params or call.callee not in syms.funcs:
            raise TypecheckError(f"named arguments are not allowed for calls to sig '{sig.name}'")
        names = [p.name for p in syms.funcs[call.callee].params]
        labels = [arg.name for arg in call.args]
        if set(labels) != set(names):
            raise TypecheckError(f"named arguments must match parameters of '{sig.name}'")
        argument_order = tuple(names.index(label) for label in labels)
    argument_formals = [formals[i] for i in argument_order] if argument_order else formals
    actual_types = [type_expr(a.expr, formal if formal.name == "Thunk" else None, env, syms, requirements)
                    for a, formal in zip(call.args, argument_formals)]
    if call.from_operator and sig.type_params and call.type_args is None:
        tmap = infer_call_bindings(sig, actual_types)
        parameter_types = tuple(resolve_typeref(t, tmap, syms.typegroups) for t in sig.params)
    else:
        parameter_types = formals
    return_type = resolve_typeref(sig.ret, tmap, syms.typegroups)

    # =====================
    # ③ requireチェック
    # =====================
    symbolic_requirements = {}
    for req in sig.requires:

        if isinstance(req.type_var, TypeRef):
            concrete = resolve_typeref(req.type_var, tmap)
        elif req.type_var in tmap:
            concrete = tmap[req.type_var]
        else:
            raise TypecheckError(f"cannot check requirement: type variable '{req.type_var}' "
                                 f"not determined in call to {sig.name}")

        if concrete.symbolic:
            symbolic_requirements.setdefault(concrete.name, []).append(req)

        if isinstance(req, RequireIn):
            allowed = syms.typegroups.get(req.group_name, set())

            member = (RequireIn(concrete.name, req.group_name) in requirements
                      if concrete.symbolic else type_identity_key(concrete) in allowed)
            if not member:
                raise TypecheckError(
                    f"requirement not satisfied in call to {sig.name}: "
                    f"{req.type_var} in {req.group_name} required, "
                    f"but {req.type_var} = {concrete}"
                )

        elif isinstance(req, RequireGuarantees):
            guaranteed = (any(
                isinstance(proof, RequireGuarantees)
                and proof.type_var == concrete.name
                and guarantee_satisfies(syms.guarantees, proof.guarantee_name, req.guarantee_name)
                for proof in requirements
            ) if concrete.symbolic else req.guarantee_name in
                          syms.type_guarantees.get(type_identity_key(concrete), set()))
            if not guaranteed:
                raise TypecheckError(
                    f"requirement not satisfied in call to {sig.name}: "
                    f"{concrete} does not guarantee {req.guarantee_name}"
                )

    # Validate substituted parameters, including nominal Thunk contracts.
    for actual, parameter in zip(actual_types, argument_formals if argument_order else parameter_types):
        if not compatible(actual, parameter):
            if call.callee == "div":
                raise TypecheckError("division expects Float operands. Write 1.0/2.0 or use toFloat(...).")
            raise TypecheckError(f"type mismatch: expected {parameter}, got {actual}")

    implementation = None
    deferred_guarantee = None
    deferred_method = None
    deferred_type_var = None
    deferred_requirements = ()
    comparison_projection = None
    if call.callee not in syms.funcs:
        implementation = sig.builtin
        if implementation is None:
            dispatch_requirements = [r for r in sig.requires if isinstance(r, RequireGuarantees)]
            if len(dispatch_requirements) == 1:
                requirement = dispatch_requirements[0]
                # Derived comparison APIs select the existing Ord.cmp impl;
                # retain the projection for the same runtime builtin boundary.
                method = sig.name
                if requirement.guarantee_name == "Ord" and sig.name in {"balance", "slope", "gt", "lt"}:
                    method = "cmp"
                    comparison_projection = sig.name
                selected_type = (resolve_typeref(requirement.type_var, tmap)
                                 if isinstance(requirement.type_var, TypeRef) else tmap[requirement.type_var])
                if selected_type.symbolic:
                    if guarantee_method(syms.guarantees, requirement.guarantee_name, method):
                        deferred_guarantee = requirement.guarantee_name
                        deferred_method = method
                        deferred_type_var = selected_type.name
                        # Match callee subjects after substitution and caller
                        # subjects in their own scope. Applied subjects do not
                        # establish a bound on their individual type arguments.
                        deferred_requirements = (*symbolic_requirements[selected_type.name],
                                                 *(r for r in requirements if r.type_var == selected_type.name))
                else:
                    owner = guarantee_method(syms.guarantees, requirement.guarantee_name, method)
                    if owner is not None:
                        implementation, comparison_projection = syms.resolve_method(
                            type_identity_key(selected_type), owner[0], method, comparison_projection)
        # Symbolic guarantee dispatch selects its implementation in the runtime
        # frame; every other non-user call needs a selected implementation now.
        if implementation is None and deferred_guarantee is None:
            raise TypecheckError(f"no implementation for function '{sig.name}'")
    syms.resolved_calls[id(call)] = ResolvedCall(
        tmap, parameter_types, return_type, implementation, deferred_guarantee, deferred_method, comparison_projection, argument_order,
        deferred_requirements, deferred_type_var, tuple(requirements))
    return return_type
