"""
Extract a compact symbol index from Python source files.
Returns class/function signatures with optional one-line docstrings.
Used to represent large files in LLM context without full source.
"""

import ast
from pathlib import Path


def build_symbol_index(text: str, rel_path: str) -> str:
    """Return a compact symbol listing for *text* (a Python source file)."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return f"### {rel_path}\n(syntax error — cannot index)\n"

    lines = [f"### {rel_path} [symbol index]"]
    for node in ast.walk(tree):
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            sig  = _format_sig(node)
            doc  = _first_docstring(node)
            entry = f"  {sig}"
            if doc:
                entry += f"  # {doc}"
            lines.append(entry)

    lines.append("")
    return "\n".join(lines)


def build_symbol_index_for_file(path: Path, root: Path) -> str:
    rel = path.relative_to(root).as_posix()
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return f"### {rel}\n(unreadable)\n"
    return build_symbol_index(text, rel)


# ── Helpers ────────────────────────────────────────────────────────────────

def _format_sig(node: ast.AST) -> str:
    if isinstance(node, ast.ClassDef):
        bases = ", ".join(ast.unparse(b) for b in node.bases) if node.bases else ""
        return f"class {node.name}({bases}):" if bases else f"class {node.name}:"

    # FunctionDef / AsyncFunctionDef
    prefix = "async def " if isinstance(node, ast.AsyncFunctionDef) else "def "
    try:
        args_str = ast.unparse(node.args)
    except Exception:
        args_str = "..."
    ret = ""
    if node.returns:
        try:
            ret = f" -> {ast.unparse(node.returns)}"
        except Exception:
            pass
    return f"{prefix}{node.name}({args_str}){ret}:"


def _first_docstring(node: ast.AST) -> str:
    try:
        body = node.body  # type: ignore[attr-defined]
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
            doc = str(body[0].value.value).strip().splitlines()[0]
            return doc[:80]
    except Exception:
        pass
    return ""
