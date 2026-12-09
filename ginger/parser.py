from dataclasses import replace
from typing import List, Optional, Tuple
from .numeric import INT_MIN, INT_MAX, INT64_MIN, INT64_MAX
from .errors import TypecheckError
from .tokenizer import Token, tokenize
from .ast import (
    ResolveExpr, HandlerReturnStmt,
    Program, TopLevel,
    TypeRef, Param, FuncSig,
    FailureSetDecl, FailureSetRef, GuaranteeDecl, TypeDecl, TypeGroupDecl, RegisterDecl,
    ImplDecl, ImplMethod,
    RequireClause, RequireIn, RequireGuarantees,
    ConditionalFailureDecl, SigDecl, SigRefDecl, SigTypeDecl, FuncDecl, VarDecl,AssignStmt,BinaryExpr, UnaryMinusExpr,
    BlockStmt, ReturnStmt, Stmt,
    Expr, CallExpr, IdentExpr, IntLit, Int64Lit, FloatLit, StringLit,
    Arg, PosArg, NamedArg,
    ExprStmt, ResolveStmt, ResolveHandler,
)

# 演算子の優先順位
_PRECEDENCE = {
    "+": 10,
    "-": 10,
    "*": 20,
    "/": 20,
}

_STRING_PREVIEW_LENGTH = 80
_STRING_REPR_LENGTH = 160


def _format_token_for_error(token: Token) -> str:
    if token.kind == "STRING":
        preview = token.text[:_STRING_PREVIEW_LENGTH]
        suffix = "..." if len(token.text) > len(preview) else ""
        text = repr(preview + suffix)
        while len(text) > _STRING_REPR_LENGTH:
            preview = preview[:-1]
            text = repr(preview + "...")
    else:
        text = f"'{token.text}'"
    return f"{token.kind}({text}) at {token.pos}"


class Parser:

    def __init__(self, toks: List[Token]):
        self.toks = toks
        self.i = 0

    def skip_newlines(self) -> None:
        while self.match("NEWLINE"):
            self.i += 1

    def cur(self) -> Token:
        return self.toks[self.i]

    def match(self, kind: str, text: Optional[str] = None) -> bool:

        t = self.toks[self.i]
        if t.kind != kind:
            return False
        if text is not None and t.text != text:
            return False
        return True

    def eat(self, kind: str, text: Optional[str] = None) -> Token:

        self.reject_removed_syntax()
        t = self.cur()
        if not self.match(kind, text):
            exp = f"{kind}('{text}')" if text else kind
            raise SyntaxError(f"Expected {exp} but got {_format_token_for_error(t)}")
        self.i += 1
        return t

    def reject_removed_syntax(self) -> None:
        if self.match("KW", "try") or self.match("KW", "catch"):
            raise SyntaxError("try/catch has been removed; use resolve <binding>")
    
    # ---- program ----

    def parse_program(self) -> Program:

        items: List[TopLevel] = []
        while True:
            # 空行はここで全部捨てる(toplevelに入る前)
            while self.match("NEWLINE"):
                self.i += 1

            if self.match("EOF"):
                break

            declaration = self.parse_toplevel()
            if isinstance(declaration, list):
                items.extend(declaration)
            else:
                items.append(declaration)

        return Program(items)

    def parse_toplevel(self) -> TopLevel | List[RegisterDecl]:

        self.reject_removed_syntax()
        
        if self.match("KW", "failureset"):
            return self.parse_failureset()

        # --- catalog/decl ---
        if self.match("KW", "guarantee"):
            return self.parse_guarantee()
        if self.match("KW", "type"):
            self.eat("KW", "type")
            name = self.eat("IDENT").text
            params = self.parse_type_params()
            if not (self.match("NEWLINE") or self.match("EOF")):
                raise SyntaxError("unexpected token after type declaration")
            return TypeDecl(name, type_params=params)
        if self.match("KW", "typegroup"):
            return self.parse_typegroup()
        if self.match("KW", "register"):
            return self.parse_register()
        if self.match("KW", "impl"):
            return self.parse_impl()
        if self.match("KW", "func"):
            return self.parse_func()
        if self.match("KW", "sig"):
            return self.parse_sig()
        if self.match("IDENT", "sigtype") and self.toks[self.i + 1].kind == "IDENT":
            return self.parse_sig(named_contract=True)
        
        # --- let/var (toplevel statement) ---
        if self.match("KW", "let"):
            return self.parse_let_var_decl(mutable=False)
        if self.match("KW", "var"):
            return self.parse_let_var_decl(mutable=True)

        if self.match("KW", "resolve"):
            return self.parse_resolve()
        
        # --- AssignStmt ---
        if (self.match("IDENT") and self.toks[self.i + 1].kind == "SYM" and self.toks[self.i + 1].text == "="):
            return self.parse_assign_stmt()
        
        # --- ExprStmt ---
        if (self.match("SYM", "-") or self.match("SYM", "(")
                or (self.match("IDENT") and self.toks[self.i + 1].kind == "SYM"
                    and self.toks[self.i + 1].text in ("(", "<"))):
            expr = self.parse_expr()
            return ExprStmt(expr=expr)
        
        t = self.cur()
        raise SyntaxError(f"Unexpected toplevel token {_format_token_for_error(t)}")
    

    # ---- shared ----
    def parse_dotted_name(self) -> str:
        # IDENT ('.' IDENT)*
        name = self.eat("IDENT").text
        while self.match("SYM", "."):
            self.eat("SYM", ".")
            name += "." + self.eat("IDENT").text
        return name
    
    def parse_type_params(self):
        params = []
        if self.match("SYM", "<"):
            self.eat("SYM", "<")
            params.append(self.eat("IDENT").text)
            while self.match("SYM", ","):
                self.eat("SYM", ",")
                params.append(self.eat("IDENT").text)
            self.eat("SYM", ">")
        return tuple(params)

    def parse_type(self) -> TypeRef:
        name = self.eat("IDENT").text
        if name == "Thunk":
            if not self.match("SYM", "<"):
                raise SyntaxError("Thunk requires a named sigtype argument")
            self.eat("SYM", "<")
            contract = self.eat("IDENT").text
            arguments = self.parse_type_arguments()
            self.eat("SYM", ">")
            if self.match("SYM", "<"):
                raise SyntaxError("legacy Thunk failure postfix is not supported")
            return TypeRef(name, sigtype_name=contract, sigtype_args=arguments)
        args = self.parse_type_arguments()
        # Postfix failure contracts are no longer part of source type syntax.
        # '<...>' is parsed as type arguments; failure contracts use sig bodies.
        return TypeRef(name, args)

    def parse_type_arguments(self):
        args = []
        if self.match("SYM", "<"):
            self.eat("SYM", "<")
            while True:
                args.append(self.parse_type())
                if self.match("SYM", ","):
                    self.eat("SYM", ",")
                    continue
                break
            self.eat("SYM", ">")

        return tuple(args)

    def parse_failure_reference(self) -> str | FailureSetRef:
        name = self.eat("IDENT").text
        if self.match("SYM", "<"):
            raise SyntaxError("failure names cannot have type arguments or failure contracts; use Name(T)")
        if not self.match("SYM", "("):
            return name
        self.eat("SYM", "(")
        argument = self.parse_type()
        self.eat("SYM", ")")
        return FailureSetRef(name, argument)

    def parse_params(self) -> List[Param]:

        params: List[Param] = []
        if self.match("SYM", ")"):
            return params
        while True:
            pname = self.eat("IDENT").text
            self.eat("SYM", ":")
            ptype = self.parse_type()
            params.append(Param(pname, ptype))
            if self.match("SYM", ","):
                self.eat("SYM", ",")
                continue
            break
        return params
    
    def parse_sig_param_types(self) -> List[TypeRef]:
        
        tys: List[TypeRef] = []

        if self.match("SYM", ")"):
            return tys
        
        while True:

            tys.append(self.parse_type())   # IDENT -> TypeRef

            if self.match("SYM", ","):
                self.eat("SYM", ",")
                continue

            break

        return tys

    def parse_failureset(self) -> FailureSetDecl:
        self.eat("KW", "failureset")
        name = self.eat("IDENT").text
        type_param = None
        if self.match("SYM", "("):
            self.eat("SYM", "(")
            type_param = self.eat("IDENT").text
            self.eat("SYM", ")")
        self.eat("SYM", "{")
        members = []
        self.skip_newlines()
        while not self.match("SYM", "}"):
            member = self.parse_failure_reference()
            if self.match("KW", "when"):
                self.eat("KW", "when")
                if isinstance(member, FailureSetRef):
                    raise SyntaxError("conditions apply only to individual failures")
                variable = self.eat("IDENT").text
                self.eat("KW", "in")
                member = ConditionalFailureDecl(member, variable, self.eat("IDENT").text)
            members.append(member)
            self.skip_newlines()
            if not self.match("SYM", ","):
                break
            self.eat("SYM", ",")
            self.skip_newlines()
        self.eat("SYM", "}")
        return FailureSetDecl(name=name, members=members, type_param=type_param)

    # ---- guarantee ----

    def parse_guarantee(self) -> GuaranteeDecl:

        self.eat("KW", "guarantee")
        name = self.eat("IDENT").text
        parent = None
        if self.match("KW", "extends"):
            self.eat("KW", "extends")
            parent = self.eat("IDENT").text
        self.eat("SYM", "{")
        methods: List[FuncSig] = []

        while True:
            self.skip_newlines()
            if self.match("SYM", "}"):
                break
            methods.append(self.parse_method_sig())

        self.eat("SYM", "}")
        return GuaranteeDecl(name=name, methods=methods, extends=parent)

    def parse_method_sig(self) -> FuncSig:
        # add(self: Self, other: Self) -> Self
        fname = self.eat("IDENT").text
        self.eat("SYM", "(")
        params = self.parse_params()
        self.eat("SYM", ")")
        self.eat("SYM", "->")
        ret = self.parse_type()
        return FuncSig(name=fname, params=params, ret=ret)

    # ---- typegroup ----

    def parse_typegroup(self) -> TypeGroupDecl:
        self.eat("KW", "typegroup")
        name = self.eat("IDENT").text
        self.eat("SYM", "{")
        self.skip_newlines()
        members: List[TypeRef] = []
        while not self.match("SYM", "}"):
            members.append(self.parse_type())
            self.skip_newlines()
            if not self.match("SYM", ","):
                break
            self.eat("SYM", ",")
            self.skip_newlines()
        self.eat("SYM", "}")
        return TypeGroupDecl(name=name, members=members)

    # ---- register ----

    def parse_register(self) -> List[RegisterDecl]:
        # Expand source blocks into the same individual declarations as catalogs.
        self.eat("KW", "register")
        gname = self.eat("IDENT").text
        self.eat("SYM", "{")
        self.skip_newlines()
        if self.match("SYM", "}"):
            raise SyntaxError("register block must contain at least one concrete type")
        declarations = []
        while True:
            declarations.append(RegisterDecl(typ=self.parse_type(), guarantee=gname))
            self.skip_newlines()
            if not self.match("SYM", ","):
                break
            self.eat("SYM", ",")
            self.skip_newlines()
            if self.match("SYM", "}"):
                break
        self.eat("SYM", "}")
        return declarations

    def reject_source_builtin(self) -> None:
        raise SyntaxError("builtin is internal to the Ginger implementation; "
                          "Ginger source cannot declare builtin bindings")

    # ---- impl ----

    def parse_impl(self) -> ImplDecl:
        self.reject_source_builtin()
        # Retained for internal AST fixtures; source impl currently only maps builtins.
        # impl Int guarantees Addable { add = builtin core.int.add }
        self.eat("KW", "impl")
        typ = self.parse_type()
        self.eat("KW", "guarantees")
        gname = self.eat("IDENT").text

        self.eat("SYM", "{")
        methods: List[ImplMethod] = []

        while True:
            self.skip_newlines()
            if self.match("SYM", "}"):
                break

            mname = self.eat("IDENT").text
            self.eat("SYM", "=")
            self.eat("KW", "builtin")
            bname = self.parse_dotted_name()
            methods.append(ImplMethod(name=mname, builtin=bname))

        self.eat("SYM", "}")
        return ImplDecl(typ=typ, guarantee=gname, methods=methods)
    

    # ---- sig ----

    def parse_sig(self, named_contract: bool = False) -> SigDecl | SigRefDecl | SigTypeDecl:

        if named_contract:
            self.eat("IDENT", "sigtype")
        else:
            self.eat("KW", "sig")
        name = self.eat("IDENT").text
        type_params = self.parse_type_params()
        if not named_contract and self.match("SYM", ":"):
            self.eat("SYM", ":")
            return SigRefDecl(name, self.eat("IDENT").text, type_params, self.parse_type_arguments())
        # Only sigtype can omit '()' to declare a zero-value-argument contract.
        params = []
        if not (named_contract and self.match("SYM", "->")):
            self.eat("SYM", "(")
            params = self.parse_sig_param_types()
            self.eat("SYM", ")")
        self.eat("SYM", "->")
        ret = self.parse_type()

        requires: List[RequireClause] = []
        failures: list[str | ConditionalFailureDecl | FailureSetRef] = []
        builtin: str | None = None

        self.eat("SYM", "{")

        while True:

            self.skip_newlines()

            if self.match("SYM", "}"):
                break

            if self.match("KW", "require"):
                requires.append(self.parse_require_clause())
                continue

            if self.match("KW", "failure"):

                self.eat("KW", "failure")
                self.eat("SYM", "{")
                self.skip_newlines()
                if self.match("SYM", "}"):
                    raise SyntaxError("failure block must contain at least one element")
                while True:
                    clause = self.parse_failure_reference()
                    f = clause.name if isinstance(clause, FailureSetRef) else clause
                    if self.match("KW", "when"):
                        self.eat("KW", "when")
                        if isinstance(clause, FailureSetRef):
                            raise SyntaxError("conditions apply only to individual failures")
                        if f == "Never":
                            raise SyntaxError("Never cannot have a failure condition")
                        type_var = self.eat("IDENT").text
                        if self.match("KW", "guarantees"):
                            raise SyntaxError("use 'when T in Group' for failure conditions")
                        self.eat("KW", "in")
                        group = self.eat("IDENT").text
                        clause = ConditionalFailureDecl(f, type_var, group)
                    if clause in failures:
                        raise SyntaxError(f"duplicate failure '{f}'")
                    if failures and (f == "Never" or "Never" in failures):
                        raise SyntaxError("cannot combine 'Never' with other failures")
                    if (isinstance(clause, ConditionalFailureDecl) and f in failures
                            or isinstance(clause, str) and any(
                                isinstance(previous, ConditionalFailureDecl)
                                and previous.failure_name == f for previous in failures)):
                        raise SyntaxError(f"redundant conditional failure '{f}'")
                    # Preserve Never until symbols_builder normalizes source/catalog alike.
                    failures.append(clause)
                    self.skip_newlines()
                    if not self.match("SYM", ","):
                        break
                    self.eat("SYM", ",")
                    self.skip_newlines()
                    if self.match("SYM", "}"):
                        if f == "Never":
                            raise SyntaxError("Never cannot have a trailing comma")
                        break
                self.eat("SYM", "}")
                continue

            if self.match("KW", "builtin") and not named_contract:
                self.reject_source_builtin()

                self.eat("KW", "builtin")

                if builtin is not None:
                    raise SyntaxError("duplicate builtin")
                
                builtin = self.parse_dotted_name()
                continue

            t = self.cur()
            raise SyntaxError(f"Unexpected token in sig body {_format_token_for_error(t)}")

        self.eat("SYM", "}")

        if named_contract:
            return SigTypeDecl(name, params, ret, requires, failures, type_params)
        return SigDecl(
            name=name,
            params=params,
            ret=ret,
            requires=requires,
            failures=failures,
            builtin=builtin,
            type_params=type_params,
        )

    # ---- func ----

    def parse_func(self) -> FuncDecl:
        # func add(a: Int, b: Int) { return a + b }
        self.eat("KW", "func")
        name = self.eat("IDENT").text
        self.eat("SYM", "(")
        params = self.parse_params()
        self.eat("SYM", ")")
        self.skip_newlines()
        body = self.parse_block()

        return FuncDecl(
            name=name, 
            params=params,
            body=body, 
            )

    def parse_require_clause(self) -> RequireClause:
        self.eat("KW", "require")
        tvar = self.eat("IDENT").text

        if self.match("KW", "in"):
            self.eat("KW", "in")
            group = self.eat("IDENT").text
            return RequireIn(type_var=tvar, group_name=group)

        if self.match("KW", "guarantees"):
            self.eat("KW", "guarantees")
            gname = self.eat("IDENT").text
            return RequireGuarantees(type_var=tvar, guarantee_name=gname)

        t = self.cur()
        raise SyntaxError(
            f"Expected 'in' or 'guarantees' after require, got {_format_token_for_error(t)}"
        )

    # ---- let/var decl ----
    def parse_let_var_decl(self, mutable: bool) -> VarDecl:

        start = self.cur().pos
        if mutable:
            self.eat("KW", "var")
        else:
            self.eat("KW", "let")

        name = self.eat("IDENT").text
        self.eat("SYM", ":")
        typ = self.parse_type()
        self.eat("SYM", "=")
        expr = self.parse_expr()

        return VarDecl(mutable=mutable, typ=typ, name=name, expr=expr, source_pos=start)

    def parse_assign_stmt(self) -> AssignStmt:
        start = self.cur().pos
        name = self.eat("IDENT").text
        self.eat("SYM", "=")
        expr = self.parse_expr()
        return AssignStmt(name=name, expr=expr, source_pos=start)

    def parse_resolve(self) -> ResolveStmt:
        start = self.eat("KW", "resolve").pos
        target = self.eat("IDENT").text
        self.skip_newlines()
        self.eat("SYM", "{")
        self.skip_newlines()
        declarations = []
        while self.match("KW", "let") or self.match("KW", "var"):
            declarations.append(self.parse_let_var_decl(mutable=self.match("KW", "var")))
            self.skip_newlines()
        return ResolveStmt(target, self.parse_resolve_handlers(False), declarations, source_pos=start)

    def parse_resolve_handlers(self, expression: bool):
        handlers: List[ResolveHandler] = []
        self.skip_newlines()
        while not self.match("SYM", "}"):
            failure_name = self.eat("IDENT").text
            self.skip_newlines()
            body = self.parse_block(allow_return=expression, handler_return=expression)
            handlers.append(ResolveHandler(failure_name=failure_name, body=body))
            self.skip_newlines()
        self.eat("SYM", "}")
        return handlers
    
    def parse_block(self, *, allow_return: bool = True, handler_return: bool = False) -> BlockStmt:

        self.eat("SYM", "{")
        stmts: List[Stmt] = []

        while True:

            self.skip_newlines()

            if self.match("SYM", "}"):
                break

            if self.match("KW", "resolve"):
                stmts.append(self.parse_resolve())
                continue

            # return <expr>
            if self.match("KW", "return"):
                if not allow_return:
                    raise SyntaxError("return is not allowed in resolve handler")
                start = self.eat("KW", "return").pos
                expr = self.parse_expr()
                stmts.append(HandlerReturnStmt(expr, source_pos=start)
                             if handler_return else ReturnStmt(expr, source_pos=start))
                self.skip_newlines()
                continue

            if self.match("KW", "let") or self.match("KW", "var"):
                stmts.append(self.parse_let_var_decl(mutable=self.match("KW", "var")))
                continue

            if (self.match("IDENT") and self.toks[self.i + 1].kind == "SYM"
                    and self.toks[self.i + 1].text == "="):
                stmts.append(self.parse_assign_stmt())
                continue

            # Remaining block statements are expressions.
            expr = self.parse_expr()
            stmts.append(ExprStmt(expr=expr))
            self.skip_newlines()

        self.eat("SYM", "}")

        return BlockStmt(stmts=stmts)
    

    # ---- expressions ----

    def _is_op(self) -> bool:
        return self.match("SYM") and self.cur().text in _PRECEDENCE

    def parse_expr(self) -> Expr:
        return self.parse_infix(min_prec=0)

    def parse_paren_expr(self) -> Expr:
        self.eat("SYM", "(")
        expr = self.parse_expr()
        self.eat("SYM", ")")
        return expr

    def parse_infix(self, min_prec: int) -> Expr:
        left = self.parse_operand()
        while self._is_op():
            op = self.cur().text
            op_pos = self.cur().pos
            prec = _PRECEDENCE[op]
            if prec < min_prec:
                break
            self.eat("SYM", op)
            # Every infix RHS shares this source boundary rule. Grouping
            # and call arguments start fresh expressions inside parse_operand.
            if self.match("SYM", "-"):
                raise SyntaxError(
                    f"bare unary '-' after binary operator is forbidden; "
                    f"use (-expr) at {self.cur().pos}"
                )
            right = self.parse_infix(min_prec=prec + 1)
            left = BinaryExpr(op=op, left=left, right=right, source_pos=op_pos)
        return left

    def parse_operand(self) -> Expr:

        self.reject_removed_syntax()
        
        if self.match("KW", "resolve"):
            start = self.eat("KW", "resolve").pos
            expr = self.parse_expr()
            self.skip_newlines()
            self.eat("SYM", "{")
            return ResolveExpr(expr, self.parse_resolve_handlers(True), source_pos=start)

        # Prefix minus binds to one operand, tighter than every infix operator.
        # Check tokens before grouping erases the explicit expression boundary.
        if self.match("SYM", "-"):
            start = self.eat("SYM", "-").pos
            if self.match("SYM", "-"):
                raise SyntaxError(
                    f"repeated bare unary '-' is forbidden; use -(-expr) at {self.cur().pos}"
                )
            return UnaryMinusExpr(self.parse_operand(), source_pos=start)

        if self.match("SYM", "("):
            return self.parse_paren_expr()

        if self.match("IDENT"):
            token = self.eat("IDENT")
            ident = token.text
            type_args = self.parse_type_arguments() if self.match("SYM", "<") else None
            if type_args is not None or self.match("SYM", "("):
                self.eat("SYM", "(")
                args, style = self.parse_args()
                self.eat("SYM", ")")
                return CallExpr(callee=ident, args=args, arg_style=style,
                                type_args=type_args, source_pos=token.pos)
            return IdentExpr(ident, source_pos=token.pos)

        if self.match("INT") or self.match("INT64"):
            token = self.eat(self.cur().kind)
            if token.kind == "INT64":
                digits, typ, low, high = token.text[:-3], "Int64", INT64_MIN, INT64_MAX
            else:
                digits, typ, low, high = token.text, "Int", INT_MIN, INT_MAX
            # Canonical unsigned decimal spellings can be compared before int().
            limit = str(high)
            if (len(digits), digits) > (len(limit), limit):
                spelling = digits if len(digits) <= len(limit) + 1 else digits[:len(limit)] + "..."
                raise TypecheckError(f"{typ} literal out of range: {spelling} (expected {low}..{high})")
            value = int(digits)
            return Int64Lit(value) if token.kind == "INT64" else IntLit(value)
        if self.match("STRING"):
            return StringLit(self.eat("STRING").text)
        if self.match("FLOAT"):
            text = self.eat("FLOAT").text
            return FloatLit(float(text), source_text=text)

        t = self.cur()
        raise SyntaxError(f"Unexpected token {_format_token_for_error(t)} in expression")


    def parse_args(self) -> Tuple[List[Arg], str]:
        # empty ok
        if self.match("SYM", ")"):
            return [], "pos"

        args: List[Arg] = []
        style: Optional[str] = None  # "pos" | "named"

        while True:
            # named iff IDENT ':' at arg start
            if (
                self.match("IDENT")
                and self.toks[self.i + 1].kind == "SYM"
                and self.toks[self.i + 1].text == ":"
            ):
                if style is None:
                    style = "named"
                elif style != "named":
                    raise SyntaxError("Cannot mix positional and named arguments")

                name = self.eat("IDENT").text
                self.eat("SYM", ":")
                expr = self.parse_expr()
                args.append(NamedArg(name=name, expr=expr))
            else:
                if style is None:
                    style = "pos"
                elif style != "pos":
                    raise SyntaxError("Cannot mix positional and named arguments")

                expr = self.parse_expr()
                args.append(PosArg(expr=expr))

            if self.match("SYM", ","):
                self.eat("SYM", ",")
                continue
            break

        return args, style or "pos"
    

def parse(src: str) -> Program:
    return replace(Parser(tokenize(src)).parse_program(), source_text=src)
