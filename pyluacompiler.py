"""
pyluacompiler.py - Transpiles PyLua AST to Python Source Code (.py)
Usage: python pyluacompiler.py <script.lua> [output.py]
"""
import sys
# PREVENT pycache GENERATION
sys.dont_write_bytecode = True
import ast
import os
import shutil
try:
    from pylua import (
        Lexer, Parser,
        NullLiteral, BoolLiteral, IntLiteral, FloatLiteral,
        StringLiteral, MultilineStringLiteral, Identifier,
        UnaryOp, BinaryOp, ComparisonOp, LogicalAnd, LogicalOr,
        NotIn, IsNot, TernaryExpr, MemberAccess, IndexAccess,
        SliceAccess, FunctionCall, LambdaExpr, ListLiteral,
        DictLiteral, TupleLiteral, ListComprehension, DictComprehension,
        SuperExpr, Assignment, CompoundAssignment, ExprStatement,
        IfStatement, WhileStatement, ForCollectionStatement,
        ForNumericStatement, BreakStatement, ContinueStatement,
        ReturnStatement, FunctionDef, ClassDef, SwitchStatement,
        CaseValueList, CaseRange, TryStatement, RaiseStatement,
        ImportStatement, FromImportStatement,
        # Phase 4 new AST nodes
        WithStatement, YieldStatement, YieldFromStatement,
        AssertStatement, PassStatement, AwaitExpr,
    )
except ImportError:
    print("Error: Could not import pylua. Ensure pylua.py is in the same directory or PYTHONPATH.")
    sys.exit(1)

# ==================== SCOPE ANALYSIS ====================
class ModuleGlobalCollector:
    def __init__(self):
        self.globals = set()

    def collect(self, stmts):
        for stmt in stmts:
            self._visit(stmt)
        return self.globals

    def _visit(self, node):
        if node is None:
            return
        if isinstance(node, (FunctionDef, ClassDef)):
            if isinstance(node, ClassDef):
                self.globals.add(node.name)
            return
        if isinstance(node, Assignment):
            for t in node.targets:
                if isinstance(t, Identifier):
                    self.globals.add(t.name)
        elif isinstance(node, CompoundAssignment):
            if isinstance(node.target, Identifier):
                self.globals.add(node.target.name)
        elif isinstance(node, ForNumericStatement):
            self.globals.add(node.var_name)
        elif isinstance(node, ForCollectionStatement):
            for v in node.var_names:
                self.globals.add(v)
        elif isinstance(node, ImportStatement):
            if node.module_path.endswith(('.pylua', '.lua', '.txt')):
                base_name = os.path.basename(node.module_path)
                name = node.alias or os.path.splitext(base_name)[0]
            else:
                # [FIX 4] import a.b binds 'a' (root), not 'a.b'
                parts = node.module_path.split('.')
                if node.alias:
                    name = node.alias
                elif len(parts) > 1:
                    name = parts[0]
                else:
                    name = node.module_path
            self.globals.add(name)
        elif isinstance(node, FromImportStatement):
            for n, a in node.names:
                self.globals.add(a or n)
        if hasattr(node, '__dataclass_fields__'):
            for field_name in node.__dataclass_fields__:
                val = getattr(node, field_name)
                if isinstance(val, list):
                    for item in val:
                        if hasattr(item, '__dataclass_fields__'):
                            self._visit(item)
                elif hasattr(val, '__dataclass_fields__'):
                    self._visit(val)

# ==================== COMPILER ====================
class PyLuaToPythonCompiler:
    def __init__(self):
        self.module_globals = set()
        self.known_classes = set()
        self._scope_stack = []
        self._function_scopes = {}
        self._temp_counter = 0

    def _set_pos(self, py_node, pylua_node):
        if hasattr(pylua_node, 'line') and pylua_node.line:
            py_node.lineno = pylua_node.line
        if hasattr(pylua_node, 'col') and pylua_node.col:
            py_node.col_offset = pylua_node.col
        return py_node

    def _synthetic_pos(self, py_node, pylua_node):
        line = getattr(pylua_node, 'line', 1) or 1
        col = getattr(pylua_node, 'col', 0) or 0
        py_node.lineno = line
        py_node.col_offset = col
        return py_node

    def _clamp_locations(self, node, min_line=1, min_col=0):
        if not isinstance(node, ast.AST):
            return node
        if hasattr(node, 'lineno'):
            if node.lineno is None or node.lineno < min_line:
                node.lineno = min_line
            if hasattr(node, 'end_lineno'):
                if node.end_lineno is None or node.end_lineno < node.lineno:
                    node.end_lineno = node.lineno
        if hasattr(node, 'col_offset'):
            if node.col_offset is None or node.col_offset < 0:
                node.col_offset = 0
            if hasattr(node, 'end_col_offset'):
                if node.end_col_offset is None:
                    node.end_col_offset = node.col_offset
                if hasattr(node, 'end_lineno') and hasattr(node, 'lineno'):
                    if node.end_lineno == node.lineno and node.end_col_offset < node.col_offset:
                        node.end_col_offset = node.col_offset
        child_min_line = node.lineno if hasattr(node, 'lineno') else min_line
        child_min_col = node.col_offset if hasattr(node, 'col_offset') else min_col
        for child in ast.iter_child_nodes(node):
            self._clamp_locations(child, child_min_line, child_min_col)
        return node

    def _flatten(self, stmts):
        result = []
        for s in stmts:
            if s:
                res = self.visit(s)
                if isinstance(res, list):
                    result.extend(res)
                else:
                    result.append(res)
        return result

    def _body(self, stmts, node):
        body = self._flatten(stmts)
        if not body:
            body = [self._synthetic_pos(ast.Pass(), node)]
        return body

    def _next_temp(self):
        self._temp_counter += 1
        return f"__pylua_import_{self._temp_counter}__"

    def visit(self, node):
        if node is None:
            return None
        method = 'visit_' + node.__class__.__name__
        visitor = getattr(self, method, self.generic_visit)
        return visitor(node)

    def generic_visit(self, node):
        raise NotImplementedError(f"Compiler not implemented for {node.__class__.__name__}")

    def _collect_class_names(self, stmts):
        for stmt in stmts:
            if stmt is None:
                continue
            if isinstance(stmt, ClassDef):
                self.known_classes.add(stmt.name)
            if hasattr(stmt, '__dataclass_fields__'):
                for fname in stmt.__dataclass_fields__:
                    val = getattr(stmt, fname)
                    if isinstance(val, list):
                        self._collect_class_names(val)
                    elif isinstance(val, ClassDef):
                        self.known_classes.add(val.name)
            for attr in ('elseif_clauses', 'cases', 'catch_clauses'):
                v = getattr(stmt, attr, None)
                if isinstance(v, list):
                    for entry in v:
                        if isinstance(entry, tuple):
                            for item in entry:
                                if isinstance(item, list):
                                    self._collect_class_names(item)
                                elif isinstance(item, ClassDef):
                                    self.known_classes.add(item.name)

    def _collect_function_scopes(self, stmts):
        for stmt in stmts or []:
            self._visit_for_scopes(stmt)

    def _visit_for_scopes(self, node):
        if node is None:
            return
        if isinstance(node, FunctionDef):
            info = {'params': set(node.params), 'loop_vars': set(), 'assigned': set()}
            if node.star_param:
                info['params'].add(node.star_param)
            if node.double_star_param:
                info['params'].add(node.double_star_param)
            self._function_scopes[id(node)] = info
            self._collect_body_scopes(node.body, info)
            for s in node.body:
                self._visit_for_scopes(s)
            return
        if isinstance(node, ClassDef):
            for m in node.methods:
                self._visit_for_scopes(m)
            return
        for attr in ('then_body', 'else_body', 'try_body', 'finally_body', 'default_body', 'body'):
            v = getattr(node, attr, None)
            if isinstance(v, list):
                for s in v:
                    self._visit_for_scopes(s)
        for attr in ('elseif_clauses', 'catch_clauses'):
            v = getattr(node, attr, None)
            if isinstance(v, list):
                for entry in v:
                    if isinstance(entry, tuple) and len(entry) >= 2:
                        body = entry[-1]
                        if isinstance(body, list):
                            for s in body:
                                self._visit_for_scopes(s)
        v = getattr(node, 'cases', None)
        if isinstance(v, list):
            for _cv, body in v:
                if isinstance(body, list):
                    for s in body:
                        self._visit_for_scopes(s)

    def _collect_body_scopes(self, stmts, info):
        for stmt in stmts or []:
            if stmt is None:
                continue
            if isinstance(stmt, FunctionDef):
                continue
            if isinstance(stmt, Assignment):
                for t in stmt.targets:
                    if isinstance(t, Identifier):
                        info['assigned'].add(t.name)
            elif isinstance(stmt, CompoundAssignment):
                if isinstance(stmt.target, Identifier):
                    info['assigned'].add(stmt.target.name)
            elif isinstance(stmt, ForNumericStatement):
                info['loop_vars'].add(stmt.var_name)
            elif isinstance(stmt, ForCollectionStatement):
                for v in stmt.var_names:
                    info['loop_vars'].add(v)
            elif isinstance(stmt, WithStatement):
                # `with X as y` - y is a local binding in the with body
                if stmt.var_name:
                    info['assigned'].add(stmt.var_name)
            for attr in ('then_body', 'else_body', 'try_body', 'finally_body', 'default_body', 'body'):
                v = getattr(stmt, attr, None)
                if isinstance(v, list):
                    self._collect_body_scopes(v, info)
            for attr in ('elseif_clauses', 'catch_clauses'):
                v = getattr(stmt, attr, None)
                if isinstance(v, list):
                    for entry in v:
                        if isinstance(entry, tuple) and len(entry) >= 2:
                            body = entry[-1]
                            if isinstance(body, list):
                                self._collect_body_scopes(body, info)
            v = getattr(stmt, 'cases', None)
            if isinstance(v, list):
                for _cv, body in v:
                    if isinstance(body, list):
                        self._collect_body_scopes(body, info)

    def compile_module(self, pylua_statements):
        collector = ModuleGlobalCollector()
        self.module_globals = collector.collect(pylua_statements)
        self.known_classes = set()
        self._collect_class_names(pylua_statements)
        self._function_scopes = {}
        self._collect_function_scopes(pylua_statements)
        self._scope_stack = []
        body = self._flatten(pylua_statements)
        module = ast.Module(body=body, type_ignores=[])
        module = ast.fix_missing_locations(module)
        self._clamp_locations(module, 1, 0)
        return module

    def visit_NullLiteral(self, node):
        return self._set_pos(ast.Constant(value=None), node)

    def visit_BoolLiteral(self, node):
        return self._set_pos(ast.Constant(value=node.value), node)

    def visit_IntLiteral(self, node):
        return self._set_pos(ast.Constant(value=node.value), node)

    def visit_FloatLiteral(self, node):
        return self._set_pos(ast.Constant(value=node.value), node)

    def visit_StringLiteral(self, node):
        if len(node.parts) == 0:
            return self._set_pos(ast.Constant(value=''), node)
        if len(node.parts) == 1 and node.parts[0].type == 'literal':
            return self._set_pos(ast.Constant(value=node.parts[0].value), node)
        values = []
        for part in node.parts:
            if part.type == 'literal':
                values.append(ast.Constant(value=part.value))
            else:
                values.append(ast.FormattedValue(
                    value=ast.Call(func=ast.Name(id='_pylua_stringify', ctx=ast.Load()), args=[self.visit(part.value)], keywords=[]),
                    conversion=-1, format_spec=None))
        return self._set_pos(ast.JoinedStr(values=values), node)

    visit_MultilineStringLiteral = visit_StringLiteral

    def visit_Identifier(self, node):
        return self._set_pos(ast.Name(id=node.name, ctx=ast.Load()), node)

    def visit_UnaryOp(self, node):
        op_map = {'-': ast.USub(), 'not': ast.Not(), '+': ast.UAdd()}
        return self._set_pos(ast.UnaryOp(op=op_map.get(node.op, ast.UAdd()), operand=self.visit(node.operand)), node)

    def visit_BinaryOp(self, node):
        op_map = {
            '+': ast.Add(), '-': ast.Sub(), '*': ast.Mult(), '/': ast.Div(),
            '//': ast.FloorDiv(), '%': ast.Mod(), '**': ast.Pow(), '|': ast.BitOr(),
            '@': ast.MatMult(),
        }
        if node.op == 'in':
            return self._set_pos(ast.Call(
                func=ast.Name(id='_pylua_contains', ctx=ast.Load()),
                args=[self.visit(node.right), self.visit(node.left)],
                keywords=[]
            ), node)
        if node.op in ('/', '//', '%'):
            return self._set_pos(ast.Call(
                func=ast.Name(id='_pylua_div', ctx=ast.Load()),
                args=[
                    ast.Constant(value=node.op),
                    self.visit(node.left),
                    self.visit(node.right),
                ],
                keywords=[]
            ), node)
        return self._set_pos(ast.BinOp(left=self.visit(node.left), op=op_map.get(node.op, ast.Add()), right=self.visit(node.right)), node)

    def visit_ComparisonOp(self, node):
        if node.op == 'is':
            # Routed through _pylua_is so the generated source never writes
            # `1 is 1` (Python flags `is` with an int/str literal as a
            # SyntaxWarning). Identity semantics are preserved by the helper.
            return self._set_pos(ast.Call(
                func=ast.Name(id='_pylua_is', ctx=ast.Load()),
                args=[self.visit(node.left), self.visit(node.right)],
                keywords=[]
            ), node)
        op_map = {'==': ast.Eq(), '!=': ast.NotEq(), '<': ast.Lt(), '<=': ast.LtE(), '>': ast.Gt(), '>=': ast.GtE()}
        return self._set_pos(ast.Compare(left=self.visit(node.left), ops=[op_map.get(node.op, ast.Eq())], comparators=[self.visit(node.right)]), node)

    def visit_LogicalAnd(self, node):
        return self._set_pos(ast.BoolOp(op=ast.And(), values=[self.visit(node.left), self.visit(node.right)]), node)

    def visit_LogicalOr(self, node):
        return self._set_pos(ast.BoolOp(op=ast.Or(), values=[self.visit(node.left), self.visit(node.right)]), node)

    def _truthy(self, expr):
        return ast.Call(
            func=ast.Name(id='_pylua_truthy', ctx=ast.Load()),
            args=[expr],
            keywords=[]
        )

    def visit_NotIn(self, node):
        return self._set_pos(ast.UnaryOp(
            op=ast.Not(),
            operand=ast.Call(
                func=ast.Name(id='_pylua_contains', ctx=ast.Load()),
                args=[self.visit(node.right), self.visit(node.left)],
                keywords=[]
            )
        ), node)

    def visit_IsNot(self, node):
        return self._set_pos(ast.Call(
            func=ast.Name(id='_pylua_isnot', ctx=ast.Load()),
            args=[self.visit(node.left), self.visit(node.right)],
            keywords=[]
        ), node)

    def visit_TernaryExpr(self, node):
        return self._set_pos(ast.IfExp(
            test=self._truthy(self.visit(node.condition)),
            body=self.visit(node.true_expr),
            orelse=self.visit(node.false_expr)
        ), node)

    def visit_MemberAccess(self, node):
        return self._set_pos(ast.Attribute(value=self.visit(node.obj), attr=node.member, ctx=ast.Load()), node)

    def visit_IndexAccess(self, node):
        if isinstance(node.index, TupleLiteral):
            slice_expr = ast.Tuple(elts=[self.visit(e) for e in node.index.elements], ctx=ast.Load())
        else:
            slice_expr = self.visit(node.index)
        return self._set_pos(ast.Subscript(value=self.visit(node.obj), slice=slice_expr, ctx=ast.Load()), node)

    def visit_SliceAccess(self, node):
        start = self.visit(node.start) if node.start else None
        stop = self.visit(node.stop) if node.stop else None
        step = self.visit(node.step) if node.step else None
        return self._set_pos(ast.Subscript(value=self.visit(node.obj), slice=ast.Slice(lower=start, upper=stop, step=step), ctx=ast.Load()), node)

    def _is_super_call(self, node):
        """True if `node` is `super` or a `super(...)` call expression.

        The parser wraps a bare `super()` as FunctionCall(func=SuperExpr),
        so `super().new(...)` has MemberAccess.obj == FunctionCall(SuperExpr),
        not a raw SuperExpr. Both shapes must be recognized.
        """
        if isinstance(node, SuperExpr):
            return True
        return isinstance(node, FunctionCall) and isinstance(node.func, SuperExpr)

    def visit_FunctionCall(self, node):
        func = self.visit(node.func)
        # [FIX 3] If the callee is `type(x, bases, ns)` we must bypass the
        # header's type() shim (which only takes 1 argument) and call Python's
        # real type() directly. We emit a call to `_pylua_real_type`.
        if isinstance(node.func, Identifier) and node.func.name == 'type' and len(node.positional_args) == 3 and not node.star_args and not node.double_star_kwargs:
            return self._set_pos(ast.Call(
                func=ast.Name(id='_pylua_real_type', ctx=ast.Load()),
                args=[self.visit(a) for a in node.positional_args],
                keywords=[ast.keyword(arg=name, value=self.visit(expr)) for name, expr in node.keyword_args]
            ), node)
        # Phase 4: super() is parsed as FunctionCall(func=SuperExpr, ...).
        # Don't double-wrap; visit_SuperExpr already returns the super() call.
        if isinstance(node.func, SuperExpr):
            # super() with no args (the common case)
            if not node.positional_args and not node.keyword_args and not node.star_args and not node.double_star_kwargs:
                return self._set_pos(ast.Call(func=ast.Name(id='super', ctx=ast.Load()), args=[], keywords=[]), node)
            # super() with args — pass them through
            args = [self.visit(a) for a in node.positional_args]
            for sa in node.star_args:
                args.append(ast.Starred(value=self.visit(sa), ctx=ast.Load()))
            keywords = [ast.keyword(arg=name, value=self.visit(expr)) for name, expr in node.keyword_args]
            for dskw in node.double_star_kwargs:
                keywords.append(ast.keyword(arg=None, value=self.visit(dskw)))
            return self._set_pos(ast.Call(func=ast.Name(id='super', ctx=ast.Load()), args=args, keywords=keywords), node)
        if (isinstance(node.func, MemberAccess) and isinstance(node.func.obj, Identifier) and node.func.member == 'new' and node.func.obj.name in self.known_classes):
            func = self.visit(node.func.obj)
        elif (isinstance(node.func, MemberAccess) and node.func.member == 'new' and self._is_super_call(node.func.obj)):
            # super().new(args)  -->  super().__init__(args)
            # (PyLua constructors are named `new`; Python's are `__init__`.)
            func = ast.Attribute(value=self.visit(node.func.obj), attr='__init__', ctx=ast.Load())
        args = [self.visit(a) for a in node.positional_args]
        for sa in node.star_args:
            args.append(ast.Starred(value=self.visit(sa), ctx=ast.Load()))
        keywords = [ast.keyword(arg=name, value=self.visit(expr)) for name, expr in node.keyword_args]
        for dskw in node.double_star_kwargs:
            keywords.append(ast.keyword(arg=None, value=self.visit(dskw)))
        return self._set_pos(ast.Call(func=func, args=args, keywords=keywords), node)

    def visit_LambdaExpr(self, node):
        args = self._make_arguments(node.params, node.param_defaults, None, None)
        return self._set_pos(ast.Lambda(args=args, body=self.visit(node.body)), node)

    def visit_ListLiteral(self, node):
        return self._set_pos(ast.List(elts=[self.visit(e) for e in node.elements], ctx=ast.Load()), node)

    def visit_DictLiteral(self, node):
        keys = [self.visit(k) for k, v in node.entries]
        values = [self.visit(v) for k, v in node.entries]
        return self._set_pos(ast.Dict(keys=keys, values=values), node)

    def visit_TupleLiteral(self, node):
        # [FIX 2] ast.Tuple with 1 elt becomes "(x,)" in unparse — Python
        # handles the trailing comma itself. No special case needed.
        return self._set_pos(ast.Tuple(elts=[self.visit(e) for e in node.elements], ctx=ast.Load()), node)

    def visit_ListComprehension(self, node):
        generators = [self._make_comprehension(loop) for loop in node.loops]
        return self._set_pos(ast.ListComp(elt=self.visit(node.element_expr), generators=generators), node)

    def visit_DictComprehension(self, node):
        generators = [self._make_comprehension(loop) for loop in node.loops]
        return self._set_pos(ast.DictComp(key=self.visit(node.key_expr), value=self.visit(node.value_expr), generators=generators), node)

    def visit_SuperExpr(self, node):
        return self._set_pos(ast.Call(func=ast.Name(id='super', ctx=ast.Load()), args=[], keywords=[]), node)

    def _make_target(self, target_node):
        if isinstance(target_node, Identifier):
            return ast.Name(id=target_node.name, ctx=ast.Store())
        elif isinstance(target_node, MemberAccess):
            return ast.Attribute(value=self.visit(target_node.obj), attr=target_node.member, ctx=ast.Store())
        elif isinstance(target_node, IndexAccess):
            if isinstance(target_node.index, TupleLiteral):
                slice_expr = ast.Tuple(elts=[self.visit(e) for e in target_node.index.elements], ctx=ast.Load())
            else:
                slice_expr = self.visit(target_node.index)
            return ast.Subscript(value=self.visit(target_node.obj), slice=slice_expr, ctx=ast.Store())
        elif isinstance(target_node, SliceAccess):
            # Phase 4: slice assignment target: a[1:3] = [...]
            start = self.visit(target_node.start) if target_node.start else None
            stop = self.visit(target_node.stop) if target_node.stop else None
            step = self.visit(target_node.step) if target_node.step else None
            return ast.Subscript(value=self.visit(target_node.obj), slice=ast.Slice(lower=start, upper=stop, step=step), ctx=ast.Store())
        return ast.Name(id='unknown', ctx=ast.Store())

    def visit_Assignment(self, node):
        if len(node.targets) > 1:
            targets = [self._make_target(t) for t in node.targets]
            target_tuple = ast.Tuple(elts=targets, ctx=ast.Store())
            if len(node.values) == 1:
                value = self.visit(node.values[0])
            else:
                value = ast.Tuple(elts=[self.visit(v) for v in node.values], ctx=ast.Load())
            return self._set_pos(ast.Assign(targets=[target_tuple], value=value), node)
        target = self._make_target(node.targets[0])
        if len(node.values) == 1:
            value = self.visit(node.values[0])
            if isinstance(node.values[0], TupleLiteral):
                value = ast.List(elts=value.elts, ctx=ast.Load())
        else:
            value = ast.List(elts=[self.visit(v) for v in node.values], ctx=ast.Load())
        return self._set_pos(ast.Assign(targets=[target], value=value), node)

    def visit_CompoundAssignment(self, node):
        op_map = {'+': ast.Add(), '-': ast.Sub(), '*': ast.Mult(), '/': ast.Div(), '//': ast.FloorDiv(), '%': ast.Mod()}
        return self._set_pos(ast.AugAssign(target=self._make_target(node.target), op=op_map.get(node.op, ast.Add()), value=self.visit(node.value)), node)

    def visit_ExprStatement(self, node):
        return self._set_pos(ast.Expr(value=self.visit(node.expr)), node)

    def visit_IfStatement(self, node):
        test = self._truthy(self.visit(node.condition))
        body = self._body(node.then_body, node)
        current_orelse = self._body(node.else_body, node) if node.else_body else []
        for cond, body_stmts in reversed(node.elseif_clauses):
            current_orelse = [self._set_pos(ast.If(test=self._truthy(self.visit(cond)), body=self._body(body_stmts, node), orelse=current_orelse), node)]
        return self._set_pos(ast.If(test=test, body=body, orelse=current_orelse), node)

    def visit_WhileStatement(self, node):
        return self._set_pos(ast.While(test=self._truthy(self.visit(node.condition)), body=self._body(node.body, node), orelse=[]), node)

    def visit_ForCollectionStatement(self, node):
        target = (ast.Name(id=node.var_names[0], ctx=ast.Store()) if len(node.var_names) == 1 else ast.Tuple(elts=[ast.Name(id=v, ctx=ast.Store()) for v in node.var_names], ctx=ast.Store()))
        # Phase 1: wrap iterable in _pylua_iter() so classes with __iter__ that
        # return a list/tuple (PyLua-allowed) work correctly under Python.
        iter_call = ast.Call(func=ast.Name(id='_pylua_iter', ctx=ast.Load()), args=[self.visit(node.iterable)], keywords=[])
        return self._set_pos(ast.For(target=target, iter=iter_call, body=self._body(node.body, node), orelse=[]), node)

    def visit_ForNumericStatement(self, node):
        start = self.visit(node.start)
        end = self.visit(node.end)
        args = [start, end]
        if node.step:
            args.append(self.visit(node.step))
        iter_call = ast.Call(func=ast.Name(id='_pylua_numeric_range', ctx=ast.Load()), args=args, keywords=[])
        return self._set_pos(ast.For(target=ast.Name(id=node.var_name, ctx=ast.Store()), iter=iter_call, body=self._body(node.body, node), orelse=[]), node)

    def visit_BreakStatement(self, node):
        return self._set_pos(ast.Break(), node)

    def visit_ContinueStatement(self, node):
        return self._set_pos(ast.Continue(), node)

    def visit_ReturnStatement(self, node):
        if len(self._scope_stack) == 0:
            exit_args = [self.visit(node.value)] if node.value else []
            exit_call = ast.Call(
                func=ast.Attribute(value=ast.Name(id='sys', ctx=ast.Load()), attr='exit', ctx=ast.Load()),
                args=exit_args,
                keywords=[]
            )
            return self._set_pos(ast.Expr(value=exit_call), node)
        return self._set_pos(ast.Return(
            value=self.visit(node.value) if node.value else None), node)

    def _make_arguments(self, params, param_defaults, star_param, double_star_param, prepend_self=False):
        # Only prepend 'self' if the user didn't already declare it
        if prepend_self and (not params or params[0] != 'self'):
            all_params = ['self'] + list(params)
        else:
            all_params = list(params)
        args = [ast.arg(arg=p, annotation=None) for p in all_params]
        defaults = []
        for p in all_params:
            if p in param_defaults:
                defaults.append(self.visit(param_defaults[p]))
        return ast.arguments(posonlyargs=[], args=args, vararg=ast.arg(arg=star_param, annotation=None) if star_param else None, kwonlyargs=[], kw_defaults=[], kwarg=ast.arg(arg=double_star_param, annotation=None) if double_star_param else None, defaults=defaults)

    def visit_FunctionDef(self, node, prepend_self=False):
        info = self._function_scopes.get(id(node), {'params': set(), 'loop_vars': set(), 'assigned': set()})
        local_names = set(info['params']) | set(info['loop_vars'])
        decls = []
        for var in sorted(info['assigned'] - local_names):
            if var in self.module_globals:
                decls.append(self._synthetic_pos(ast.Global(names=[var]), node))
            else:
                for enclosing in reversed(self._scope_stack):
                    if (var in enclosing['params'] or var in enclosing['loop_vars'] or var in enclosing['assigned']):
                        decls.append(self._synthetic_pos(ast.Nonlocal(names=[var]), node))
                        break
        args = self._make_arguments(node.params, node.param_defaults, node.star_param, node.double_star_param, prepend_self=prepend_self)
        body = decls[:]
        if node.star_param:
            assign_stmt = self._synthetic_pos(ast.Assign(targets=[ast.Name(id=node.star_param, ctx=ast.Store())], value=ast.Call(func=ast.Name(id='list', ctx=ast.Load()), args=[ast.Name(id=node.star_param, ctx=ast.Load())], keywords=[])), node)
            body.append(assign_stmt)
        self._scope_stack.append(info)
        try:
            body.extend(self._flatten(node.body))
        finally:
            self._scope_stack.pop()
        if not body:
            body = [self._synthetic_pos(ast.Pass(), node)]
        # Phase 4: support async functions
        is_async = getattr(node, 'is_async', False)
        if is_async:
            func_def = ast.AsyncFunctionDef(name=node.name, args=args, body=body, decorator_list=[], returns=None)
        else:
            func_def = ast.FunctionDef(name=node.name, args=args, body=body, decorator_list=[], returns=None)
        result = self._set_pos(func_def, node)
        # Phase 4: support decorators
        decorators = getattr(node, 'decorators', []) or []
        if decorators:
            decorator_list = [self.visit(d) for d in decorators]
            result.decorator_list = decorator_list
        return result

    def visit_ClassDef(self, node):
        # Phase 4: support multiple parents (was: single parent)
        parents = getattr(node, 'parents', None)
        if parents is None:
            # Backward compat: fall back to single parent attribute
            single_parent = getattr(node, 'parent', None)
            parents = [single_parent] if single_parent else []
        bases = [self.visit(p) for p in parents]
        methods = []
        saved_stack = self._scope_stack
        self._scope_stack = []
        try:
            for method in node.methods:
                py_method = self.visit_FunctionDef(method, prepend_self=True)
                if py_method.name == 'new':
                    py_method.name = '__init__'
                methods.append(py_method)
        finally:
            self._scope_stack = saved_stack
        class_body = []
        for entry in getattr(node, 'class_assignments', []) or []:
            cname, cexpr = entry
            if cname == "__body__":
                # Arbitrary statement from the class body
                sub = self.visit(cexpr)
                if isinstance(sub, list):
                    class_body.extend(sub)
                elif sub is not None:
                    class_body.append(sub)
            else:
                # Simple NAME = expr
                value = self.visit(cexpr)
                target = ast.Name(id=cname, ctx=ast.Store())
                assign = self._synthetic_pos(ast.Assign(targets=[target], value=value), node)
                class_body.append(assign)
        class_body.extend(methods)
        if not class_body:
            class_body = [self._synthetic_pos(ast.Pass(), node)]
        result = self._set_pos(ast.ClassDef(name=node.name, bases=bases, keywords=[], body=class_body, decorator_list=[]), node)
        # Phase 4: support decorators on classes
        decorators = getattr(node, 'decorators', []) or []
        if decorators:
            decorator_list = [self.visit(d) for d in decorators]
            result.decorator_list = decorator_list
        return result

    def visit_SwitchStatement(self, node):
        temp_var = "__pylua_switch_val__"
        assign_stmt = self._synthetic_pos(ast.Assign(targets=[ast.Name(id=temp_var, ctx=ast.Store())], value=self.visit(node.expr)), node)
        current_orelse = self._body(node.default_body, node) if node.default_body else []
        for case_values, body in reversed(node.cases):
            test = self._make_case_test(temp_var, case_values)
            if_stmt = self._synthetic_pos(ast.If(test=test, body=self._body(body, node), orelse=current_orelse), node)
            current_orelse = [if_stmt]
        delete_stmt = self._synthetic_pos(ast.Delete(targets=[ast.Name(id=temp_var, ctx=ast.Del())]), node)
        return [assign_stmt] + current_orelse + [delete_stmt]

    def _make_case_test(self, temp_var, case_values):
        val = ast.Name(id=temp_var, ctx=ast.Load())
        if isinstance(case_values, CaseRange):
            return ast.Compare(left=self.visit(case_values.start), ops=[ast.LtE(), ast.LtE()], comparators=[val, self.visit(case_values.end)])
        elif isinstance(case_values, CaseValueList):
            return ast.Compare(left=val, ops=[ast.In()], comparators=[ast.List(elts=[self.visit(v) for v in case_values.values], ctx=ast.Load())])
        else:
            return ast.Compare(left=val, ops=[ast.Eq()], comparators=[self.visit(case_values)])

    def visit_TryStatement(self, node):
        handlers = []
        for exc_type, var_name, catch_body in node.catch_clauses:
            body = self._body(catch_body, node)
            if var_name:
                rebind = self._synthetic_pos(ast.Assign(
                    targets=[ast.Name(id=var_name, ctx=ast.Store())],
                    value=ast.Call(
                        func=ast.Name(id='_pylua_exc_message', ctx=ast.Load()),
                        args=[ast.Name(id=var_name, ctx=ast.Load())],
                        keywords=[]
                    )
                ), node)
                body = [rebind] + body
            exc_expr = ast.Call(
                func=ast.Name(id='_pylua_resolve_exception', ctx=ast.Load()),
                args=[ast.Constant(value=exc_type)],
                keywords=[]
            )
            handlers.append(ast.ExceptHandler(type=exc_expr, name=var_name, body=body))
        finalbody = self._body(node.finally_body, node) if node.finally_body else []
        if not handlers and not finalbody:
            return self._body(node.try_body, node)
        return self._set_pos(ast.Try(
            body=self._body(node.try_body, node),
            handlers=handlers,
            orelse=[],
            finalbody=finalbody
        ), node)

    def visit_RaiseStatement(self, node):
        if node.exception_expr is None:
            return self._set_pos(ast.Raise(exc=None, cause=None), node)
        exc_node = node.exception_expr
        if isinstance(exc_node, FunctionCall) and isinstance(exc_node.func, Identifier):
            exc_name = exc_node.func.name
            args = [self.visit(a) for a in exc_node.positional_args]
            kwargs = [ast.keyword(arg=k, value=self.visit(v)) for k, v in exc_node.keyword_args]
            make_call = ast.Call(
                func=ast.Name(id='_pylua_make_exception', ctx=ast.Load()),
                args=[ast.Constant(value=exc_name)] + args,
                keywords=kwargs
            )
            return self._set_pos(ast.Raise(exc=make_call, cause=None), node)
        return self._set_pos(ast.Raise(exc=self.visit(exc_node), cause=None), node)

    _PYLUA_EXTENSIONS = ('.pylua', '.lua', '.txt')

    def _is_pylua_module_path(self, module_path):
        return module_path.endswith(self._PYLUA_EXTENSIONS)

    def _pylua_module_alias(self, module_path, explicit_alias):
        if explicit_alias:
            return explicit_alias
        base_name = os.path.basename(module_path)
        return os.path.splitext(base_name)[0]

    def _make_pylua_module_load(self, module_path, alias, node):
        loader_call = ast.Call(
            func=ast.Name(id='_pylua_load_module', ctx=ast.Load()),
            args=[
                ast.Constant(value=module_path),
                ast.Constant(value=alias),
            ],
            keywords=[],
        )
        return self._set_pos(ast.Assign(targets=[ast.Name(id=alias, ctx=ast.Store())], value=loader_call), node)

    def visit_ImportStatement(self, node):
        module_path = node.module_path
        if self._is_pylua_module_path(module_path):
            alias = self._pylua_module_alias(module_path, node.alias)
            return self._make_pylua_module_load(module_path, alias, node)
        # [FIX 4] For dotted imports without an alias, emit a proxy
        # binding: `import a.b` becomes
        #     a = _pylua_import_proxy('a', 'a.b')
        # which returns a ModuleProxy that exposes .b as a child.
        parts = module_path.split('.')
        if node.alias:
            return self._set_pos(ast.Import(names=[ast.alias(name=module_path, asname=node.alias)]), node)
        if len(parts) > 1:
            root = parts[0]
            proxy_call = ast.Call(
                func=ast.Name(id='_pylua_import_proxy', ctx=ast.Load()),
                args=[ast.Constant(value=root), ast.Constant(value=module_path)],
                keywords=[]
            )
            return self._set_pos(ast.Assign(targets=[ast.Name(id=root, ctx=ast.Store())], value=proxy_call), node)
        return self._set_pos(ast.Import(names=[ast.alias(name=module_path, asname=node.alias)]), node)

    def visit_FromImportStatement(self, node):
        module_path = node.module_path
        if self._is_pylua_module_path(module_path):
            mod_alias = self._next_temp()
            load_stmt = self._make_pylua_module_load(module_path, mod_alias, node)
            assigns = []
            for name, alias in node.names:
                attr_alias = alias or name
                assigns.append(self._set_pos(ast.Assign(targets=[ast.Name(id=attr_alias, ctx=ast.Store())], value=ast.Subscript(value=ast.Attribute(value=ast.Name(id=mod_alias, ctx=ast.Load()), attr='attributes', ctx=ast.Load()), slice=ast.Constant(value=name), ctx=ast.Load())), node))
            cleanup = self._set_pos(ast.Delete(targets=[ast.Name(id=mod_alias, ctx=ast.Del())]), node)
            return [load_stmt] + assigns + [cleanup]
        names = [ast.alias(name=n, asname=a) for n, a in node.names]
        return self._set_pos(ast.ImportFrom(module=module_path, names=names, level=0), node)

    # ==================== Phase 4: New Statement Visitors ====================
    def visit_WithStatement(self, node):
        # with EXPR as VAR do ... end  -->  with EXPR as VAR: ...
        # If no var_name, use `with EXPR as _:`
        item = ast.withitem(
            context_expr=self.visit(node.item_expr),
            optional_vars=ast.Name(id=node.var_name, ctx=ast.Store()) if node.var_name else None,
        )
        body = self._body(node.body, node)
        return self._set_pos(ast.With(items=[item], body=body), node)

    def visit_YieldStatement(self, node):
        # yield EXPR  -->  yield EXPR
        value = self.visit(node.value) if node.value is not None else None
        return self._set_pos(ast.Expr(value=ast.Yield(value=value)), node)

    def visit_YieldFromStatement(self, node):
        # yield from EXPR  -->  yield from EXPR
        value = self.visit(node.value)
        return self._set_pos(ast.Expr(value=ast.YieldFrom(value=value)), node)

    def visit_AssertStatement(self, node):
        # assert EXPR, MSG  -->  assert EXPR, MSG
        test = self.visit(node.expr)
        msg = self.visit(node.msg) if node.msg is not None else None
        return self._set_pos(ast.Assert(test=test, msg=msg), node)

    def visit_PassStatement(self, node):
        return self._set_pos(ast.Pass(), node)

    def visit_AwaitExpr(self, node):
        # await EXPR  -->  await EXPR
        return self._set_pos(ast.Await(value=self.visit(node.expr)), node)

    def _make_comprehension(self, loop):
        var_name, iterable_expr, filter_expr = loop
        target = ast.Name(id=var_name, ctx=ast.Store())
        iter_val = self.visit(iterable_expr)
        ifs = [self._truthy(self.visit(filter_expr))] if filter_expr else []
        return ast.comprehension(target=target, iter=iter_val, ifs=ifs, is_async=0)

# ==================== DRIVER ====================
HEADER_TEMPLATE = '''# Auto-generated from {src_name} by PyLua Compiler
import sys
import os as _os
# PREVENT pycache GENERATION
sys.dont_write_bytecode = True
# Fix Import Paths
_compiler_dir = {compiler_dir_repr}
_script_dir = _os.path.dirname(_os.path.abspath(__file__))
if _os.path.isdir(_compiler_dir) and _compiler_dir not in sys.path:
    sys.path.insert(0, _compiler_dir)
if _script_dir not in sys.path:
    sys.path.insert(0, _script_dir)
# PyLua Exception Types (must match pylua.py)
# Phase 1 fix: PyLua exceptions inherit from both PyLuaException AND the
# corresponding Python exception, so Python libraries that catch
# ValueError/TypeError/etc. will properly catch PyLua-raised exceptions.
class PyLuaException(Exception):
    def __init__(self, message, type_name="PyLuaException", line=None, col=None):
        super().__init__(message)
        self.message = message
        self.type_name = type_name
        self.line = line
        self.col = col
class ValueError_(ValueError, PyLuaException):
    def __init__(self, message, line=None, col=None):
        ValueError.__init__(self, message)
        PyLuaException.__init__(self, message, "ValueError", line, col)
class TypeError_(TypeError, PyLuaException):
    def __init__(self, message, line=None, col=None):
        TypeError.__init__(self, message)
        PyLuaException.__init__(self, message, "TypeError", line, col)
class IndexError_(IndexError, PyLuaException):
    def __init__(self, message, line=None, col=None):
        IndexError.__init__(self, message)
        PyLuaException.__init__(self, message, "IndexError", line, col)
class KeyError_(KeyError, PyLuaException):
    def __init__(self, message, line=None, col=None):
        KeyError.__init__(self, message)
        PyLuaException.__init__(self, message, "KeyError", line, col)
class NameError_(NameError, PyLuaException):
    def __init__(self, message, line=None, col=None):
        NameError.__init__(self, message)
        PyLuaException.__init__(self, message, "NameError", line, col)
class ZeroDivisionError_(ZeroDivisionError, PyLuaException):
    def __init__(self, message, line=None, col=None):
        ZeroDivisionError.__init__(self, message)
        PyLuaException.__init__(self, message, "ZeroDivisionError", line, col)
class RuntimeError_(RuntimeError, PyLuaException):
    def __init__(self, message, line=None, col=None):
        RuntimeError.__init__(self, message)
        PyLuaException.__init__(self, message, "RuntimeError", line, col)
class ImportError_(ImportError, PyLuaException):
    def __init__(self, message, line=None, col=None):
        ImportError.__init__(self, message)
        PyLuaException.__init__(self, message, "ImportError", line, col)
class AttributeError_(AttributeError, PyLuaException):
    def __init__(self, message, line=None, col=None):
        AttributeError.__init__(self, message)
        PyLuaException.__init__(self, message, "AttributeError", line, col)
class StopIteration_(StopIteration, PyLuaException):
    def __init__(self, message="", line=None, col=None):
        StopIteration.__init__(self, message)
        PyLuaException.__init__(self, message, "StopIteration", line, col)
class FileNotFoundError_(FileNotFoundError, PyLuaException):
    def __init__(self, message, line=None, col=None):
        FileNotFoundError.__init__(self, message)
        PyLuaException.__init__(self, message, "FileNotFoundError", line, col)
class OSError_(OSError, PyLuaException):
    def __init__(self, message, line=None, col=None):
        OSError.__init__(self, message)
        PyLuaException.__init__(self, message, "OSError", line, col)
class NotImplementedError_(NotImplementedError, PyLuaException):
    def __init__(self, message, line=None, col=None):
        NotImplementedError.__init__(self, message)
        PyLuaException.__init__(self, message, "NotImplementedError", line, col)
class OverflowError_(OverflowError, PyLuaException):
    def __init__(self, message, line=None, col=None):
        OverflowError.__init__(self, message)
        PyLuaException.__init__(self, message, "OverflowError", line, col)
class AssertionError_(AssertionError, PyLuaException):
    def __init__(self, message, line=None, col=None):
        AssertionError.__init__(self, message)
        PyLuaException.__init__(self, message, "AssertionError", line, col)
class StopAsyncIteration_(StopAsyncIteration, PyLuaException):
    def __init__(self, message="", line=None, col=None):
        StopAsyncIteration.__init__(self, message)
        PyLuaException.__init__(self, message, "StopAsyncIteration", line, col)
_PYLUA_EXCEPTIONS = {{
    'ValueError': ValueError_,
    'TypeError': TypeError_,
    'IndexError': IndexError_,
    'KeyError': KeyError_,
    'NameError': NameError_,
    'ZeroDivisionError': ZeroDivisionError_,
    'RuntimeError': RuntimeError_,
    'ImportError': ImportError_,
    'AttributeError': AttributeError_,
    'StopIteration': StopIteration_,
    'FileNotFoundError': FileNotFoundError_,
    'OSError': OSError_,
    'NotImplementedError': NotImplementedError_,
    'OverflowError': OverflowError_,
    'AssertionError': AssertionError_,
    'StopAsyncIteration': StopAsyncIteration_,
    'PyLuaException': PyLuaException,
}}
# Built-in shims
def string(val):
    if val is None:
        return "null"
    return str(val)
string._pylua_type = str
def _pylua_stringify(val):
    return "null" if val is None else str(val)
null = None
true = True
false = False
# [FIX 1] Builtins that pylua.py now provides. Every name here
# maps to Python's own implementation so semantics are identical
# between interpreter mode and --jit mode.
import builtins as _pylua_py_builtins
chr = _pylua_py_builtins.chr
ord = _pylua_py_builtins.ord
tuple = _pylua_py_builtins.tuple
set = _pylua_py_builtins.set
frozenset = _pylua_py_builtins.frozenset
bytes = _pylua_py_builtins.bytes
bytearray = _pylua_py_builtins.bytearray
iter = _pylua_py_builtins.iter
next = _pylua_py_builtins.next
all = _pylua_py_builtins.all
any = _pylua_py_builtins.any
callable = _pylua_py_builtins.callable
getattr = _pylua_py_builtins.getattr
setattr = _pylua_py_builtins.setattr
hasattr = _pylua_py_builtins.hasattr
delattr = _pylua_py_builtins.delattr
repr = _pylua_py_builtins.repr
hex = _pylua_py_builtins.hex
oct = _pylua_py_builtins.oct
bin = _pylua_py_builtins.bin
id = _pylua_py_builtins.id
hash = _pylua_py_builtins.hash
format = _pylua_py_builtins.format
vars = _pylua_py_builtins.vars
dir = _pylua_py_builtins.dir
# [FIX 3] _pylua_real_type is Python's real type(), used for the
# 3-argument form type(name, bases, ns). The header's `type`
# shim handles the 1-argument form (returns a name string).
_pylua_real_type = _pylua_py_builtins.type
def _pylua_import_proxy(root_name, full_path):
    """[FIX 4] ModuleProxy equivalent — binds `a` in `import a.b`
    to a namespace that exposes .b as an attribute, recursively."""
    import importlib as _il
    class _ModuleProxy:
        __slots__ = ('_prefix', '_root', '_children')
        def __init__(self, prefix, root):
            self._prefix = prefix
            self._root = root
            self._children = {{}}
        def __repr__(self):
            return "<PyLuaModuleProxy " + self._prefix + ">"
        def __getattr__(self, name):
            if name in self._children:
                return self._children[name]
            sub = self._prefix + "." + name
            try:
                m = _il.import_module(sub)
                self._children[name] = m
                return m
            except ImportError:
                pass
            try:
                root_mod = _il.import_module(self._root)
                v = getattr(root_mod, name)
                self._children[name] = v
                return v
            except (ImportError, AttributeError):
                raise AttributeError("module '" + self._prefix + "' has no attribute '" + name + "'")
    return _ModuleProxy(root_name, root_name)
def _pylua_truthy(val):
    if val is None or val is False:
        return False
    if val is True:
        return True
    t = type(val)
    if t is int or t is float:
        return val != 0
    if t is str or t is list or t is tuple or t is dict:
        return len(val) > 0
    try:
        return bool(val)
    except (TypeError, ValueError) as e:
        raise TypeError("truth value of " + t.__name__ + " is ambiguous: " + str(e))
def _pylua_is(a, b):
    # Identity test mirroring the interpreter's `left is right` (ComparisonOp
    # 'is'). Routed through a helper so the generated source never writes
    # `is`/`is not` next to an int/str literal, which Python flags as a
    # SyntaxWarning ("is with 'int' literal. Did you mean '=='?"). The `is`
    # here operates on the two call arguments (always held as locals), so
    # identity semantics are unchanged.
    return a is b
def _pylua_isnot(a, b):
    return a is not b
def _pylua_contains(container, item):
    t = type(container)
    if t is list or t is tuple or t is str or t is dict:
        return item in container
    try:
        return item in container
    except TypeError:
        return False
def _pylua_iter(obj):
    """Phase 1 interop: PyLua allows __iter__ to return a list/tuple/iterable;
    Python's iter() requires an actual iterator. This shim handles both."""
    if hasattr(obj, '__iter__'):
        result = obj.__iter__()
        # If __iter__ returned an iterator (has __next__), use it directly
        if hasattr(result, '__next__'):
            return result
        # Otherwise, treat the return value as an iterable and get its iterator
        return iter(result)
    return iter(obj)
def _pylua_next(iterator, default=None):
    """Phase 1 interop: next() that handles PyLua generators and Python iterators."""
    if hasattr(iterator, '__next__'):
        return next(iterator) if default is None else next(iterator, default)
    if hasattr(iterator, '__iter__'):
        # It's an iterable, not an iterator — get its iterator first
        it = _pylua_iter(iterator)
        return next(it) if default is None else next(it, default)
    if default is not None:
        return default
    raise TypeError("object is not an iterator")
def _pylua_div(op, left, right):
    if right == 0:
        if op == '/':
            raise ZeroDivisionError("division by zero")
        elif op == '//':
            raise ZeroDivisionError_("floor division by zero")
        else:
            raise ZeroDivisionError_("modulo by zero")
    if op == '/':
        return left / right
    elif op == '//':
        return left // right
    else:
        return left % right
def _pylua_resolve_exception(name):
    """Resolve an exception name for catch handlers.
    Phase 1 fix: return the Python parent class (e.g. ValueError) rather
    than the PyLua subclass (ValueError_) so that 'catch ValueError' matches
    BOTH PyLua-raised ValueError_ instances AND Python's native ValueError.
    """
    if name in _PYLUA_EXCEPTIONS:
        pylua_cls = _PYLUA_EXCEPTIONS[name]
        # Get the Python parent (e.g. ValueError from ValueError_(ValueError, PyLuaException))
        for base in pylua_cls.__bases__:
            if base is not PyLuaException and base is not Exception:
                # Return the Python builtin (ValueError, TypeError, etc.)
                return base
        return pylua_cls
    return globals().get(name, Exception)
def _pylua_exc_message(exc):
    msg = getattr(exc, 'message', None)
    if msg is not None:
        return msg
    return str(exc)
def _pylua_make_exception(name, *args, **kwargs):
    """Create an exception instance by name.
    Uses the PyLua subclass (e.g. ValueError_) so the resulting exception
    is catchable by both PyLua's `catch ValueError` (which resolves to
    Python's ValueError parent) and `catch PyLuaException`."""
    if name in _PYLUA_EXCEPTIONS:
        cls = _PYLUA_EXCEPTIONS[name]
        try:
            return cls(*args, **kwargs)
        except TypeError:
            # If the PyLua subclass constructor rejects the args,
            # fall back to Python's builtin constructor.
            for base in cls.__bases__:
                if base is not PyLuaException and base is not Exception:
                    return base(*args, **kwargs)
            raise
    py_cls = globals().get(name, Exception)
    return py_cls(*args, **kwargs)
# Environment helpers
# Nuitka --onefile extracts files to a temp directory.
# We must override __file__ and __dir__ to point to the actual .exe location.
if "__compiled__" in globals():
    __file__ = _os.path.abspath(sys.executable)
    __dir__ = _os.path.dirname(__file__)
else:
    __file__ = _os.path.abspath(__file__)
    __dir__ = _os.path.dirname(__file__)
# Phase 1: __name__ is set to '__main__' for the top-level compiled script
__name__ = '__main__'
def cwd():
    return _os.getcwd()
def script_dir():
    return __dir__
def interpreter_dir():
    # FIX: In compiled mode, pylua.__file__ points to the Nuitka temp folder.
    # We must return the executable's directory so the app can find its
    # own resources (like pylua.py) next to the .exe, NOT the temp folder.
    return __dir__
def cls():
    """Clear the terminal screen and home the cursor (BASIC CLS)."""
    try:
        sys.stdout.write("\\033[2J\\033[H")
        sys.stdout.flush()
    except Exception:
        pass
    return None
def locate(row, col):
    """Move cursor to 1-based (row, col) (BASIC LOCATE)."""
    try:
        sys.stdout.write("\\033[" + str(max(1, int(row))) + ";"
                         + str(max(1, int(col))) + "H")
        sys.stdout.flush()
    except (TypeError, ValueError):
        pass
    return None
# `debug` mirrors the interpreter's debug module (a SimpleNamespace with
# sethook/gethook/clearhook/traceback/getinfo/line). Compiled code has no
# interpreter line-tracing core, so the hook methods are inert no-ops and the
# accessors return the same defaults the interpreter returns when no hook is set.
import types as _pylua_debug_types
debug = _pylua_debug_types.SimpleNamespace()
debug.sethook = lambda hook, mask="l": None
debug.gethook = lambda: (None, "")
debug.clearhook = lambda: None
debug.traceback = lambda: __import__('traceback').format_exc()
debug.getinfo = lambda level=1: {{"currentline": 0, "source": "<unknown>", "name": "<module>"}}
debug.line = lambda: 0
# The interpreter exposes `asyncio` as a global so async/await code can drive
# coroutines without an explicit import. Mirror that here.
import asyncio
def _pylua_numeric_range(start, end, step=1):
    if step > 0:
        return range(start, end + 1, step)
    elif step < 0:
        return range(start, end - 1, step)
    else:
        raise ValueError('step cannot be zero')
_original_print = print
# CLI COLOR SYSTEM: bright / dim / RGB / bg (mirrors pylua.py's _resolve_color).
# The old shim only knew a handful of named foreground colors and forwarded
# bg=/hex/tuple specs to Python's real print(), which rejected them. This port
# resolves fg+bg exactly like the interpreter and emits the ANSI wraps itself.
_PYLUA_RESET = "\\033[0m"
_PYLUA_FG = {{
    "black": "30", "red": "31", "green": "32", "yellow": "33",
    "blue": "34", "magenta": "35", "cyan": "36", "white": "37",
    "gray": "90", "grey": "90",
    "bright_black": "90", "bright_red": "91", "bright_green": "92",
    "bright_yellow": "93", "bright_blue": "94", "bright_magenta": "95",
    "bright_cyan": "96", "bright_white": "97",
}}
_PYLUA_BG = {{k: str(int(v) + 10) for k, v in _PYLUA_FG.items()}}
def _pylua_resolve_color(name, is_bg=False):
    """Resolve a color spec to an ANSI escape string.
    Accepts: "red", "bright_red", "dim_green", "bg:blue", "#FF8800",
    (255, 136, 0). Returns "" if unknown."""
    if name is None:
        return ""
    if isinstance(name, (_pylua_py_builtins.list, _pylua_py_builtins.tuple)) and len(name) == 3:
        try:
            r, g, b = int(name[0]), int(name[1]), int(name[2])
            code = "48" if is_bg else "38"
            return "\\033[" + code + ";2;" + str(r) + ";" + str(g) + ";" + str(b) + "m"
        except (TypeError, ValueError):
            return ""
    s = str(name).strip().lower()
    if not s:
        return ""
    if s.startswith("#") and len(s) == 7:
        try:
            r, g, b = int(s[1:3], 16), int(s[3:5], 16), int(s[5:7], 16)
            code = "48" if is_bg else "38"
            return "\\033[" + code + ";2;" + str(r) + ";" + str(g) + ";" + str(b) + "m"
        except ValueError:
            return ""
    if s.startswith("bg:"):
        s = s[3:]
        is_bg = True
    dim = False
    bright = False
    if s.startswith("dim_"):
        dim = True
        s = s[4:]
    if s.startswith("bright_"):
        bright = True
        s = s[7:]
    code = (_PYLUA_BG if is_bg else _PYLUA_FG).get(s)
    if code is None:
        return ""
    prefix = ""
    if dim:
        prefix = "\\033[2m"
    elif bright:
        prefix = "\\033[1m"
    return prefix + "\\033[" + code + "m"
def print(*args, sep=" ", ends="\\n", color=None, bg=None, **kwargs):
    text = sep.join(str(a) for a in args)
    fg = _pylua_resolve_color(color, is_bg=False) if color is not None else ""
    bgs = _pylua_resolve_color(bg, is_bg=True) if bg is not None else ""
    if fg or bgs:
        text = fg + bgs + text + _PYLUA_RESET
    _original_print(text + ends, end="")
    return None
_original_input = input
def input(prompt="", color=None):
    code = _resolve_color(color, is_bg=False) if color is not None else ""
    p = (code + str(prompt) + _RESET) if code else str(prompt)
    return _pylua_py_builtins.input(p)
_builtin_type = type
def type(obj, bases=None, ns=None):
    """[FIX 3] Dual-form type().
    1-argument: return a name string (PyLua legacy).
    3-argument: construct a class via Python's real type().
    """
    if bases is not None and ns is not None:
        return _pylua_real_type(obj, bases, ns)
    if obj is None:
        return "null"
    t = _builtin_type(obj)
    if t is bool: return "bool"
    if t is int: return "int"
    if t is float: return "float"
    if t is str: return "string"
    if t is list: return "list"
    if t is dict: return "dict"
    if t is tuple: return "tuple"
    # Phase 4: support for generator and coroutine types
    import types as _types_mod
    if t is _types_mod.GeneratorType: return "generator"
    import asyncio as _asyncio_mod
    if _asyncio_mod.iscoroutine(obj): return "coroutine"
    module = getattr(t, '__module__', '')
    if module.startswith('numpy') or module.startswith('pandas'):
        return t.__name__
    return t.__name__
_builtin_isinstance = isinstance
def isinstance(obj, cls):
    pylua_type = getattr(cls, '_pylua_type', None)
    if pylua_type is not None:
        return _builtin_isinstance(obj, pylua_type)
    return _builtin_isinstance(obj, cls)
# [FIX 1b] reversed returns a list to match interpreter pre-[FIX 1]
_builtin_reversed = reversed
def reversed(seq):
    return list(_builtin_reversed(seq))
_builtin_map = map
def map(func, *iterables):
    return list(_builtin_map(func, *iterables))
_builtin_filter = filter
def filter(func, iterable):
    return list(_builtin_filter(func, iterable))
# Phase 1: list() must use _pylua_iter so classes with __iter__ that returns
# a list/tuple (PyLua-allowed) work correctly under Python.
_builtin_list = list
def list(iterable=None):
    if iterable is None:
        return []
    return _builtin_list(_pylua_iter(iterable))
list._pylua_type = _builtin_list
# Phase 1: tuple() and set() also use __iter__() internally
_builtin_tuple = tuple
def tuple(iterable=()):
    if iterable == ():
        return ()
    return _builtin_tuple(_pylua_iter(iterable))
tuple._pylua_type = _builtin_tuple
_builtin_set = set
def set(iterable=None):
    if iterable is None:
        return _builtin_set()
    return _builtin_set(_pylua_iter(iterable))
set._pylua_type = _builtin_set
# Phase 1: in operator must also handle PyLua objects with __iter__ returning list
# (already handled by _pylua_contains for `in` checks on lists/tuples/str/dict)
import ast as _ast_module
_pylua_module_cache = {{}}
class _PyLuaModule:
    __slots__ = ('name', 'attributes')
    def __init__(self, name, attributes):
        self.name = name
        self.attributes = attributes
    def __getattr__(self, attr):
        try:
            return self.attributes[attr]
        except KeyError:
            raise AttributeError("'PyLuaModule' object has no attribute '" + attr + "'")
    def __repr__(self):
        return "<PyLuaModule '" + self.name + "'>"
def _pylua_load_module(module_id, alias):
    parts = module_id.rsplit('.', 1)
    if len(parts) == 2:
        path_part = parts[0].replace('.', _os.sep)
        ext = parts[1]
        rel_path = path_part + '.' + ext
    else:
        rel_path = module_id.replace('.', _os.sep)
    _script_dir = globals().get('__dir__', _os.getcwd())
    _cwd = _os.getcwd()
    _search_dirs = [
        _os.path.join(_script_dir, 'modules'),
        _os.path.join(_cwd, 'libs'),
        _script_dir
    ]
    abs_path = None
    for base_dir in _search_dirs:
        candidate = _os.path.join(base_dir, rel_path)
        if _os.path.isfile(candidate):
            abs_path = candidate
            break
    if abs_path is None:
        raise ImportError("PyLua module file not found: " + module_id)
    cache_key = _os.path.abspath(abs_path)
    if cache_key in _pylua_module_cache:
        return _pylua_module_cache[cache_key]
    try:
        with open(abs_path, 'r', encoding='utf-8') as _f:
            _src = _f.read()
    except UnicodeDecodeError:
        with open(abs_path, 'r', encoding='utf-8-sig') as _f:
            _src = _f.read()
    if _src and _src[0] == '\\ufeff':
        _src = _src[1:]
    _src = _src.replace('\\r\\n', '\\n').replace('\\r', '\\n')
    try:
        from pylua import Lexer as _Lexer, Parser as _Parser
        from pyluacompiler import PyLuaToPythonCompiler as _Compiler
    except ImportError as _ie:
        raise ImportError("PyLua runtime not available: " + str(_ie))
    _lex = _Lexer(_src, abs_path)
    _toks = _lex.tokenize()
    _par = _Parser(_toks, abs_path, _src)
    _pylua_ast = _par.parse()
    _comp = _Compiler()
    _py_ast = _comp.compile_module(_pylua_ast)
    _py_src = _ast_module.unparse(_py_ast)
    _ns = {{
        '__file__': abs_path,
        '__dir__': _os.path.dirname(abs_path),
        '__name__': alias,
    }}
    _code = compile(_py_src, abs_path, 'exec')
    exec(_code, _ns)
    _attrs = {{k: v for k, v in _ns.items() if not k.startswith('__')}}
    _mod = _PyLuaModule(alias, _attrs)
    _pylua_module_cache[cache_key] = _mod
    return _mod
_original_excepthook = sys.excepthook
def _pylua_excepthook(exc_type, exc_value, exc_tb):
    if issubclass(exc_type, PyLuaException):
        _original_print("PyLua" + exc_value.type_name + ": " + exc_value.message, file=sys.stderr)
        if exc_value.line is not None:
            col = exc_value.col if exc_value.col is not None else 0
            _original_print("  Line " + str(exc_value.line) + ", Col " + str(col), file=sys.stderr)
        sys.exit(1)
    type_name = exc_type.__name__
    if type_name in _PYLUA_EXCEPTIONS:
        _original_print("PyLua" + type_name + ": " + str(exc_value), file=sys.stderr)
        sys.exit(1)
    _original_excepthook(exc_type, exc_value, exc_tb)
sys.excepthook = _pylua_excepthook
# ==================== UPPERCASE BUILTIN ALIASES ====================
# For BASIC dialect compatibility, expose uppercase aliases for all builtins
# and shims so that code like PRINT, LEN, TYPE, VALUEERROR, etc. works.
STRING = string
NULL = null
TRUE = true
FALSE = false
CHR = chr
ORD = ord
TUPLE = tuple
SET = set
FROZENSET = frozenset
BYTES = bytes
BYTEARRAY = bytearray
ITER = iter
NEXT = next
ALL = all
ANY = any
CALLABLE = callable
GETATTR = getattr
SETATTR = setattr
HASATTR = hasattr
DELATTR = delattr
REPR = repr
HEX = hex
OCT = oct
BIN = bin
ID = id
HASH = hash
FORMAT = format
VARS = vars
DIR = dir
TYPE = type
ISINSTANCE = isinstance
REVERSED = reversed
MAP = map
FILTER = filter
LIST = list
PRINT = print
INPUT = input
LEN = len
RANGE = range
SORTED = sorted
SUM = sum
ABS = abs
ROUND = round
MIN = min
MAX = max
ENUMERATE = enumerate
ZIP = zip
INT = int
FLOAT = float
DICT = dict
BOOL = bool
STR = str
OPEN = open
SUPER = super
OBJECT = object
EXCEPTION = Exception
# Auto-generate uppercase aliases for every remaining user-facing builtin
# (cls->CLS, locate->LOCATE, debug->DEBUG, asyncio->ASYNCIO, cwd->CWD,
# script_dir->SCRIPT_DIR, interpreter_dir->INTERPRETER_DIR, ...), mirroring
# the interpreter's _install_uppercase_builtin_aliases. This keeps the BASIC
# dialect (PRINT/LEN/CLS/...) in sync with pylua.py automatically as new
# builtins are added. Private/dunder names are skipped, and an uppercase name
# already defined above is never overwritten.
for _name in list(globals().keys()):
    if _name.startswith('_'):
        continue
    _upper = _name.upper()
    if _upper != _name and _upper not in globals():
        globals()[_upper] = globals()[_name]
# Add uppercase aliases for exception types
for _exc_name, _exc_cls in list(_PYLUA_EXCEPTIONS.items()):
    _PYLUA_EXCEPTIONS[_exc_name.upper()] = _exc_cls
# ==================== END UPPERCASE BUILTIN ALIASES ====================
'''

def compile_pylua_to_py(source_path, output_path=None):
    if output_path is None:
        basename = os.path.basename(source_path)
        for ext in ('.lua', '.txt', '.pylua', '.py'):
            if basename.endswith(ext):
                basename = basename[:-len(ext)]
                break
        output_path = os.path.join(
            os.path.dirname(source_path) or '.', basename + '.py')
    abs_output_path = os.path.abspath(output_path)
    output_dir = os.path.dirname(abs_output_path)
    compiler_dir = os.path.dirname(os.path.abspath(__file__))
    compiler_dir_repr = repr(compiler_dir)
    search_dirs = [compiler_dir, os.getcwd()]
    copied_files = set()
    for src_dir in search_dirs:
        if not os.path.isdir(src_dir):
            continue
        for filename in os.listdir(src_dir):
            if filename.startswith('pylua_') and filename.endswith('.py'):
                if filename in copied_files:
                    continue
                src_file = os.path.join(src_dir, filename)
                dst_file = os.path.join(output_dir, filename)
                if not os.path.exists(dst_file):
                    try:
                        shutil.copy2(src_file, dst_file)
                        print(f"  [Auto-copied dependency] {filename} -> {output_dir}")
                    except Exception as e:
                        print(f"  [Warning] Could not copy {filename}: {e}")
                copied_files.add(filename)
    try:
        with open(source_path, 'r', encoding='utf-8') as f:
            source = f.read()
    except UnicodeDecodeError:
        with open(source_path, 'r', encoding='utf-8-sig') as f:
            source = f.read()
    if source and source[0] == '\ufeff':
        source = source[1:]
    source = source.replace('\r\n', '\n').replace('\r', '\n')
    lexer = Lexer(source, source_path)
    tokens = lexer.tokenize()
    parser = Parser(tokens, source_path, source)
    pylua_ast = parser.parse()
    compiler = PyLuaToPythonCompiler()
    python_ast = compiler.compile_module(pylua_ast)
    python_source = ast.unparse(python_ast)
    header = HEADER_TEMPLATE.format(
        src_name=os.path.basename(source_path),
        compiler_dir_repr=compiler_dir_repr
    )
    with open(abs_output_path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(header + python_source)
    print(f"Successfully transpiled: {source_path} -> {abs_output_path}")
    return abs_output_path

def compile_to_native(source_path, output_name=None):
    """
    Compiles PyLua source to a standalone native folder (No temp extraction).
    """
    print(f"[Native] Step 1: Transpiling {source_path} to Python...")
    py_file = compile_pylua_to_py(source_path)
    print(f"[Native] Step 2: Compiling to standalone native folder via Nuitka...")
    import subprocess
    cmd = [
        sys.executable, "-m", "nuitka",
        "--standalone",               # <-- THE ALTERNATIVE: Creates a folder, no temp extraction
        "--assume-yes-for-downloads",
        "--quiet",
        "--remove-output"
    ]
    if output_name:
        # Sets the name of the .exe inside the generated folder
        cmd.extend([f"--output-filename={output_name}"])
    cmd.append(py_file)
    try:
        subprocess.run(cmd, check=True)
        print(f"[Native] Success! Standalone folder created.")
    except subprocess.CalledProcessError as e:
        print(f"[Native Error] Native compilation failed: {e}")

if __name__ == '__main__':
    if len(sys.argv) < 2:
        print("Usage: python pyluacompiler.py <script.lua> [output.py]")
        sys.exit(1)
    src = sys.argv[1]
    out = sys.argv[2] if len(sys.argv) > 2 else None
    compile_pylua_to_py(src, out)
