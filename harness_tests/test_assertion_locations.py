"""Keep behavioral verdicts in top-level pytest test bodies, including new helpers."""
import ast
from pathlib import Path


def test_helpers_do_not_assert_test_outcomes():
    repository = Path(__file__).resolve().parents[1]
    sources = [repository / "conftest.py", *(repository / "harness").glob("*.py"),
               *(repository / "router_tests").rglob("*.py"), *(repository / "harness_tests").glob("*.py")]
    helper_assertions = []
    for path in sources:
        tree = ast.parse(path.read_text())
        parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = ast.unparse(node.func)
                method = name.split(".")[-1]
                if (name not in ("expect", "pytest.fail", "pytest.raises", "pytest.warns", "AssertionError")
                        and method != "fail" and not method.startswith("assert")):
                    continue
            elif not isinstance(node, ast.Assert):
                continue
            parent = parents.get(node)
            while parent and not isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)):
                parent = parents.get(parent)
            if (path.relative_to(repository).parts[0] in {"router_tests", "harness_tests"}) and parent:
                if isinstance(parents.get(parent), (ast.Module, ast.ClassDef)) and parent.name.startswith("test_"):
                    continue
            helper_assertions.append(f"{path.relative_to(repository)}:{node.lineno}")

    assert helper_assertions == [], "Move behavioral assertions into test routines"
