import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_setup():
    spec = importlib.util.spec_from_file_location("iqbot_setup", ROOT / "setup.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SetupTests(unittest.TestCase):
    def test_setup_file_exists_at_root(self):
        self.assertTrue((ROOT / "setup.py").exists())

    def test_verify_imports_cover_requirements(self):
        setup = load_setup()
        requirements = (ROOT / "requirements.txt").read_text().lower()
        for pip_name in setup.VERIFY_IMPORTS.values():
            self.assertIn(pip_name, requirements)

    def test_dry_run_changes_nothing_and_succeeds(self):
        result = subprocess.run(
            [sys.executable, "setup.py", "--dry-run"],
            cwd=ROOT, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Dry-run finished", result.stdout)


if __name__ == "__main__":
    unittest.main()
