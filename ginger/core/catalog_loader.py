import json
from pathlib import Path
from typing import Any, List, Union

from ginger.ast import (
    GuaranteeDecl,
    TypeDecl,
    TypeGroupDecl,
    FuncSig,
    Param,
    TypeRef,
    ImplDecl,
    ImplMethod,
    SigDecl,
    RequireGuarantees,
    ConditionalFailureDecl,
    RegisterDecl,
)

def _type_ref(obj: Any) -> TypeRef:

    if isinstance(obj, str):
        return TypeRef(obj)

    if isinstance(obj, dict) and "ref" in obj and isinstance(obj["ref"], str):
        name = obj["ref"]
        if name == "Thunk" and isinstance(obj.get("sigtype"), str) and not ({"args", "failures"} & obj.keys()):
            return TypeRef(name, sigtype_name=obj["sigtype"])
        args = [_type_ref(a) for a in obj.get("args", [])]
        return TypeRef(name, tuple(args),
                       tuple(obj["failures"]) if "failures" in obj else None)

    raise ValueError(f"Invalid type ref: {obj!r}")

def _param(obj: Any) -> Param:
    """
    Accepts:
        - {"name": "self", "type": {"ref": "Self"}}
        - {"name": "self", "typ": {"ref": "Self"}}  # tolerate current naming
    """
    if not isinstance(obj, dict):
        raise ValueError(f"Invalid param: {obj!r}")
    name = obj.get("name")
    if not isinstance(name, str):
        raise ValueError(f"Param.name must be str: {obj!r}")
    t = obj.get("type", obj.get("typ"))
    return Param(name, _type_ref(t))


def _require(obj: Any):
    """
    Currently supports:
        - {"kind": "guarantees", "type_var": "T", "guarantee": "Addable"}
    """
    if not isinstance(obj, dict):
        raise ValueError(f"Invalid require: {obj!r}")
    kind = obj.get("kind")
    if kind != "guarantees":
        raise ValueError(f"Unknown require.kind: {kind!r}")
    type_var = obj.get("type_var")
    guarantee = obj.get("guarantee")
    if not isinstance(type_var, str) or not isinstance(guarantee, str):
        raise ValueError(f"Invalid guarantees require: {obj!r}")
    return RequireGuarantees(type_var=type_var, guarantee_name=guarantee)


def _failure(obj: Any) -> str | ConditionalFailureDecl:
    if isinstance(obj, str):
        return obj
    if not isinstance(obj, dict) or set(obj) != {"failure", "when"}:
        raise ValueError(f"Invalid conditional failure: {obj!r}")
    condition = obj["when"]
    if (not isinstance(condition, dict)
            or set(condition) != {"typevar", "in"}
            or not isinstance(obj["failure"], str)
            or not isinstance(condition["typevar"], str)
            or not isinstance(condition["in"], str)):
        raise ValueError(f"Invalid conditional failure: {obj!r}")
    return ConditionalFailureDecl(obj["failure"], condition["typevar"], condition["in"])


def load_core_catalog_json(path: Union[str, Path]) -> List[Any]:
    """
    Load catalog JSON and return a flat list of Ginger AST decl items
    (GuaranteeDecl, RegisterDecl, ImplDecl, SigDecl)
    """
    p = Path(path)
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Catalog JSON root must be an object")

    out: List[Any] = []

    for typ in data.get("types", []):
        if not isinstance(typ, dict) or not isinstance(typ.get("name"), str):
            raise ValueError(f"Invalid type declaration: {typ!r}")
        out.append(TypeDecl(typ["name"], catalog=p.name, special=typ.get("special")))

    # --- guarantees ---
    for g in data.get("guarantees", []):
        if not isinstance(g, dict):
            raise ValueError(f"Invalid guarantee: {g!r}")
        gname = g.get("name")
        if not isinstance(gname, str):
            raise ValueError(f"Guarantee.name must be str: {g!r}")

        methods: List[FuncSig] = []
        for m in g.get("methods", []):
            if not isinstance(m, dict):
                raise ValueError(f"Invalid guarantee method: {m!r}")
            mname = m.get("name")
            if not isinstance(mname, str):
                raise ValueError(f"FuncSig.name must be str: {m!r}")

            params = [_param(x) for x in m.get("params", [])]
            ret = _type_ref(m.get("ret"))
            methods.append(FuncSig(name=mname, params=params, ret=ret))

        parent = g.get("extends")
        if parent is not None and not isinstance(parent, str):
            raise ValueError(f"Guarantee.extends must be str: {g!r}")
        out.append(GuaranteeDecl(name=gname, methods=methods, extends=parent))

    for group in data.get("typegroups", []):
        if (not isinstance(group, dict) or not isinstance(group.get("name"), str)
                or not isinstance(group.get("members"), list)):
            raise ValueError(f"Invalid typegroup: {group!r}")
        out.append(TypeGroupDecl(group["name"], [_type_ref(t) for t in group["members"]]))

    # --- TypeGroup registrations (legacy JSON field name: guarantee) ---
    for registration in data.get("registers", []):
        if not isinstance(registration, dict):
            raise ValueError(f"Invalid register: {registration!r}")
        typ = _type_ref(registration.get("type", registration.get("typ")))
        guarantee = registration.get("guarantee")
        if not isinstance(guarantee, str):
            raise ValueError(f"Register.guarantee must be str: {registration!r}")
        out.append(RegisterDecl(typ=typ, guarantee=guarantee))

    # --- impls ---
    for imp in data.get("impls", []):
        if not isinstance(imp, dict):
            raise ValueError(f"Invalid impl: {imp!r}")
        typ = _type_ref(imp.get("type", imp.get("typ")))
        guarantee = imp.get("guarantee")
        if not isinstance(guarantee, str):
            raise ValueError(f"Impl.guarantee must be str: {imp!r}")

        methods: List[ImplMethod] = []
        for m in imp.get("methods", []):
            if not isinstance(m, dict):
                raise ValueError(f"Invalid impl method: {m!r}")
            mname = m.get("name")
            builtin = m.get("builtin")
            if not isinstance(mname, str) or not isinstance(builtin, str):
                raise ValueError(f"ImplMethod fields invalid: {m!r}")
            methods.append(ImplMethod(name=mname, builtin=builtin))

        out.append(ImplDecl(typ=typ, guarantee=guarantee, methods=methods))

    # --- sigs ---
    for s in data.get("sigs", []):
        if not isinstance(s, dict):
            raise ValueError(f"Invalid sig: {s!r}")
        if "attrs" in s:
            raise ValueError("Catalog sig field 'attrs' has been removed")
        sname = s.get("name")
        if not isinstance(sname, str):
            raise ValueError(f"Sig.name must be str: {s!r}")

        type_params = s.get("type_params", [])
        if not isinstance(type_params, list) or not all(isinstance(p, str) and p.isidentifier() for p in type_params):
            raise ValueError(f"Sig '{sname}' type_params must be an array of identifiers")
        params = [_type_ref(x) for x in s.get("params", [])]
        ret = _type_ref(s.get("ret"))
        requires = [_require(x) for x in s.get("requires", [])]
        failure_entries = s.get("failures", [])
        if not isinstance(failure_entries, list):
            raise ValueError(f"Sig '{sname}' failures must be an array")
        failures = [_failure(entry) for entry in failure_entries]
        builtin = s.get("builtin")
        if builtin is not None and not isinstance(builtin, str):
            raise ValueError(
                f"Sig '{sname}' is missing 'builtin': "
                "use null to indicate 'intentionally nobuiltin'"
            )

        out.append(
            SigDecl(
                name=sname,
                type_params=tuple(type_params),
                params=params,
                ret=ret,
                requires=requires,
                failures=failures,
                builtin=builtin,
            )
        )

    return out
