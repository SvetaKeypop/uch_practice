"""Run the Python and Java FIFO cores on identical prepared inputs."""

import argparse
import hashlib
import json
import sys
from pathlib import Path
from time import perf_counter_ns


ROOT = Path(__file__).resolve().parents[1]
SEED = 20261128
WARMUP_BATCHES = 24
SAMPLES = 11
ROUNDS = 3
JAVA_OPTIONS = ("-Xms32m", "-Xmx512m")
GSON_SHA256 = "dd0ce1b55a3ed2080cb70f9c655850cda86c206862310009dcb5e5c95265a5e0"


def result_digest(lines):
    digest = hashlib.sha256()
    for line in lines:
        digest.update(f"{line['lot_id']},{line['cell_id']},{line['quantity_units']}\n".encode("ascii"))
    return digest.hexdigest()


def worker_marker(phase, **data):
    print(json.dumps({"phase": phase, **data}), flush=True)
    if not sys.stdin.readline():
        raise RuntimeError("Benchmark driver disconnected")


def run_python_worker(path, batch):
    from os import getpid

    from algorithms.fifo import _plan_stock, _valid_stock_row

    worker_marker("runtime_ready", pid=getpid())
    started = perf_counter_ns()
    case = json.loads(path.read_text(encoding="utf-8"))
    stock, request = case["stock"], case["request"]
    if not all(map(_valid_stock_row, stock)):
        raise ValueError("Invalid benchmark stock")
    worker_marker("input_ready", prepare_ns=perf_counter_ns() - started)

    plan = None
    for _ in range(WARMUP_BATCHES * batch):
        plan = _plan_stock(stock, request)
    durations = []
    for _ in range(SAMPLES):
        started = perf_counter_ns()
        for _ in range(batch):
            plan = _plan_stock(stock, request)
        durations.append(perf_counter_ns() - started)
    worker_marker("selection_done", sample_batch_ns=durations)
    if plan["status"] != "ok":
        raise ValueError(f"Unexpected benchmark result: {plan['status']}")
    print(json.dumps({"phase": "result", "lines": len(plan["lines"]), "sha256": result_digest(plan["lines"])}), flush=True)


def numeric_workloads():
    from datetime import datetime, timedelta
    from random import Random

    suite = json.loads((ROOT / "fixtures/fifo-cases.json").read_text(encoding="utf-8"))["cases"]
    example = next(case for case in suite if case["case_id"] == "earliest_allowed_lot_split_cells")
    yield "demo_r01", 2000, example["input"], example["expected"]["lines"]

    start = datetime(2026, 11, 26, 5)
    scopes = [(1, 101, "F-10"), (2, 201, "F-10"), (1, 102, "F-10"), (1, 101, "F-20")]
    for size, batch in ((256, 80), (4096, 8), (65536, 1)):
        rng = Random(SEED)
        stock = []
        for index in range(size):
            depositor, contract, sku = scopes[index % len(scopes)]
            received = start + timedelta(seconds=rng.randrange(4096))
            stock.append({"depositor_id": depositor, "contract_id": contract, "sku": sku, "lot_id": index + 1,
                          "cell_id": index % 153 + 1, "received_at": received.isoformat(timespec="seconds") + "Z",
                          "quantity_units": 3})
        candidates = sorted(stock[::4], key=lambda row: (row["received_at"], row["lot_id"], row["cell_id"]))
        full_rows = len(candidates) // 2
        expected = [{"lot_id": row["lot_id"], "cell_id": row["cell_id"], "quantity_units": 3 if i < full_rows else 1}
                    for i, row in enumerate(candidates[:full_rows + 1])]
        request = {"depositor_id": 1, "contract_id": 101, "sku": "F-10", "quantity_units": 3 * full_rows + 1}
        yield f"rows_{size}", batch, {"stock": stock, "request": request}, expected


def working_set_reader():
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class ProcessCounters(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("page_fault_count", wintypes.DWORD)] + [
            (field, ctypes.c_size_t) for field in (
                "peak_working_set", "working_set", "peak_paged_pool", "paged_pool", "peak_nonpaged_pool",
                "nonpaged_pool", "pagefile_usage", "peak_pagefile_usage",
            )
        ]

    get_memory = ctypes.WinDLL("kernel32", use_last_error=True).K32GetProcessMemoryInfo
    get_memory.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessCounters), wintypes.DWORD]
    get_memory.restype = wintypes.BOOL

    def read(process):
        counters = ProcessCounters()
        counters.size = ctypes.sizeof(counters)
        # The driver owns the process handle returned by Windows when it starts the child.
        if not get_memory(int(process._handle), ctypes.byref(counters), counters.size):
            raise ctypes.WinError(ctypes.get_last_error())
        return {"rss_bytes": counters.working_set, "peak_rss_bytes": counters.peak_working_set}

    return read


def run_trial(command, memory_reader):
    import subprocess

    started = perf_counter_ns()
    with subprocess.Popen(command, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          encoding="utf-8") as process:
        try:
            events = {}
            for phase in ("runtime_ready", "input_ready", "selection_done", "result"):
                line = process.stdout.readline()
                if not line:
                    raise RuntimeError(f"Benchmark child stopped before {phase}: {command[0]}")
                event = json.loads(line)
                if event.pop("phase") != phase:
                    raise RuntimeError(f"Unexpected benchmark child protocol at {phase}")
                if phase == "runtime_ready":
                    if event["pid"] != process.pid:
                        raise RuntimeError(f"The measured process is a launcher for {command[0]}")
                    event["launch_to_ready_ns"] = perf_counter_ns() - started
                if phase != "result":
                    if memory_reader is not None:
                        event.update(memory_reader(process))
                    process.stdin.write("\n")
                    process.stdin.flush()
                events[phase] = event
            process.wait(timeout=10)
            if process.returncode:
                raise RuntimeError(f"Benchmark child returned code {process.returncode}")
            return events
        finally:
            if process.poll() is None:
                process.kill()


def environment(java):
    import os
    import platform
    import subprocess
    from datetime import UTC, datetime

    processor = platform.processor()
    if sys.platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
                processor = winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
        except OSError:
            pass
    version = subprocess.run([java, "-version"], capture_output=True, text=True, check=True)
    return {"measured_at_utc": datetime.now(UTC).isoformat(timespec="seconds"), "os": platform.platform(),
            "cpu": processor, "logical_cpu_count": os.cpu_count(), "python": platform.python_version(),
            "java": version.stderr.splitlines() or version.stdout.splitlines(), "java_options": JAVA_OPTIONS,
            "java_option_environment": {key: os.environ[key] for key in ("JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "JDK_JAVA_OPTIONS")
                                        if key in os.environ}}


def benchmark(args):
    import os
    import subprocess
    from statistics import median, quantiles
    from tempfile import TemporaryDirectory

    gson_path = args.gson.resolve(strict=True)
    if hashlib.sha256(gson_path.read_bytes()).hexdigest() != GSON_SHA256:
        raise ValueError("Expected the verified Gson 2.13.2 JAR")
    memory_reader = working_set_reader()
    result = {"environment": environment(args.java), "generator_seed": SEED, "rounds": ROUNDS,
              "samples_per_round": SAMPLES, "warmup_batches": WARMUP_BATCHES,
              "memory_method": "Windows process working set and lifetime peak" if memory_reader else None, "workloads": []}
    # On Windows the Python executable in a venv may only launch the real worker.
    python = sys._base_executable if sys.platform == "win32" else sys.executable
    result["environment"]["python_launch"] = "base interpreter" if sys.platform == "win32" else "current interpreter"
    with TemporaryDirectory(prefix="warehouse-fifo-benchmark-") as temporary:
        directory = Path(temporary)
        classes = directory / "classes"
        classes.mkdir()
        sources = sorted((ROOT / "java/src").rglob("*.java")) + sorted((ROOT / "benchmarks/java").rglob("*.java"))
        subprocess.run([args.javac, "-encoding", "UTF-8", "-cp", str(gson_path), "-d", str(classes),
                        *map(str, sources)], cwd=ROOT, check=True)
        classpath = os.pathsep.join((str(classes), str(gson_path)))
        for case_id, batch, inputs, expected in numeric_workloads():
            data_file = directory / f"{case_id}.json"
            data = json.dumps(inputs, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
            data_file.write_bytes(data)
            expected_result = {"lines": len(expected), "sha256": result_digest(expected)}
            request = inputs["request"]
            size = len(inputs["stock"])
            suitable = sum((row["depositor_id"], row["contract_id"], row["sku"]) ==
                           (request["depositor_id"], request["contract_id"], request["sku"]) for row in inputs["stock"])
            commands = {
                "Python": [python, "-m", "benchmarks.fifo_benchmark", "--worker", str(data_file), str(batch)],
                "Java": [args.java, *JAVA_OPTIONS, "-cp", classpath, "warehouse.fifo.FifoBenchmark", str(data_file),
                         str(batch), str(WARMUP_BATCHES), str(SAMPLES)],
            }
            measurements = {language: [] for language in commands}
            for round_number in range(ROUNDS):
                sequence = ("Python", "Java") if round_number % 2 == 0 else ("Java", "Python")
                for language in sequence:
                    trial = run_trial(commands[language], memory_reader)
                    if trial["result"] != expected_result:
                        raise RuntimeError(f"{language} produced a different result on {case_id}")
                    measurements[language].append({"round": round_number + 1, **trial})
            summary = {}
            for language, trials in measurements.items():
                samples = [duration / batch for trial in trials for duration in trial["selection_done"]["sample_batch_ns"]]
                q1, _, q3 = quantiles(samples, n=4, method="inclusive")
                summary[language] = {"median_ns": median(samples), "q1_ns": q1, "q3_ns": q3,
                                     "min_ns": min(samples), "max_ns": max(samples)}
                if memory_reader:
                    summary[language].update({
                        "median_runtime_rss_bytes": median(trial["runtime_ready"]["rss_bytes"] for trial in trials),
                        "median_input_rss_bytes": median(trial["input_ready"]["rss_bytes"] for trial in trials),
                        "median_peak_rss_bytes": median(trial["selection_done"]["peak_rss_bytes"] for trial in trials),
                    })
            result["workloads"].append({"case": case_id, "rows": size, "suitable_rows": suitable, "batch_calls": batch,
                                        "requested_units": request["quantity_units"], "input_sha256": hashlib.sha256(data).hexdigest(),
                                        "expected_result": expected_result, "summary": summary, "trials": measurements})
            print(f"{case_id}: {size} rows, {suitable} eligible, verified {ROUNDS} Python and {ROUNDS} Java runs", flush=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", nargs=2, metavar=("FILE", "CALLS"), help=argparse.SUPPRESS)
    parser.add_argument("--java")
    parser.add_argument("--javac")
    parser.add_argument("--gson", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.worker:
        run_python_worker(Path(args.worker[0]), int(args.worker[1]))
        return
    if not all((args.java, args.javac, args.gson, args.output)):
        parser.error("--java, --javac, --gson and --output are required")
    benchmark(args)


if __name__ == "__main__":
    main()
