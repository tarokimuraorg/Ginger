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
    """Inferred effect of the implementation selected for one dispatch type."""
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


def uncovered_contract(inferred: FailureContract, declared: FailureContract, typegroups) -> FailureContract:
    def type_from_key(key):
        if isinstance(key, str):
            return TypeRef(key)
        name, args = key
        return TypeRef(name, tuple(type_from_key(part) for part in args))

    def candidate_bindings(subject, member, bindings=None):
        """Recover correlated type-variable assignments from an exact member.

        For example, Pair<U,V> matching Pair<Int,String> proves U=Int and
        V=String *together*. A non-match or unresolved opaque SigType is not
        evidence that the candidate's failure is discharged.
        """
        bindings = {} if bindings is None else dict(bindings)
        if isinstance(subject, str):
            old = bindings.get(subject)
            if old is not None and old != member:
                return None
            bindings[subject] = member
            return bindings
        if not isinstance(subject, TypeRef):
            return None
        if subject.symbolic:
            return candidate_bindings(subject.name, member, bindings)
        if subject.sigtype_name is not None:
            if contains_variable(subject):
                return None
            return bindings if type_identity_key(subject) == member else None
        if not subject.args:
            return bindings if type_identity_key(subject) == member else None
        if not isinstance(member, tuple) or len(member) != 2:
            return None
        name, arguments = member
        if name != subject.name or len(arguments) != len(subject.args):
            return None
        for pattern, concrete in zip(subject.args, arguments):
            bindings = candidate_bindings(pattern, concrete, bindings)
            if bindings is None:
                return None
        return bindings

    def matches_declaration(other, inferred_clause, concrete_key):
        if other.type_var == inferred_clause.type_var:
            return other.matches(concrete_key, typegroups)
        if not isinstance(inferred_clause, CandidateFailure):
            return False
        bindings = candidate_bindings(inferred_clause.type_var, concrete_key)
        if bindings is None:
            return False
        # Substitute all variables established by *this concrete candidate*
        # into each declared condition. This supports Pair<U,V> covered by
        # "IOErr when U in I" without projecting away U/V correlation.
        pattern = (TypeRef(other.type_var, declared_variable=True)
                   if isinstance(other.type_var, str) else other.type_var)
        subject = bind_type(pattern, {
            name: type_from_key(key) for name, key in bindings.items()
        })
        return (not contains_variable(subject)
                and other.matches(type_identity_key(subject), typegroups))

    def covered(clause):
        if clause.failure_id in declared.unconditional or clause in declared.conditional:
            return True
        subjects = ((clause.concrete_type,) if isinstance(clause, CandidateFailure)
                    else typegroups[clause.group_name])
        declarations = [other for other in declared.conditional
                        if other.failure_id == clause.failure_id]
        return all(any(matches_declaration(other, clause, key)
                       for other in declarations) for key in subjects)

    return FailureContract(
        inferred.unconditional - declared.unconditional,
        frozenset(c for c in inferred.conditional
                  if not covered(c)),
    )
