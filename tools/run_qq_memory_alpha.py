"""Run the QQ memory preview with synthetic conversations and temporary SQLite databases."""

from pathlib import Path
import subprocess
import sys
import tempfile


CASES = (
    "tests/test_qq_character_projects.py::test_a_concrete_counterexample_can_change_a_completed_project_in_chat[plain]",
    "tests/test_qq_character_projects.py::test_a_concrete_counterexample_can_change_a_completed_project_in_chat[bare_disagreement]",
    "tests/test_qq_character_projects.py::test_a_first_conclusion_can_use_one_subscription_slot_to_check_itself[withdraw_prior_reading]",
    "tests/test_qq_backup_center.py::test_cold_restore_preserves_only_the_independently_supported_project_conclusion[reading]",
    "tests/test_qq_backup_center.py::test_cold_restore_preserves_only_the_independently_supported_project_conclusion[legacy]",
    "tests/test_qq_backup_center.py::test_cold_restore_preserves_only_the_independently_supported_project_conclusion[origin]",
)


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="qq-memory-") as temporary:
        result = subprocess.run(
            [
                sys.executable, "-B", "-m", "pytest", *CASES,
                "-q", "--tb=short", "-p", "no:cacheprovider",
                "--basetemp", str(Path(temporary) / "db"),
            ],
            cwd=root,
            check=False,
        )
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
