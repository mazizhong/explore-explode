"""Analyze historical proxies or matched 64 KiB device measurements."""

import argparse
import csv
import json
from math import ceil
from pathlib import Path
import re
from statistics import linear_regression, median

MODES = ("empty", "g2s", "transpose", "both")
EVENTS = ("io0_inst_cycles", "io1_inst_cycles", "mv_inst_cycles", "read_bytes", "write_bytes")
PREDICTION = {"g2s": 1313.0, "transpose": 609.0, "both": 1922.0}


def read_csv(path):
    with Path(path).open(newline="") as file:
        return list(csv.DictReader(file))


def historical(runs_root):
    plans = {
        "gdram_to_nram": ("trans-latency", (16384, 32768, 131072, 262144)),
        "nram_to_nram_transpose": ("mv-trans-latency", (8192, 16384, 32768, 131072, 262144)),
    }
    report = {}
    for route, (experiment, fit_sizes) in plans.items():
        directory = runs_root / experiment / "runs/2026-12-02-mlu692"
        for path in sorted(directory.glob("timing*.csv")):
            pairs = {}
            for row in read_csv(path):
                key = (int(row["bytes"]), row["sample"])
                pairs.setdefault(key, {})[row["mode"]] = (
                    1000 * float(row["elapsed_us"]) / int(row["repeats"])
                )
            sizes = {}
            for (size, _), pair in pairs.items():
                sizes.setdefault(size, []).append(pair["copy"] - pair["empty"])
            observed = {size: median(values) for size, values in sizes.items()}
            fit = linear_regression(fit_sizes, [observed[size] for size in fit_sizes])
            prediction = fit.intercept + fit.slope * 65536
            report[f"{route}/{path.name}"] = {
                "64k_observed_ns": observed[65536],
                "64k_held_out_prediction_ns": round(prediction, 2),
                "prediction_minus_observed_pct": round(100 * (prediction / observed[65536] - 1), 2),
            }
    return report


def matched(rows, metric):
    samples = {}
    for row in rows:
        if row["nram_ok"] != "1" or row["sram_ok"] != "1":
            raise ValueError(f"failed witness: {row}")
        if int(row["sample"]) >= 0:
            repeats = int(row["repeats"])
            group = samples.setdefault((row["sample"], repeats), {})
            if repeats <= 0 or row["mode"] in group:
                raise ValueError(f"invalid or duplicate measurement: {row}")
            group[row["mode"]] = row[metric]
    if not samples or any(set(sample) != set(MODES) for sample in samples.values()):
        raise ValueError("incomplete matched samples")
    deltas = {mode: [] for mode in MODES[1:]}
    residuals = []
    for (_, repeats), group in samples.items():
        for mode in deltas:
            deltas[mode].append((group[mode] - group["empty"]) / repeats)
        residuals.append((group["both"] - group["g2s"] - group["transpose"] + group["empty"]) / repeats)
    return {"samples": len(samples), "medians": {mode: median(values) for mode, values in deltas.items()},
            "interaction_median": median(residuals),
            "interaction_range": [min(residuals), max(residuals)]}


def timing(path):
    rows = read_csv(path)
    for row in rows:
        row["ns"] = 1000 * float(row["elapsed_us"])
    report = matched(rows, "ns")
    measured = report["medians"]
    isolated_sum = measured["g2s"] + measured["transpose"]
    report["interaction_pct"] = 100 * report["interaction_median"] / isolated_sum if isolated_sum > 0 else None
    report["observed_minus_prior_pct"] = {
        mode: 100 * (measured[mode] / PREDICTION[mode] - 1) for mode in PREDICTION
    }
    return report


def size_sweep(directory):
    """Compare initial and revised predictions with the per-size paired medians."""
    def transpose_medians(name):
        groups = {}
        for row in read_csv(directory / (name + ".csv")):
            row["ns"] = int(row["elapsed_us"]) * 1000
            groups.setdefault(int(row["source_kib"]), []).append(row)
        return {k: matched(rows, "ns")["medians"]["transpose"] for k, rows in groups.items()}

    train = transpose_medians("train")
    sizes = sorted(train)
    line = linear_regression(sizes, [train[k] for k in sizes])
    aligned = [k for k in sizes if k % 16 == 0]
    base = linear_regression(aligned, [train[k] for k in aligned])
    results = []
    for name in ("validation-a", "validation-b", "extension-a", "extension-b"):
        for kib, observed in sorted(transpose_medians(name).items()):
            linear = line.intercept + line.slope * kib
            step = train[8] if kib == 8 else base.intercept + base.slope * 16 * ceil(kib / 16)
            results.append({
                "session": name, "source_kib": kib, "seen_in_training": kib in train,
                "measured_ns": observed, "linear_ns": linear, "step_ns": step,
                "linear_error_pct": 100 * (linear - observed) / observed,
                "step_error_pct": 100 * (step - observed) / observed,
            })
    return {
        "train_kib": sizes,
        "linear": {"intercept_ns": line.intercept, "ns_per_kib": line.slope},
        "step": {"at_8_kib_ns": train[8], "intercept_ns": base.intercept,
                 "ns_per_16kib_step": base.slope * 16},
        "comparisons": results,
    }


def counters(stdout, csv_path):
    with Path(stdout).open(newline="") as file:
        # cnperf writes its own banner and diagnostics to the launch log.
        launches = (line for line in file if line.startswith("repeats,sample,")
                    or re.match(r"^\d+,-?\d+,(empty|g2s|transpose|both),", line))
        rows = list(csv.DictReader(launches))
    kernels = [row for row in read_csv(csv_path) if "measure<" in row["Kernel Name"]]
    if not kernels or len(rows) != len(kernels):
        raise ValueError("PMU kernel count does not match launch log; inspect replay or filtering")
    # Template enum values follow the declaration order in bench.mlu.
    for row, kernel in zip(rows, kernels):
        match = re.search(r"measure<\s*(?:\(Mode\))?\s*(\w+)", kernel["Kernel Name"])
        token = match.group(1) if match else ""
        names = {str(i): mode for i, mode in enumerate(MODES)}
        if names.get(token, token) != row["mode"]:
            raise ValueError(f"PMU kernel order/name unrecognized: {kernel['Kernel Name']}")
    result = {}
    for event in EVENTS:
        cols = [col for col in kernels[0] if re.match(rf"tp_core\d+__{event}\(", col)]
        if not cols or any(kernel[col] in ("", "N/A", None) for kernel in kernels for col in cols):
            result[event] = None
            continue
        for row, kernel in zip(rows, kernels):
            row[event] = sum(float(kernel[col]) for col in cols)
        result[event] = matched(rows, event)
        result[event]["active_core_columns"] = [
            col for col in cols if any(float(kernel[col]) != 0 for kernel in kernels)
        ]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("historical").add_argument("experiments_root", type=Path)
    sub.add_parser("timing").add_argument("device_csv")
    sub.add_parser("size-sweep").add_argument("directory", type=Path)
    pmu = sub.add_parser("pmu")
    pmu.add_argument("launch_csv")
    pmu.add_argument("pmu_csv")
    args = parser.parse_args()
    if args.command == "historical":
        result = historical(args.experiments_root)
    elif args.command == "timing":
        result = timing(args.device_csv)
    elif args.command == "size-sweep":
        result = size_sweep(args.directory)
    else:
        result = counters(args.launch_csv, args.pmu_csv)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
