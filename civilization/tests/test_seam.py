import ast
from pathlib import Path

CIV_ROOT = Path(__file__).parent.parent


def test_no_backend_imports_anywhere_in_civ():
    """Parse each module's AST and flag any real import of `backend`. AST-based so a
    docstring/comment mentioning 'import backend' (e.g. config.py's seam note) is not a
    false positive — only actual import statements count."""
    offenders = []
    for py in CIV_ROOT.rglob("*.py"):
        tree = ast.parse(py.read_text(), filename=str(py))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                if any(
                    n.name == "backend" or n.name.startswith("backend.")
                    for n in node.names
                ):
                    offenders.append(str(py.relative_to(CIV_ROOT)))
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if mod == "backend" or mod.startswith("backend."):
                    offenders.append(str(py.relative_to(CIV_ROOT)))
    assert offenders == [], f"civ must not import backend: {offenders}"
