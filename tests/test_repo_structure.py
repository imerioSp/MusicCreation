import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

REMOVED_PLACEHOLDERS = (
    "Commento",
    "Copertina",
    "Miniatura",
    "Monetizzazione",
)

WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"

MAX_GROUP_EXPRESSION_LENGTH = 200
FORBIDDEN_FREE_TEXT_INPUTS = (
    "inputs.prompt",
    "inputs.summary",
    "inputs.title",
    "inputs.description",
)

MIN_ACTION_MAJOR = {
    "actions/checkout": 7,
    "actions/setup-python": 5,
}


def _indent(line):
    return len(line) - len(line.lstrip(" "))


def _workflow_dispatch_block(text):
    """Restituisce le righe del blocco workflow_dispatch (senza l'header)."""
    lines = text.splitlines()
    for idx, line in enumerate(lines):
        match = re.match(r"^(\s*)workflow_dispatch:\s*$", line)
        if not match:
            continue
        base_indent = len(match.group(1))
        block = []
        for child in lines[idx + 1:]:
            if not child.strip() or child.lstrip().startswith("#"):
                block.append(child)
                continue
            if _indent(child) <= base_indent:
                break
            block.append(child)
        return block
    return None


def _direct_child_keys(block):
    meaningful = [ln for ln in block if ln.strip() and not ln.lstrip().startswith("#")]
    if not meaningful:
        return []
    child_indent = min(_indent(ln) for ln in meaningful)
    keys = []
    for line in meaningful:
        if _indent(line) != child_indent:
            continue
        match = re.match(r"^\s*([A-Za-z0-9_-]+):", line)
        if match:
            keys.append(match.group(1))
    return keys


class TestRootPlaceholdersRemoved(unittest.TestCase):
    def test_empty_placeholder_files_are_not_reintroduced(self):
        for name in REMOVED_PLACEHOLDERS:
            with self.subTest(placeholder=name):
                self.assertFalse(
                    (REPO_ROOT / name).exists(),
                    f"Il placeholder vuoto '{name}' non deve tornare nella radice del repo",
                )


class TestWorkflowDispatchStructure(unittest.TestCase):
    def test_workflow_dispatch_has_no_duplicate_child_keys(self):
        workflows = sorted(WORKFLOWS_DIR.glob("*.yml"))
        self.assertGreater(len(workflows), 0)
        for wf in workflows:
            block = _workflow_dispatch_block(wf.read_text(encoding="utf-8"))
            if block is None:
                continue
            keys = _direct_child_keys(block)
            duplicates = sorted({key for key in keys if keys.count(key) > 1})
            with self.subTest(workflow=wf.name):
                self.assertEqual(
                    duplicates,
                    [],
                    f"Chiavi duplicate nel blocco workflow_dispatch di {wf.name}: {duplicates}",
                )


class TestWorkflowConcurrencyLimits(unittest.TestCase):
    def test_all_workflows_have_short_safe_concurrency_group(self):
        workflows = sorted(WORKFLOWS_DIR.glob("*.yml"))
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


class TestWorkflowActionVersions(unittest.TestCase):
    def test_actions_are_not_downgraded_below_minimum_major(self):
        workflows = sorted(WORKFLOWS_DIR.glob("*.yml"))
        self.assertTrue(workflows, "Nessun workflow trovato in .github/workflows")

        seen = {action: 0 for action in MIN_ACTION_MAJOR}
        for wf in workflows:
            content = wf.read_text(encoding="utf-8")
            for action, minimum in MIN_ACTION_MAJOR.items():
                pattern = rf"{re.escape(action)}@v(\d+)"
                for major in re.findall(pattern, content):
                    seen[action] += 1
                    with self.subTest(workflow=wf.name, action=action):
                        self.assertGreaterEqual(
                            int(major),
                            minimum,
                            f"{action}@v{major} in {wf.name} sotto la versione "
                            f"minima supportata v{minimum}",
                        )
        for action, count in seen.items():
            with self.subTest(action=action):
                self.assertGreater(
                    count,
                    0,
                    f"Nessun uso di {action} trovato nei workflow",
                )


if __name__ == "__main__":
    unittest.main()
