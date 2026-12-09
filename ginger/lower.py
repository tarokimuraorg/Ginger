from dataclasses import replace
from typing import List

from .ast import (
    ResolveExpr, HandlerReturnStmt,
    Program, TopLevel,
    ExprStmt, ResolveStmt, ResolveHandler, VarDecl, AssignStmt,
    FuncDecl, BlockStmt, ReturnStmt,
    Expr, BinaryExpr, UnaryMinusExpr, CallExpr, PosArg,
)

# op -> callee
OP_TO_CALEE = {
    "+": "add",
    "-": "sub",
    "*": "mul",
    "/": "div",
}

def lower_program(prog: Program) -> Program:
    new_items: List[TopLevel] = []
    for it in prog.items:
        new_items.append(lower_toplevel(it))
    return Program(items=new_items, source_text=prog.source_text)

def lower_toplevel(it: TopLevel) -> TopLevel:
    
    # statements at top level
    if isinstance(it, ExprStmt):
        return ExprStmt(expr=lower_expr(it.expr))
    if isinstance(it, ResolveStmt):
        return ResolveStmt(
            target=it.target,
            source_pos=it.source_pos,
            declarations=[lower_toplevel(decl) for decl in it.declarations],
            handlers=[ResolveHandler(failure_name=h.failure_name, body=lower_block(h.body))
                      for h in it.handlers],
        )
    if isinstance(it, VarDecl):
        return replace(it, expr=lower_expr(it.expr))
    if isinstance(it, AssignStmt):
        return replace(it, expr=lower_expr(it.expr))
    
    # func bodies
    if isinstance(it, FuncDecl):
        return FuncDecl(
            name=it.name,
            params=it.params,
            body=lower_block(it.body),
        )
    
    # catalog-ish nodes: leave as-is (GuaranteeDecl, SigDecl, ImplDecl, etc.)
    return it

def lower_block(b: BlockStmt) -> BlockStmt:
    
    out = []
    
    for st in b.stmts:
    
        if isinstance(st, (ReturnStmt, HandlerReturnStmt)):
            out.append(replace(st, expr=lower_expr(st.expr)))
        elif isinstance(st, ResolveStmt):
            out.append(lower_toplevel(st))
        elif isinstance(st, ExprStmt):
            out.append(ExprStmt(expr=lower_expr(st.expr)))
        elif isinstance(st, VarDecl):
            out.append(replace(st, expr=lower_expr(st.expr)))
        elif isinstance(st, AssignStmt):
            out.append(replace(st, expr=lower_expr(st.expr)))
        else:
            out.append(st)
    
    return BlockStmt(stmts=out)

def lower_expr(e: Expr) -> Expr:
    if isinstance(e, ResolveExpr):
        return replace(e, expr=lower_expr(e.expr),
                       handlers=[ResolveHandler(h.failure_name, lower_block(h.body))
                                 for h in e.handlers])
    if isinstance(e, UnaryMinusExpr):
        return CallExpr(
            callee="neg",
            args=[PosArg(lower_expr(e.operand))],
            arg_style="pos",
            from_operator=True,
            source_pos=e.source_pos,
        )
    
    if isinstance(e, BinaryExpr):
        
        # 再帰的に左右もlower
        left = lower_expr(e.left)
        right = lower_expr(e.right)

        if e.op not in OP_TO_CALEE:
            raise SyntaxError(f"unknown binary operator '{e.op}'")
        
        callee = OP_TO_CALEE[e.op]

        return CallExpr(
            callee=callee,
            args=[PosArg(left), PosArg(right)],
            arg_style="pos",
            from_operator=True,
            source_pos=e.source_pos,
        )
    
    # CallExpr の引数も再帰的に lower（ネストした演算を潰す）
    if isinstance(e, CallExpr):

        new_args = []

        for a in e.args:
            # PosArg / NamedArg どちらも中身は expr
            new_args.append(replace(a, expr=lower_expr(a.expr)))
        
        return replace(e, args=new_args)
    
    # IdentExpr / IntLit / Int64Lit / FloatLit はそのまま
    return e
