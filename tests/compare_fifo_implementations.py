"""Compare ordered results from both FIFO implementations and the manual oracle."""

import argparse
import json
import subprocess
from pathlib import Path

from algorithms.fifo import plan_fifo
from algorithms.run_fifo_cases import FIXTURE_PATH


def comparable_json(result):
    # Keep array order and distinguish numbers, booleans and strings.
    return json.dumps(result, sort_keys=True, separators=(",", ":"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("java", help="Java executable")
    parser.add_argument("classpath", help="Compiled classes and the Gson jar")
    parser.add_argument("--fixtures", type=Path, default=FIXTURE_PATH)
    args = parser.parse_args()

    cases = json.loads(args.fixtures.read_text(encoding="utf-8"))["cases"]
    run = subprocess.run(
        [args.java, "-cp", args.classpath, "warehouse.fifo.FifoCli", str(args.fixtures)],
        capture_output=True,
        encoding="utf-8",
    )
    if run.returncode:
        parser.exit(run.returncode, run.stderr)

    java_responses = [json.loads(line) for line in run.stdout.splitlines()]
    case_ids = [case["case_id"] for case in cases]
    if [response["case_id"] for response in java_responses] != case_ids:
        parser.exit(1, "Java returned a different sequence of case IDs.\n")

    passed = 0
    for case, response in zip(cases, java_responses, strict=True):
        expected = comparable_json(case["expected"])
        python_result = comparable_json(plan_fifo(**case["input"]))
        java_result = comparable_json(response["result"])
        if expected == python_result == java_result:
            passed += 1
            print(f"PASS {case['case_id']} {expected}")
        else:
            print(f"FAIL {case['case_id']}")
            print(f"  expected {expected}")
            print(f"  Python   {python_result}")
            print(f"  Java     {java_result}")
    print(f"{passed}/{len(cases)} matched in Python, Java and expected")
    return 0 if passed == len(cases) else 1


if __name__ == "__main__":
    raise SystemExit(main())
