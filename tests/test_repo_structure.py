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


class TestWorkflowPythonSetupConsistency(unittest.TestCase):
    """Guardia per l'opzione B: setup Python esplicito e allineato nei workflow.

    I blocchi restano duplicati di proposito (diff leggibili, zero indirezioni),
    ma versione dell'action e della runtime Python non devono divergere.
    """

    def _workflows_with_setup_python(self):
        for wf in sorted(WORKFLOWS_DIR.glob("*.yml")):
            content = wf.read_text(encoding="utf-8")
            if "actions/setup-python@" in content:
                yield wf, content

    def test_setup_python_is_explicit_in_every_workflow(self):
        found = False
        for wf, content in self._workflows_with_setup_python():
            found = True
            with self.subTest(workflow=wf.name):
                self.assertNotRegex(
                    content,
                    r"uses:\s*\./\.github/actions/",
                    f"{wf.name} deve mantenere il setup Python esplicito (opzione B)",
                )
        self.assertTrue(found, "Nessun workflow usa actions/setup-python")

    def test_setup_python_action_version_is_consistent(self):
        refs = {}
        for wf, content in self._workflows_with_setup_python():
            versions = re.findall(r"actions/setup-python@([^\s#]+)", content)
            with self.subTest(workflow=wf.name):
                self.assertEqual(
                    len(versions),
                    1,
                    f"{wf.name} deve avere un solo step actions/setup-python",
                )
            refs[wf.name] = versions[0]

        distinct = set(refs.values())
        self.assertEqual(
            len(distinct),
            1,
            f"Versioni actions/setup-python divergenti tra i workflow: {sorted(distinct)}",
        )
        version = distinct.pop()
        self.assertRegex(version, r"^v\d+$", f"Riferimento setup-python non valido: {version}")
        self.assertGreaterEqual(
            int(version[1:]),
            7,
            f"actions/setup-python troppo vecchio: {version}",
        )

    def test_python_version_is_consistent(self):
        versions = {}
        for wf, content in self._workflows_with_setup_python():
            match = re.search(r"python-version:\s*[\"']?([^\"'\s]+)", content)
            with self.subTest(workflow=wf.name):
                self.assertIsNotNone(match, f"Manca python-version in {wf.name}")
            versions[wf.name] = match.group(1)

        distinct = set(versions.values())
        self.assertEqual(
            len(distinct),
            1,
            f"Versioni Python divergenti tra i workflow: {sorted(distinct)}",
        )
        self.assertEqual(distinct.pop(), "3.12")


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


if __name__ == "__main__":
    unittest.main()
