"""Static scan: the metrics path imports only the standard library, so the action needs no installed dependency."""

import ast
import sys
from pathlib import Path

import pytest

import repo_stats

PACKAGE_DIR = Path(repo_stats.__file__).parent
SCANNED = [PACKAGE_DIR / "__init__.py", *sorted((PACKAGE_DIR / "metrics").glob("*.py"))]


def _allowed(module: str) -> bool:
    """Tell whether an absolute module name may be imported on the metrics path."""
    if module.split(".")[0] in sys.stdlib_module_names:
        return True
    return (
        module == "repo_stats.__about__" or module == "repo_stats.metrics" or module.startswith("repo_stats.metrics.")
    )


def scan_source(source: str, *, init_module: bool = False) -> list[str]:
    """Return the violations of one module: any import (at any depth) outside the allowlist, dynamic imports, print."""
    violations = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            violations += [f"import {a.name}" for a in node.names if not _allowed(a.name)]
        elif isinstance(node, ast.ImportFrom):
            if node.level or not node.module or not _allowed(node.module):
                violations.append(f"from {'.' * node.level}{node.module} import ...")
        elif isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if name in {"import_module", "__import__"}:
                violations.append(f"dynamic import {name}()")
            if init_module and name == "print":
                violations.append("print() in __init__")
    return violations


@pytest.mark.parametrize("path", SCANNED, ids=lambda p: p.name)
def test_metrics_path_imports_only_stdlib_and_itself(path: Path) -> None:
    assert (
        scan_source(
            path.read_text(encoding="utf-8"), init_module=path.name == "__init__.py" and path.parent == PACKAGE_DIR
        )
        == []
    )


@pytest.mark.parametrize(
    "source",
    [
        "from repo_stats import host",
        "import pandas",
        "import pandas as pd",
        "def f():\n    import numpy",
        "try:\n    import matplotlib\nexcept ImportError:\n    pass",
        "from . import sibling",
        "from repo_stats.cli import analyze",
        "import importlib\nimportlib.import_module('pandas')",
        "__import__('pandas')",
    ],
)
def test_scan_flags_forbidden_imports(source: str) -> None:
    assert scan_source(source)


def test_scan_flags_print_in_init_and_accepts_allowed_forms() -> None:
    assert scan_source("print('x')", init_module=True)
    assert not scan_source("print('x')")
    assert not scan_source(
        "import json\nfrom repo_stats.__about__ import *\nfrom repo_stats.metrics.state import State"
    )
