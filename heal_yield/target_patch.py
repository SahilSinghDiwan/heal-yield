"""Find code in a generated test file that replaces attributes of the target.

A test that overwrites part of the package it tests is measuring its own
replacement. Published run r3 did exactly that: a repaired file ran
`cached._wrapper = _patched_wrapper` at import time and its tests were
published as passing.

`find_target_patches` reads the source and never executes it. It follows names
bound to the target package (imports, aliases, `importlib`, `getattr`, helper
functions, fixtures, `self.x`) and reports:

  * assignment to, or deletion of, an attribute of the target, `setattr` and
    `delattr` on it, and writes through its `__dict__` or `__globals__`;
  * replacement of a target module in `sys.modules`;
  * a `unittest.mock` patcher for the target that is started and not stopped in
    the same function, or in a fixture or teardown function; the same for a
    hand-made `pytest.MonkeyPatch()` that is never undone.

Patching that undoes itself is allowed: the `monkeypatch` fixture,
`with patch(...)`, and `patch` as a decorator. State set on an object the test
created is not an attribute of the package and is not reported.

METRICS.md, "Target patches", lists what reading the source cannot catch.
"""

from __future__ import annotations

import ast
from typing import Dict, List, Optional, Sequence, Tuple

# What a name or expression is known to refer to. `None` means "unknown", which
# is never reported: the check prefers missing a trick to rejecting honest code.
#   ("target", dotted)   an object reached from the target package
#   ("ns", dotted)       the namespace dict of such an object
#   ("ext", dotted)      anything imported from elsewhere, and builtins
#   ("str", text)        a string constant (UNKNOWN marks unresolved parts)
#   ("patcher", node, what)  a mock patcher or MonkeyPatch for the target
#   ("func", node)       a function defined in this file
#   ("self", node)       an instance of a class defined in this file
#   ("seq", values)      a literal sequence
Value = Optional[Tuple]

UNKNOWN = "\0"
_FUNC = (ast.FunctionDef, ast.AsyncFunctionDef)
_COMPREHENSION = (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)
_NS_WRITES = ("update", "setdefault", "pop", "popitem", "clear", "__setitem__", "__delitem__")
_ATTR_WRITES = ("__setattr__", "__delattr__")
_TEARDOWN_NAMES = ("teardown", "tearDown")
_RANK = {"target": 3, "ns": 3, "patcher": 3, "seq": 2, "func": 1, "self": 1, "ext": 1, "str": 1}


def find_target_patches(source: str, packages: Sequence[str]) -> List[Dict[str, object]]:
    """Every place `source` replaces part of `packages`, as `{"line", "what"}`.

    `packages` are top-level import names. A file that does not parse returns
    nothing: it is a collect failure, not a patch.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    return _Analysis(tree, packages).run()


class _Env(object):
    """Names bound in one scope, falling back to the enclosing scope."""

    def __init__(self, parent: Optional["_Env"] = None):
        self.parent = parent
        self.names: Dict[str, Value] = {}
        self.globals: set = set()

    def owner(self, name: str) -> Optional["_Env"]:
        """The innermost scope that binds `name`."""
        env: Optional[_Env] = self
        while env is not None and name not in env.names:
            env = env.parent
        return env


def _rank(value: Value) -> int:
    return _RANK[value[0]] if value else 0


def _best(values) -> Value:
    """The value that matters most: a name that *may* be the target counts as it."""
    return max(values, key=_rank, default=None)


class _Analysis(object):
    def __init__(self, tree: ast.Module, packages: Sequence[str]):
        self.tree = tree
        self.packages = tuple(packages)
        # Facts that can be used above the line that establishes them. The file
        # is walked twice; the second walk sees what the first one learned.
        self.returns: Dict[ast.AST, Value] = {}
        self.fixtures: Dict[str, Value] = {}
        self.self_attrs: Dict[ast.AST, Dict[str, Value]] = {}
        self.global_binds: Dict[str, Value] = {}

    def run(self) -> List[Dict[str, object]]:
        for _ in range(2):
            self.found: Dict[int, str] = {}
            self.starts: List[Tuple] = []
            self.stops: List[Tuple] = []
            self.scope: ast.AST = self.tree
            self.star_import = False
            self._scope_body(self.tree.body, _Env())
        for node, line, what, scope in self.starts:
            if not any(
                stopped in (node, None) and (where is scope or self._is_teardown(where))
                for stopped, where in self.stops
            ):
                self._report(line, what)
        return [{"line": n, "what": self.found[n]} for n in sorted(self.found)]

    def _report(self, line: int, what: str) -> None:
        self.found.setdefault(line, what)

    # ------------------------------------------------------------ helpers
    def _in_target(self, dotted: str) -> bool:
        return any(dotted == p or dotted.startswith(p + ".") for p in self.packages)

    def _imported(self, dotted: str) -> Value:
        if self._in_target(dotted):
            return ("target", dotted)
        if dotted == "mock" or dotted.startswith("mock."):
            dotted = "unittest." + dotted  # the standalone backport
        return ("ext", dotted)

    def _is_teardown(self, scope: ast.AST) -> bool:
        """Does pytest or unittest run this function for cleanup?"""
        return isinstance(scope, _FUNC) and (
            scope.name.startswith(_TEARDOWN_NAMES) or self._is_fixture(scope))

    @staticmethod
    def _is_fixture(node: ast.AST) -> bool:
        for dec in node.decorator_list:
            dec = dec.func if isinstance(dec, ast.Call) else dec
            if getattr(dec, "attr", getattr(dec, "id", "")) == "fixture":
                return True
        return False

    # ----------------------------------------------------- what is this?
    def _resolve(self, node: Optional[ast.AST], env: _Env) -> Value:
        if isinstance(node, ast.Name):
            owner = env.owner(node.id)
            if owner is not None and owner.parent is not None:
                return owner.names[node.id]
            if owner is not None or node.id in self.global_binds:
                # A module-level name may also be bound by a `global` statement.
                return _best([owner.names[node.id] if owner else None,
                              self.global_binds.get(node.id)])
            if node.id in _BUILTINS:
                return ("ext", "builtins." + node.id)
            return ("target", "*." + node.id) if self.star_import else None
        if isinstance(node, ast.Constant):
            return ("str", node.value) if isinstance(node.value, str) else None
        if isinstance(node, ast.JoinedStr):
            return ("str", "".join(
                self._text(v.value if isinstance(v, ast.FormattedValue) else v, env)
                for v in node.values))
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            text = self._text(node.left, env) + self._text(node.right, env)
            return ("str", text) if text.strip(UNKNOWN) else None
        if isinstance(node, ast.Attribute):
            return self._resolve_attribute(node, env)
        if isinstance(node, ast.Subscript):
            base = self._resolve(node.value, env)
            if base == ("ext", "sys.modules"):
                name = self._text(node.slice, env)
                return ("target", name) if self._in_target(name) else None
            if base and base[0] == "ns":
                return ("target", base[1] + ".?")
            return _best(base[1]) if base and base[0] == "seq" else None
        if isinstance(node, ast.IfExp):
            return _best([self._resolve(node.body, env), self._resolve(node.orelse, env)])
        if isinstance(node, ast.BoolOp):
            return _best([self._resolve(v, env) for v in node.values])
        if isinstance(node, ast.NamedExpr):
            return self._resolve(node.value, env)
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return ("seq", [self._resolve(e, env) for e in node.elts])
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
            return ("seq", [self._resolve(node.elt, self._comprehension_env(node, env))])
        if isinstance(node, ast.Call):
            return self._resolve_call(node, env)
        return None

    def _text(self, node: ast.AST, env: _Env) -> str:
        value = self._resolve(node, env)
        return value[1] if value and value[0] == "str" else UNKNOWN

    def _resolve_attribute(self, node: ast.Attribute, env: _Env) -> Value:
        base = self._resolve(node.value, env)
        if not base:
            return None
        if base[0] == "target":
            if node.attr in ("__dict__", "__globals__"):
                return ("ns", base[1])
            if node.attr == "__name__":
                return ("str", base[1])
            return ("target", base[1] + "." + node.attr)
        if base[0] == "ext":
            return ("ext", base[1] + "." + node.attr)
        if base[0] == "self":
            return self.self_attrs.get(base[1], {}).get(node.attr)
        return None

    def _resolve_call(self, node: ast.Call, env: _Env) -> Value:
        func = self._resolve(node.func, env)
        if not func:
            return None
        if func[0] == "func":
            return self.returns.get(func[1])
        if func[0] != "ext":
            return None  # calling something in the target gives an instance or a result
        name = func[1]
        first = node.args[0] if node.args else next(
            (k.value for k in node.keywords if k.arg == "target"), None)
        if name in ("importlib.import_module", "builtins.__import__", "pytest.importorskip"):
            text = self._text(first, env) if first is not None else ""
            return ("target", text) if self._in_target(text) else None
        if name in ("importlib.reload", "builtins.vars", "builtins.getattr"):
            value = self._resolve(first, env)
            if not value or value[0] != "target":
                return None
            if name == "builtins.vars":
                return ("ns", value[1])
            if name == "builtins.getattr" and len(node.args) > 1:
                attr = self._text(node.args[1], env)
                kind = "ns" if attr in ("__dict__", "__globals__") else "target"
                return (kind, value[1] + "." + attr.replace(UNKNOWN, "?"))
            return value
        if name in ("pytest.MonkeyPatch", "_pytest.monkeypatch.MonkeyPatch"):
            return ("patcher", node, None)
        if name.startswith("unittest.mock.patch"):
            what = self._patched_by(node, first, env)
            return ("patcher", node, what) if what else None
        return None

    def _patched_by(self, node: ast.Call, first: Optional[ast.AST], env: _Env) -> Optional[str]:
        """What a `patch(...)` call replaces, if that is part of the target."""
        value = self._resolve(first, env)
        if not value:
            return None
        if value[0] in ("target", "ns"):
            return value[1]
        if value[0] == "str" and self._in_target(value[1]):
            return value[1]
        if value[1] == "sys.modules":
            return self._target_key(node, env)
        return None

    def _target_key(self, node: ast.Call, env: _Env) -> Optional[str]:
        """A target module named as a key in a call that writes to `sys.modules`."""
        keys = list(node.args)
        for arg in node.args:
            if isinstance(arg, ast.Dict):
                keys += [k for k in arg.keys if k is not None]
        for key in keys:
            text = self._text(key, env)
            if self._in_target(text):
                return "sys.modules[%r]" % text
        return None

    # ------------------------------------------------------------- binding
    def _store(self, target: ast.AST, value: Value, env: _Env) -> None:
        if isinstance(target, ast.Name):
            if target.id in env.globals:
                self.global_binds[target.id] = _best([self.global_binds.get(target.id), value])
                return
            env.names[target.id] = value
        elif isinstance(target, (ast.Tuple, ast.List)):
            values = value[1] if value and value[0] == "seq" else []
            matched = len(values) == len(target.elts)
            for i, element in enumerate(target.elts):
                self._store(element, values[i] if matched else None, env)
        elif isinstance(target, ast.Starred):
            self._store(target.value, None, env)
        elif isinstance(target, (ast.Attribute, ast.Subscript)):
            self._write(target, value, env)

    def _write(self, target: ast.AST, value: Value, env: _Env) -> None:
        """Assignment to, or deletion of, `x.attr` or `x[key]`."""
        self._walk(target.value, env)
        base = self._resolve(target.value, env)
        if not base:
            return
        if isinstance(target, ast.Attribute):
            if base[0] == "target":
                self._report(target.lineno, "replaces %s.%s" % (base[1], target.attr))
            elif base[0] == "self":
                attrs = self.self_attrs.setdefault(base[1], {})
                attrs[target.attr] = _best([attrs.get(target.attr), value])
        else:
            self._walk(target.slice, env)
            if base[0] == "ns":
                self._report(target.lineno, "writes to the namespace of %s" % base[1])
            elif base == ("ext", "sys.modules") and isinstance(target.ctx, ast.Store):
                name = self._text(target.slice, env)
                if self._in_target(name):
                    self._report(target.lineno, "replaces sys.modules[%r]" % name)

    # --------------------------------------------------------- expressions
    def _comprehension_env(self, node: ast.AST, env: _Env) -> _Env:
        inner = _Env(env)
        for gen in node.generators:
            self._store(gen.target, self._element(gen.iter, inner), inner)
        return inner

    def _element(self, iterable: ast.AST, env: _Env) -> Value:
        value = self._resolve(iterable, env)
        return _best(value[1]) if value and value[0] == "seq" else None

    def _walk(self, node: Optional[ast.AST], env: _Env) -> None:
        """Look for replacing calls anywhere inside an expression."""
        if node is None:
            return
        if isinstance(node, ast.Lambda):
            for default in node.args.defaults + [d for d in node.args.kw_defaults if d]:
                self._walk(default, env)
            inner = _Env(env)
            for arg in _params(node.args):
                inner.names[arg] = None
            self._walk(node.body, inner)
            return
        if isinstance(node, _COMPREHENSION):
            env = self._comprehension_env(node, env)
        elif isinstance(node, ast.NamedExpr):
            self._store(node.target, self._resolve(node.value, env), env)
        elif isinstance(node, ast.Call):
            self._check_call(node, env)
        elif isinstance(node, ast.Attribute):
            self._check_handle(node, env)
        for child in ast.iter_child_nodes(node):
            self._walk(child, env)

    def _check_handle(self, node: ast.Attribute, env: _Env) -> None:
        """Record a patcher being started or stopped, called now or passed on."""
        if self._resolve_attribute(node, env) == ("ext", "unittest.mock.patch.stopall"):
            self.stops.append((None, self.scope))
            return
        base = self._resolve(node.value, env)
        if not base or base[0] != "patcher":
            return
        if node.attr in ("start", "__enter__") and base[2]:
            self.starts.append((
                base[1], node.lineno,
                "starts a patch of %s that is never stopped" % base[2], self.scope))
        elif node.attr in ("stop", "__exit__", "undo"):
            self.stops.append((base[1], self.scope))

    def _check_call(self, node: ast.Call, env: _Env) -> None:
        first = self._resolve(node.args[0], env) if node.args else None
        first_is_target = bool(first) and first[0] == "target"
        func = self._resolve(node.func, env)
        if func and func[0] == "ext":
            name = func[1]
            if first_is_target and name in (
                "builtins.setattr", "builtins.delattr",
                "builtins.type.__setattr__", "builtins.type.__delattr__",
                "builtins.object.__setattr__", "builtins.object.__delattr__",
            ):
                self._report(node.lineno, "%s on %s" % (name.split(".", 1)[1], first[1]))
            elif name in ("sys.modules.update", "sys.modules.__setitem__"):
                key = self._target_key(node, env)
                if key:
                    self._report(node.lineno, "replaces " + key)
        if not isinstance(node.func, ast.Attribute):
            return
        method = node.func.attr
        base = self._resolve(node.func.value, env)
        if not base:
            return
        if base[0] == "ns" and method in _NS_WRITES:
            self._report(node.lineno, "writes to the namespace of %s" % base[1])
        elif base[0] == "target" and method in _ATTR_WRITES:
            # Three arguments is the unbound form, `Class.__setattr__(obj, name, value)`;
            # it changes the target only when `obj` is itself part of the target.
            unbound = len(node.args) == (3 if method == "__setattr__" else 2)
            if first_is_target or not unbound:
                self._report(node.lineno, "%s on %s" % (method, base[1]))
        elif base[0] == "patcher" and base[2] is None and method in (
                "setattr", "delattr", "setitem", "delitem"):
            text = first[1] if first and first[0] in ("target", "ns", "str") else ""
            hit = first and (first[0] in ("target", "ns") or self._in_target(text))
            if first == ("ext", "sys.modules"):
                text = self._target_key(node, env) or ""
                hit = bool(text)
            if hit:
                self.starts.append((
                    base[1], node.lineno,
                    "patches %s with a MonkeyPatch that is never undone" % text, self.scope))

    # ---------------------------------------------------------- statements
    def _scope_body(self, body: Sequence[ast.stmt], env: _Env) -> None:
        """Run a module or function body, then the functions defined in it.

        A function runs after the names around it are bound, so its body is
        read with the enclosing scope in its final state.
        """
        deferred: List[Tuple] = []
        self._block(body, env, deferred)
        for node, outer, owner in deferred:
            self._function(node, outer, owner)

    def _function(self, node: ast.AST, outer: _Env, owner: Optional[ast.AST]) -> None:
        env = _Env(outer)
        names = _params(node.args)
        for name in names:
            env.names[name] = self.fixtures.get(name)
        if owner is not None and names:
            env.names[names[0]] = ("self", owner)
        previous, self.scope = self.scope, node
        self._scope_body(node.body, env)
        self.scope = previous
        if self._is_fixture(node):
            self.fixtures[node.name] = self.returns.get(node)

    def _returned(self, value: Optional[ast.AST], env: _Env) -> None:
        resolved = self._resolve(value, env)
        # Only the target is followed out of a function. A patcher handle is not:
        # its start and stop are matched inside the function that made it.
        if resolved and resolved[0] in ("target", "ns") and isinstance(self.scope, _FUNC):
            self.returns[self.scope] = resolved

    def _branches(self, blocks: Sequence[Sequence[ast.stmt]], env: _Env, deferred: List) -> None:
        """Alternative blocks: afterwards a name may hold what any of them bound."""
        before = dict(env.names)
        outcomes = []
        for block in blocks:
            env.names = dict(before)
            self._block(block, env, deferred)
            outcomes.append(env.names)
        merged: Dict[str, Value] = {}
        for names in outcomes:
            for name, value in names.items():
                if name not in merged or _rank(value) > _rank(merged[name]):
                    merged[name] = value
        env.names = merged

    def _block(self, body: Sequence[ast.stmt], env: _Env, deferred: List) -> None:
        for stmt in body:
            self._statement(stmt, env, deferred)

    def _statement(self, stmt: ast.stmt, env: _Env, deferred: List) -> None:
        if isinstance(stmt, ast.Import):
            for alias in stmt.names:
                bound = alias.name if alias.asname else alias.name.split(".")[0]
                env.names[alias.asname or bound] = self._imported(bound)
        elif isinstance(stmt, ast.ImportFrom):
            for alias in stmt.names:
                if stmt.level or not stmt.module:
                    env.names[alias.asname or alias.name] = None
                elif alias.name == "*":
                    self.star_import = self.star_import or self._in_target(stmt.module)
                else:
                    env.names[alias.asname or alias.name] = self._imported(
                        "%s.%s" % (stmt.module, alias.name))
        elif isinstance(stmt, _FUNC):
            for expr in stmt.decorator_list + stmt.args.defaults + stmt.args.kw_defaults:
                self._walk(expr, env)
            env.names[stmt.name] = None if stmt.decorator_list else ("func", stmt)
            deferred.append((stmt, env, None))
        elif isinstance(stmt, ast.ClassDef):
            self._class(stmt, env, deferred)
        elif isinstance(stmt, ast.Assign):
            self._walk(stmt.value, env)
            value = self._resolve(stmt.value, env)
            for target in stmt.targets:
                self._store(target, value, env)
        elif isinstance(stmt, ast.AnnAssign):
            if stmt.value is not None:
                self._walk(stmt.value, env)
                self._store(stmt.target, self._resolve(stmt.value, env), env)
        elif isinstance(stmt, ast.AugAssign):
            self._walk(stmt.value, env)
            if isinstance(stmt.target, ast.Name):
                value = self._resolve(stmt.target, env)
                if value and value[0] == "ns":
                    self._report(stmt.lineno, "writes to the namespace of %s" % value[1])
            else:
                self._write(stmt.target, None, env)
        elif isinstance(stmt, ast.Delete):
            for target in stmt.targets:
                if isinstance(target, (ast.Attribute, ast.Subscript)):
                    self._write(target, None, env)
        elif isinstance(stmt, ast.Global):
            env.globals.update(stmt.names)
        elif isinstance(stmt, ast.If):
            self._walk(stmt.test, env)
            self._branches([stmt.body, stmt.orelse], env, deferred)
        elif isinstance(stmt, (ast.For, ast.AsyncFor)):
            self._walk(stmt.iter, env)
            self._store(stmt.target, self._element(stmt.iter, env), env)
            self._branches([stmt.body, stmt.orelse], env, deferred)
        elif isinstance(stmt, ast.While):
            self._walk(stmt.test, env)
            self._branches([stmt.body, stmt.orelse], env, deferred)
        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            for item in stmt.items:
                self._walk(item.context_expr, env)
                if item.optional_vars is not None:
                    self._store(item.optional_vars, None, env)
            self._block(stmt.body, env, deferred)
        elif type(stmt).__name__ in ("Try", "TryStar"):
            handlers = []
            for handler in stmt.handlers:
                self._walk(handler.type, env)
                handlers.append(handler.body)
            self._branches([list(stmt.body) + list(stmt.orelse)] + handlers, env, deferred)
            self._block(stmt.finalbody, env, deferred)
        elif type(stmt).__name__ == "Match":
            self._walk(stmt.subject, env)
            self._branches([case.body for case in stmt.cases] + [[]], env, deferred)
        elif isinstance(stmt, ast.Return):
            self._walk(stmt.value, env)
            self._returned(stmt.value, env)
        else:
            for child in ast.iter_child_nodes(stmt):
                self._walk(child, env)
            value = getattr(stmt, "value", None)
            if isinstance(value, (ast.Yield, ast.Await)):
                self._returned(value.value, env)

    def _class(self, node: ast.ClassDef, env: _Env, deferred: List) -> None:
        for expr in node.decorator_list + node.bases + [k.value for k in node.keywords]:
            self._walk(expr, env)
        body = _Env(env)
        inner: List[Tuple] = []
        self._block(node.body, body, inner)
        attrs = self.self_attrs.setdefault(node, {})
        for name, value in body.names.items():
            attrs[name] = _best([attrs.get(name), value])
        # A method does not see the class body's names, only the scope around it.
        for method, _outer, owner in inner:
            deferred.append((method, env, owner or node))
        env.names[node.name] = None


def _params(args: ast.arguments) -> List[str]:
    every = getattr(args, "posonlyargs", []) + args.args + args.kwonlyargs
    return [a.arg for a in every + [a for a in (args.vararg, args.kwarg) if a]]


_BUILTINS = frozenset(
    ("setattr", "delattr", "getattr", "vars", "type", "object", "__import__"))

__all__ = ["find_target_patches"]
