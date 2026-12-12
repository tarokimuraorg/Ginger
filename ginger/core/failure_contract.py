"""Limited static contracts; runtime boundaries continue to use FailureSet."""

from dataclasses import dataclass, replace

from ginger.ast import TypeRef
from ginger.type_identity import TypeIdentityKey, bind_type, type_identity_key
from .failure_spec import FailureId, FailureSet, EMPTY_FAILURES, union_failures
from ginger.errors import TypecheckError


@dataclass(frozen=True)
class ConditionalFailure:
    failure_id: FailureId
    type_var: str | TypeRef
    group_name: str

    def matches(self, key, typegroups):
        return key in typegroups.get(self.group_name, ())


@dataclass(frozen=True)
class CandidateFailure:
    """Declared conditional permission reachable for one concrete type."""
    failure_id: FailureId
    type_var: str | TypeRef
    concrete_type: TypeIdentityKey

    def matches(self, key, typegroups):
        return key == self.concrete_type


@dataclass(frozen=True)
class FailureContract:
    unconditional: FailureSet = EMPTY_FAILURES
    conditional: frozenset[ConditionalFailure | CandidateFailure] = frozenset()

    def potential_failures(self) -> FailureSet:
        return union_failures(self.unconditional, (c.failure_id for c in self.conditional))

    def concrete_failures(self) -> FailureSet:
        if self.conditional:
            raise TypecheckError("cannot instantiate failure contract without concrete type bindings")
        return self.unconditional


def union_contracts(*contracts: FailureContract) -> FailureContract:
    unconditional = union_failures(*(c.unconditional for c in contracts))
    conditional = frozenset(clause for c in contracts for clause in c.conditional
                            if clause.failure_id not in unconditional)
    return FailureContract(unconditional, conditional)


def contains_variable(typ):
    return typ.symbolic or any(contains_variable(a) for a in (*typ.args, *typ.sigtype_args))


def substitute_contract(contract: FailureContract, bindings, typegroups) -> FailureContract:
    unconditional = set(contract.unconditional)
    conditional = set()
    for clause in contract.conditional:
        typ = (bind_type(clause.type_var, bindings) if isinstance(clause.type_var, TypeRef)
               else bindings.get(clause.type_var))
        if typ is None:
            raise TypecheckError(f"cannot determine type variable '{clause.type_var}' in failure condition")
        if typ.symbolic:
            conditional.add(replace(clause, type_var=typ.name))
        elif contains_variable(typ):
            conditional.add(replace(clause, type_var=typ))
        elif clause.matches(type_identity_key(typ), typegroups):
            unconditional.add(clause.failure_id)
    return union_contracts(FailureContract(frozenset(unconditional), frozenset(conditional)))
