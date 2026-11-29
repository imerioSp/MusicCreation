import re
import unittest
from pathlib import Path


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
            self.assertNotIn("inputs.prompt", group_expr, f"inputs.prompt vietato in concurrency.group di {wf.name}")
            self.assertNotIn("inputs.summary", group_expr, f"inputs.summary vietato in concurrency.group di {wf.name}")
            self.assertLess(len(group_expr), 120, f"concurrency.group troppo lungo in {wf.name}")


if __name__ == "__main__":
    unittest.main()
