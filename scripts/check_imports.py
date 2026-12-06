#!/usr/bin/env python3
"""Fail when sigma/ grows an import cycle or reaches across a module boundary it should not.

Imports inside functions count: a cycle hidden behind a lazy import is still a cycle.
- No import cycle among sigma modules, except the ones in ALLOWED_CYCLES; an entry that no longer matches a cycle fails too.
- Only sigma.cli imports sigma.site: the site renders, and the published-data model other tools read is sigma.catalog.
- No module imports another module's underscore-private name, as `from .m import _x` or as `m._x`, except ALLOWED_PRIVATE.
- No `except ImportError` (or ModuleNotFoundError) in sigma/: a dependency is declared, not guessed at.
- Only sigma/clock.py builds the Pacific zone (ZoneInfo("America/Los_Angeles")), except the modules in PACIFIC_PENDING.
- No module calls paths.data_root() at import time (module body, class body, default argument or decorator): a path captured
  then ignores a later SIGMA_DATA_ROOT, as the publication freeze sets one in-process.
Every allowlist entry must still be needed: one that no longer matches fails, so the lists only shrink.

    python3 scripts/check_imports.py [ROOT]

Exit 0 when everything holds, 1 with one `path:line: problem` line each otherwise.
"""
import ast
import re
import sys
from pathlib import Path

ALLOWED_CYCLES = [{"cli", "doctor"}, {"fetch", "triage"}]
ALLOWED_PRIVATE = {("links", "_get"), ("links", "_text")}
PACIFIC_PENDING = {"events"}
SITE_IMPORTERS = {"cli"}
PACIFIC_OWNER = "clock"
PACIFIC = re.compile(r"""ZoneInfo\(\s*["']America/Los_Angeles""")
IMPORT_ERRORS = {"ImportError", "ModuleNotFoundError"}
ROOT_OWNER, ROOT_RESOLVER = "paths", "data_root"


def imports(tree: ast.Module, mods: set[str]):
    """(line, module imported, names taken from it) for every sigma import in the file; local aliases of sigma modules."""
    found, alias = [], {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                parts = a.name.split(".")
                if parts[0] == "sigma" and len(parts) > 1 and parts[1] in mods:
                    found.append((node.lineno, parts[1], []))
                    if a.asname:
                        alias[a.asname] = parts[1]
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level == 0 and not (base == "sigma" or base.startswith("sigma.")):
                continue
            target = base.split(".")[1] if node.level == 0 and "." in base else base.split(".")[0] if node.level else ""
            if target in mods:
                found.append((node.lineno, target, [a.name for a in node.names]))
            elif not target:
                for a in node.names:
                    if a.name in mods:
                        found.append((node.lineno, a.name, []))
                        alias[a.asname or a.name] = a.name
    return found, alias


def import_time(node: ast.AST):
    """Every node Python evaluates when the module is imported: function and lambda bodies are skipped, their defaults and
    decorators are not."""
    yield node
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        children = [*node.decorator_list, *node.args.defaults, *[d for d in node.args.kw_defaults if d]]
    elif isinstance(node, ast.Lambda):
        children = [*node.args.defaults, *[d for d in node.args.kw_defaults if d]]
    else:
        children = list(ast.iter_child_nodes(node))
    for child in children:
        yield from import_time(child)


def cycles(graph: dict[str, set[str]]) -> list[set[str]]:
    index, low, stack, on, out = {}, {}, [], set(), []

    def visit(v):
        index[v] = low[v] = len(index)
        stack.append(v)
        on.add(v)
        for w in graph[v]:
            if w not in index:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            scc = set()
            while True:
                w = stack.pop()
                on.discard(w)
                scc.add(w)
                if w == v:
                    break
            if len(scc) > 1:
                out.append(scc)

    for v in sorted(graph):
        if v not in index:
            visit(v)
    return out


def check(root: Path) -> list[str]:
    pkg = root / "sigma"
    files = {p.stem: p for p in sorted(pkg.glob("*.py")) if p.stem != "__init__"}
    mods = set(files)
    graph: dict[str, set[str]] = {m: set() for m in mods}
    problems, private_seen, pacific_seen = [], set(), set()
    for mod, path in files.items():
        rel = path.relative_to(root)
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, str(rel))
        found, alias = imports(tree, mods)
        for line, target, names in found:
            if target != mod:
                graph[mod].add(target)
            if target == "site" and mod not in SITE_IMPORTERS:
                problems.append(f"{rel}:{line}: imports sigma.site; only {', '.join(sorted(SITE_IMPORTERS))} may (read published data through sigma.catalog)")
            for n in names:
                if n.startswith("_") and target != mod:
                    private_seen.add((target, n))
                    if (target, n) not in ALLOWED_PRIVATE:
                        problems.append(f"{rel}:{line}: imports private {target}.{n}")
        for node in ast.walk(tree):
            if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in alias
                    and alias[node.value.id] != mod and node.attr.startswith("_") and not node.attr.startswith("__")):
                private_seen.add((alias[node.value.id], node.attr))
                if (alias[node.value.id], node.attr) not in ALLOWED_PRIVATE:
                    problems.append(f"{rel}:{node.lineno}: uses private {alias[node.value.id]}.{node.attr}")
            if isinstance(node, ast.ExceptHandler) and node.type is not None:
                caught = node.type.elts if isinstance(node.type, ast.Tuple) else [node.type]
                if any(isinstance(t, ast.Name) and t.id in IMPORT_ERRORS for t in caught):
                    problems.append(f"{rel}:{node.lineno}: catches an import error; declare the dependency instead")
        if mod != ROOT_OWNER:
            for node in import_time(tree):
                if isinstance(node, ast.Call) and (
                        (isinstance(node.func, ast.Name) and node.func.id == ROOT_RESOLVER) or
                        (isinstance(node.func, ast.Attribute) and node.func.attr == ROOT_RESOLVER)):
                    problems.append(f"{rel}:{node.lineno}: calls {ROOT_RESOLVER}() at import time; call it where the path is used")
        if mod != PACIFIC_OWNER:
            for i, text in enumerate(source.splitlines(), 1):
                if PACIFIC.search(text):
                    pacific_seen.add(mod)
                    if mod not in PACIFIC_PENDING:
                        problems.append(f"{rel}:{i}: builds the Pacific zone; use sigma/{PACIFIC_OWNER}.py")
    found_cycles = cycles(graph)
    for scc in found_cycles:
        if scc not in ALLOWED_CYCLES:
            problems.append(f"sigma/: import cycle {' <-> '.join(sorted(scc))}")
    me = Path(__file__).name
    problems += [f"{me}: ALLOWED_CYCLES entry {sorted(c)} is no longer a cycle; delete it" for c in ALLOWED_CYCLES if c not in found_cycles]
    problems += [f"{me}: ALLOWED_PRIVATE entry {m}.{n} is no longer used; delete it" for m, n in sorted(ALLOWED_PRIVATE - private_seen)]
    problems += [f"{me}: PACIFIC_PENDING entry {m} no longer builds the zone; delete it" for m in sorted(PACIFIC_PENDING - pacific_seen)]
    return problems


def main() -> int:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent)
    problems = check(root)
    for p in problems:
        print(p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
