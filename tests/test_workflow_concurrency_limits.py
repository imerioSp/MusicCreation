import re
import unittest
from pathlib import Path

MAX_GROUP_EXPRESSION_LENGTH = 200
FORBIDDEN_FREE_TEXT_INPUTS = (
    "inputs.prompt",
    "inputs.summary",
    "inputs.title",
    "inputs.description",
)


class TestWorkflowConcurrencyLimits(unittest.TestCase):
    def test_all_workflows_have_short_safe_concurrency_group(self):
        wf_dir = Path(".github/workflows")
        workflows = sorted(wf_dir.glob("*.yml"))
        self.assertTrue(workflows, "Nessun workflow trovato in .github/workflows")

        for wf in workflows:
            content = wf.read_text(encoding="utf-8")
            m = re.search(r"(?m)^concurrency:\s*\n\s*group:\s*([^\n]+)$", content)
            self.assertIsNotNone(m, f"Manca concurrency.group in {wf.name}")
            group_expr = m.group(1).strip()
            for forbidden in FORBIDDEN_FREE_TEXT_INPUTS:
                self.assertNotIn(
                    forbidden,
                    group_expr,
                    f"{forbidden} vietato in concurrency.group di {wf.name}",
                )
            self.assertLess(
                len(group_expr),
                MAX_GROUP_EXPRESSION_LENGTH,
                f"concurrency.group troppo lungo in {wf.name}",
            )


if __name__ == "__main__":
    unittest.main()
