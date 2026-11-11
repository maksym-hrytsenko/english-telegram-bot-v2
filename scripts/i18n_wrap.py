"""Developer tool: wraps user-facing Ukrainian string literals of a module in
`t(...)` (core/common/i18n.py). f-strings become str.format templates:
f"Помилок: {n}" -> t("Помилок: {n}", n=n). Skips docstrings, logger calls,
dict keys, subscripts, strings already inside t()/tr()/label(). Prints what
it changed. Usage: python -m scripts.i18n_wrap <file> [<file> ...]
"""

import ast
import keyword
import re
import sys

CYR = re.compile(r"[а-яіїєґА-ЯІЇЄҐ]")
SKIP_CALLS = {"t", "tr", "label", "debug", "info", "warning", "error", "exception", "ContentError",
              "ValueError", "AIGenerationError", "SystemExit", "pick", "log_missing"}


def _call_name(node):
    f = node.func
    return f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)


def collect(tree, source):
    parents = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    targets = []

    def skipped(node):
        p = parents.get(node)
        cur = node
        while p is not None:
            if isinstance(p, ast.Call) and _call_name(p) in SKIP_CALLS:
                return True
            if isinstance(p, ast.Dict) and cur in p.keys:
                return True
            if isinstance(p, ast.Subscript):
                return True
            if isinstance(p, ast.Compare):
                return True
            if isinstance(p, ast.JoinedStr) and cur is not node:
                return True
            cur, p = p, parents.get(p)
        return False

    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and CYR.search(node.value):
            p = parents.get(node)
            if isinstance(p, ast.Expr):  # docstring / bare string statement
                continue
            if isinstance(p, ast.JoinedStr) or isinstance(p, ast.FormattedValue):
                continue
            if skipped(node):
                continue
            targets.append(node)
        elif isinstance(node, ast.JoinedStr):
            literal = "".join(v.value for v in node.values if isinstance(v, ast.Constant))
            if CYR.search(literal) and not skipped(node) and not isinstance(parents.get(node), ast.Expr):
                targets.append(node)
    return targets


def _name_for(expr_src, used):
    simple = re.fullmatch(r"[A-Za-z_][\w.]*", expr_src.strip())
    base = expr_src.strip().split(".")[-1] if simple else "v"
    if not base.isidentifier() or keyword.iskeyword(base):
        base = "v"
    name, i = base, 2
    while name in used and used[name] != expr_src:
        name, i = f"{base}{i}", i + 1
    used[name] = expr_src
    return name


def render(node, source):
    if isinstance(node, ast.Constant):
        return f"t({node.value!r})"
    parts, kwargs, used = [], [], {}
    for v in node.values:
        if isinstance(v, ast.Constant):
            parts.append(v.value.replace("{", "{{").replace("}", "}}"))
        else:
            expr = ast.get_source_segment(source, v.value)
            name = _name_for(expr, used)
            conv = "" if v.conversion == -1 else "!" + chr(v.conversion)
            spec = ""
            if v.format_spec is not None:
                spec = ":" + "".join(c.value for c in v.format_spec.values if isinstance(c, ast.Constant))
            parts.append("{" + name + conv + spec + "}")
            if (name, expr) not in kwargs:
                kwargs.append((name, expr))
    template = "".join(parts)
    args = ", ".join(f"{n}={e}" for n, e in kwargs)
    return f"t({template!r}{', ' + args if args else ''})"


def wrap_file(path):
    source = open(path, encoding="utf-8").read()
    tree = ast.parse(source)
    nodes = collect(tree, source)
    lines = source.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))

    def pos(lineno, col):
        return offsets[lineno - 1] + len(lines[lineno - 1].encode("utf-8")[:col].decode("utf-8"))

    edits = []
    for node in nodes:
        start = pos(node.lineno, node.col_offset)
        end = pos(node.end_lineno, node.end_col_offset)
        edits.append((start, end, render(node, source)))
    edits.sort(reverse=True)
    # drop nested edits (keep outermost)
    kept, last_start = [], None
    for e in sorted(edits, key=lambda e: (e[0], -e[1])):
        if kept and e[0] < kept[-1][1]:
            continue
        kept.append(e)
    for start, end, text in sorted(kept, reverse=True):
        source = source[:start] + text + source[end:]
    if kept and "from core.common.i18n import t" not in source:
        tree = ast.parse(source)
        first_import = next(n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom)))
        line_start = offsets_for(source)[first_import.lineno - 1]
        source = source[:line_start] + "from core.common.i18n import t\n" + source[line_start:]
    ast.parse(source)
    open(path, "w", encoding="utf-8").write(source)
    print(f"{path}: {len(kept)} strings")


def offsets_for(source):
    out = [0]
    for line in source.splitlines(keepends=True):
        out.append(out[-1] + len(line))
    return out


if __name__ == "__main__":
    for p in sys.argv[1:]:
        wrap_file(p)
