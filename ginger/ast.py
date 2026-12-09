from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Union, Tuple, TYPE_CHECKING
from ginger.core.failure_spec import FailureSet

if TYPE_CHECKING:
    from ginger.core.failure_contract import ConditionalFailure

# =====================
# AST
# =====================

@dataclass(frozen=True)
class Program:
    items: List["TopLevel"]
    source_text: str | None = field(default=None, compare=False, repr=False)


TopLevel = Union[
    "FailureSetDecl",
    "GuaranteeDecl",
    "TypeDecl",
    "TypeGroupDecl",
    "RegisterDecl",
    "ImplDecl",
    "SigDecl",
    "SigRefDecl",
    "SigTypeDecl",
    "FuncDecl",
    "VarDecl",
    "AssignStmt",
    "ExprStmt",
    "ResolveStmt",
]


# --- statements ---

Stmt = Union[
    "VarDecl", 
    "AssignStmt",
    "ExprStmt", 
    "ReturnStmt",
    "HandlerReturnStmt",
    "ResolveStmt",
    ]

@dataclass(frozen=True)
class BlockStmt:
    stmts: List[Stmt]

@dataclass(frozen=True)
class ReturnStmt:
    expr: "Expr"
    source_pos: int | None = field(default=None, compare=False)

@dataclass(frozen=True)
class HandlerReturnStmt:
    expr: "Expr"
    source_pos: int | None = field(default=None, compare=False)


@dataclass(frozen=True)
class ResolveExpr:
    expr: "Expr"
    handlers: List["ResolveHandler"]
    source_pos: int | None = field(default=None, compare=False)


@dataclass(frozen=True)
class ResolveHandler:
    failure_name: str
    body: BlockStmt

@dataclass(frozen=True)
class ResolveStmt:
    target: str
    handlers: List[ResolveHandler]
    declarations: List[VarDecl] = field(default_factory=list)
    source_pos: int | None = field(default=None, compare=False)

@dataclass(frozen=True)
class ExprStmt:
    expr: "Expr"


# ---types ---

def is_typevar(name: str) -> bool:
    """Recognize a symbolic type-variable name, without checking scope or bindings."""
    return len(name) == 1 and name.isalpha() and name.isupper()


@dataclass(frozen=True)
class TypeRef:
    name: str  # Int, Float, String, Self, T, Number, etc.
    args: Tuple["TypeRef",...] = ()
    # Source names are resolved before type checking; args contain only type arguments.
    failure_specs: Tuple[str | "FailureSetRef", ...] | None = None
    latent_failures: FailureSet | None = None
    latent_conditions: frozenset["ConditionalFailure"] = frozenset()
    # A contract reference is never a concrete type argument or a type variable.
    sigtype_name: str | None = None

    sigtype_args: Tuple["TypeRef", ...] = ()
    declared_variable: bool = field(default=False, compare=False, repr=False)

    @property
    def symbolic(self):
        return self.declared_variable

    def __repr__(self):
        if self.sigtype_name is not None:
            arguments = f"<{', '.join(map(repr, self.sigtype_args))}>" if self.sigtype_args else ""
            return f"Thunk<{self.sigtype_name}{arguments}>"
        return (f"TypeRef(name={self.name!r}, args={self.args!r}, failure_specs={self.failure_specs!r}, "
                f"latent_failures={self.latent_failures!r}, latent_conditions={self.latent_conditions!r})")

@dataclass(frozen=True)
class Param:
    name: str
    typ: TypeRef


# --- guarantee/typegroup/register ---

@dataclass(frozen=True)
class FuncSig:
    name: str
    params: List[Param]
    ret: TypeRef

@dataclass(frozen=True)
class FailureSetDecl:
    name: str
    members: List[str | "ConditionalFailureDecl" | "FailureSetRef"]
    type_param: str | None = None


@dataclass(frozen=True)
class FailureSetRef:
    name: str
    argument: TypeRef


@dataclass(frozen=True)
class GuaranteeDecl:
    name: str
    methods: List[FuncSig]  # signatures declared by this guarantee
    extends: str | None = None  # parent capability, not an implementation

@dataclass(frozen=True)
class TypeDecl:
    name: str
    catalog: str | None = None
    special: str | None = None
    type_params: tuple[str, ...] = ()


@dataclass(frozen=True)
class TypeGroupDecl:
    name: str
    members: List[TypeRef]  # Concrete type members.

@dataclass(frozen=True)
class RegisterDecl:
    typ: TypeRef
    guarantee: str  # TypeGroup destination; legacy field name retained for internal callers.


# ---- impl (builtin mapping) ----

@dataclass(frozen=True)
class ImplMethod:
    name: str        # add
    builtin: str     # core.int.add

@dataclass(frozen=True)
class ImplDecl:
    typ: TypeRef
    guarantee: str
    methods: List[ImplMethod]


# ---- require clauses ----

RequireClause = Union["RequireIn", "RequireGuarantees"]

@dataclass(frozen=True)
class RequireIn:
    type_var: str | TypeRef     # T or an applied requirement subject
    group_name: str   # Number

@dataclass(frozen=True)
class RequireGuarantees:
    type_var: str | TypeRef
    guarantee_name: str   # Addable


# --- sig / func ---

@dataclass(frozen=True)
class ConditionalFailureDecl:
    failure_name: str
    type_var: str | TypeRef
    group_name: str


@dataclass(frozen=True)
class ComputationContract:
    name: str
    params: List[TypeRef]
    ret: TypeRef
    requires: List[RequireClause]
    failures: list[str | ConditionalFailureDecl | FailureSetRef] = field(default_factory=list)

@dataclass(frozen=True)
class SigTypeDecl(ComputationContract):
    type_params: tuple[str, ...] = ()


@dataclass(frozen=True)
class SigDecl(ComputationContract):
    builtin: str | None = None
    type_params: tuple[str, ...] = ()

@dataclass(frozen=True)
class SigRefDecl:
    name: str
    sigtype_name: str
    type_params: tuple[str, ...] = ()
    type_args: tuple[TypeRef, ...] = ()


@dataclass(frozen=True)
class FuncDecl:
    name: str
    params: List[Param]
    body: BlockStmt


# ---- code (binding) ----

@dataclass(frozen=True)
class VarDecl:
    mutable: bool
    typ: TypeRef
    name: str
    expr: "Expr"
    source_pos: int | None = field(default=None, compare=False)

@dataclass(frozen=True)
class AssignStmt:
    name: str
    expr: "Expr"
    source_pos: int | None = field(default=None, compare=False)


# ---- expressions ----

Expr = Union[
    "ResolveExpr",
    "BinaryExpr",
    "UnaryMinusExpr",
    "CallExpr", 
    "IdentExpr", 
    "StringLit",
    "IntLit",
    "Int64Lit",
    "FloatLit", 
    ]

@dataclass(frozen=True)
class IdentExpr:
    name: str
    source_pos: int | None = field(default=None, compare=False)

@dataclass(frozen=True)
class StringLit:
    value: str

@dataclass(frozen=True)
class IntLit:
    value: int

@dataclass(frozen=True)
class Int64Lit:
    value: int

@dataclass(frozen=True)
class FloatLit:
    value: float
    source_text: str | None = field(default=None, compare=False)

@dataclass(frozen=True)
class UnaryMinusExpr:
    operand: Expr
    source_pos: int | None = field(default=None, compare=False)


@dataclass(frozen=True)
class BinaryExpr:
    op: str     # { + | - | * | / }
    left: Expr
    right: Expr
    source_pos: int | None = field(default=None, compare=False)

@dataclass(frozen=True)
class PosArg:
    expr: Expr

@dataclass(frozen=True)
class NamedArg:
    name: str
    expr: Expr

Arg = Union[PosArg, NamedArg]

@dataclass(frozen=True)
class CallExpr:
    callee: str
    args: List[Arg]
    arg_style: str  # "pos" or "named"
    type_args: tuple[TypeRef, ...] | None = None
    from_operator: bool = False
    source_pos: int | None = field(default=None, compare=False)
