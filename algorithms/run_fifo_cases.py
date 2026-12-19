"""Compare the Python planner with the shared JSON reference cases."""

import json
from pathlib import Path

from .fifo import plan_fifo


FIXTURE_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "fifo-cases.json"


def main():
    cases = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))["cases"]
    passed = 0
    for case in cases:
        expected = case["expected"]
        actual = plan_fifo(**case["input"])
        matches = actual == expected
        passed += matches
        print(f"{'PASS' if matches else 'FAIL'} {case['case_id']}")
        print(f"  expected {json.dumps(expected, ensure_ascii=False)}")
        print(f"  actual   {json.dumps(actual, ensure_ascii=False)}")
    print(f"{passed}/{len(cases)} passed")
    return 0 if passed == len(cases) else 1


if __name__ == "__main__":
    raise SystemExit(main())
