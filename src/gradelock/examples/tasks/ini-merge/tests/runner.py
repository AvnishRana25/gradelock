"""Runs every test_* function in checks.py and writes the two files Harbor reads.

/logs/verifier/ctrf.json   one entry per check, in the report format pytest graders use
/logs/verifier/reward.txt  1 when every check passed, otherwise 0
"""

import json
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import checks  # noqa: E402

LOGS = Path("/logs/verifier")


def main() -> None:
    tests = []
    for name in sorted(name for name in vars(checks) if name.startswith("test_")):
        try:
            getattr(checks, name)()
            status = "passed"
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            status = "failed"
        tests.append({"name": f"checks.py::{name}", "status": status})
    LOGS.mkdir(parents=True, exist_ok=True)
    report = {"results": {"tool": {"name": "gradelock-example"}, "tests": tests}}
    (LOGS / "ctrf.json").write_text(json.dumps(report))
    passed = bool(tests) and all(test["status"] == "passed" for test in tests)
    (LOGS / "reward.txt").write_text("1\n" if passed else "0\n")


if __name__ == "__main__":
    main()
