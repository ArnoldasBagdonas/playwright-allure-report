"""Keep the documented user journeys and the numbered evidence in sync."""
import ast
from pathlib import Path
import re

import pytest

from scripts.harness.bench import scenario_text

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("document", [*sorted((ROOT / "docs").glob("test_*.md")),
                                      ROOT / "docs/examples/test_missed_dns_confirmation.md"], ids=lambda path: path.stem)
def test_documented_actions_have_an_outcome_and_three_numbered_screenshots(document):
    test_file = ROOT / "dut_tests" / document.relative_to(ROOT / "docs").with_suffix(".py")
    scenario = scenario_text(test_file)
    tree = ast.parse(test_file.read_text())
    actions = [node for node in ast.walk(tree) if isinstance(node, ast.With)
               and ast.unparse(node.items[0].context_expr).startswith("step(")]
    actions.sort(key=lambda node: node.lineno)
    expected = re.findall(r"^(\d+\. [^\n]+)\.\n   \*\*Expected\.\*\* ([^\n]+)", scenario, re.M)

    assert len(actions) == len(expected)
    assert len(actions) >= 1
    for index, (action, (description, outcome)) in enumerate(zip(actions, expected), start=1):
        assert action.items[0].context_expr.keywords[0].arg == "expected"
        assert action.items[0].context_expr.keywords[0].value.value.strip()
        assert outcome
        captures = sorted(
            (call for call in ast.walk(action) if isinstance(call, ast.Call)
             and ast.unparse(call.func) == "webui.observer.capture_full_page"), key=lambda call: call.lineno)
        assert len(captures) >= 3, description
        for position, call in enumerate(captures, start=1):
            assert call.args[0].value == f"{index}.{position}", description
