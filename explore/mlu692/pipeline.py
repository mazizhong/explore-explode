"""Same-workload instruction streams for the MLU MV/SIMD Explore experiment."""

import argparse
import csv
import json
from pathlib import Path
from statistics import linear_regression, median

from .simulator import (
    ADD, LOAD, STORE, TRANS, Barrier, Buffer, Instruction, Mark, ModelError,
    Program, Rules, Signal, Wait, simulate,
)

SCHEDULES = {"serial": 1, "pv2": 2, "pv3": 3}
LOGICAL_SLOTS = 3
PILOT_LENGTHS = (960, 1920, 3840)
PILOT = (
    Path(__file__).resolve().parents[2]
    / "experiments/mlu-mv-simd/runs/2026-12-03-pilot.csv"
)


def build_pipeline(size: int, tiles: int, adds: int, schedule: str) -> Program:
    if size <= 0 or size % 2048 or tiles <= 0 or adds <= 0 or schedule not in SCHEDULES:
        raise ModelError("expected whole 32x32 tiles, positive counts and a known schedule")
    depth = SCHEDULES[schedule]
    first = tuple(int((i * 17 + i // 19) % 7 < 3) for i in range(size // 2))
    sources = (first, tuple(1 - x for x in first))
    buffers = [Buffer(f"g_in{i}", "gdram", size, values) for i, values in enumerate(sources)]
    buffers += [Buffer(f"in{i}", "nram", size) for i in range(2)]
    buffers += [Buffer(f"mv{i}", "nram", size) for i in range(depth)]
    zero = (0,) * (size // 2)
    buffers += [Buffer(f"acc{i}", "nram", size, zero) for i in range(LOGICAL_SLOTS)]
    buffers += [Buffer(f"g_out{i}", "gdram", size) for i in range(LOGICAL_SLOTS)]

    instructions = [Instruction(LOAD, f"in{i}", (f"g_in{i}",)) for i in range(2)]
    instructions.extend((Barrier(), Mark("body_start")))

    def move(tile):
        return Instruction(TRANS, f"mv{tile % depth}", (f"in{tile % 2}",))

    def compute(tile):
        acc = f"acc{tile % LOGICAL_SLOTS}"
        return [Instruction(ADD, acc, (acc, f"mv{tile % depth}"))] * adds

    if schedule == "serial":
        for tile in range(tiles):
            instructions.extend((move(tile), Barrier(("mv",))))
            instructions.extend(compute(tile))
            instructions.append(Barrier(("simd",)))
    else:
        for tile in range(min(depth, tiles)):
            instructions.extend((move(tile), Signal("mv", tile % 30)))
        for tile in range(tiles):
            instructions.append(Wait("simd", tile % 30))
            instructions.extend(compute(tile))
            future = tile + depth
            if future < tiles:
                lock = 30 + tile % 30
                instructions.extend((Signal("simd", lock), Wait("mv", lock),
                                     move(future), Signal("mv", future % 30)))

    instructions.extend((Barrier(), Mark("body_end")))
    instructions.extend(
        Instruction(STORE + ".io1", f"g_out{i}", (f"acc{i}",)) for i in range(LOGICAL_SLOTS)
    )
    instructions.append(Barrier())
    return Program(tuple(buffers), tuple(instructions))


def check_outputs(program, result, tiles, adds):
    sources = [b.initial for b in program.buffers if b.name in ("g_in0", "g_in1")]
    rows = len(sources[0]) // 32
    visits = [[0, 0] for _ in range(LOGICAL_SLOTS)]
    for tile in range(tiles):
        visits[tile % LOGICAL_SLOTS][tile % 2] += adds
    for slot, (n0, n1) in enumerate(visits):
        expected = tuple(
            n0 * sources[0][(index % rows) * 32 + index // rows]
            + n1 * sources[1][(index % rows) * 32 + index // rows]
            for index in range(rows * 32)
        )
        if result.values[f"g_out{slot}"] != expected:
            raise ModelError(f"reference mismatch for logical accumulator {slot}")


def body_time(result):
    return result.marks["body_end"] - result.marks["body_start"]


def compare_pilot(rules):
    timings = {}
    with PILOT.open(newline="") as file:
        for row in csv.DictReader(file):
            if row["mode"] == "pv":
                timings.setdefault((int(row["slots"]), int(row["tiles"])), []).append(
                    1000 * float(row["us"])
                )

    size, adds = 16384, 4
    comparisons = {}
    for schedule in ("pv2", "pv3"):
        depth = SCHEDULES[schedule]
        predicted = [
            body_time(simulate(build_pipeline(size, n, adds, schedule), rules))
            for n in PILOT_LENGTHS
        ]
        observed = [median(timings[depth, n]) for n in PILOT_LENGTHS]
        predicted_slope = linear_regression(PILOT_LENGTHS, predicted).slope
        observed_slope = linear_regression(PILOT_LENGTHS, observed).slope
        comparisons[schedule] = {
            "predicted_ns_per_tile": round(predicted_slope, 3),
            "pilot_ns_per_tile": round(observed_slope, 3),
            "observed_minus_predicted_ns_per_tile": round(observed_slope - predicted_slope, 3),
        }
    return {"bytes": size, "adds": adds, "tiles": PILOT_LENGTHS, "comparisons": comparisons,
            "status": "exploratory proxy; pilot ties logical accumulators to physical buffers"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rules", type=Path, help="read a model snapshot instead of v0.1")
    parser.add_argument("--schedule", choices=SCHEDULES, default="pv3")
    parser.add_argument("--bytes", type=int, default=16384, dest="size")
    parser.add_argument("--tiles", type=int, default=12)
    parser.add_argument("--adds", type=int, default=4)
    parser.add_argument("--check", action="store_true", help="execute values and check the output")
    parser.add_argument("--trace", type=Path, help="write allocation and instruction timeline as JSON")
    parser.add_argument("--pilot", action="store_true", help="compare body-time slopes with the pilot CSV")
    args = parser.parse_args()

    try:
        rules = Rules(args.rules) if args.rules else Rules()
        report = {"model_version": rules.version, "rules_sha256": rules.fingerprint,
                  "status": rules.params["status"]}
        if args.pilot:
            if args.check or args.trace:
                parser.error("--pilot runs timing sweeps; use a single schedule for --check or --trace")
            report["pilot"] = compare_pilot(rules)
        else:
            rules.timing(TRANS, args.size)
            rules.timing(ADD, args.size)
            program = build_pipeline(args.size, args.tiles, args.adds, args.schedule)
            result = simulate(program, rules, functional=args.check, trace=args.trace is not None)
            if args.check:
                check_outputs(program, result, args.tiles, args.adds)
            report.update(
                schedule=args.schedule, bytes=args.size, tiles=args.tiles, adds=args.adds,
                dtype="s16", logical_slots=LOGICAL_SLOTS, physical_slots=SCHEDULES[args.schedule],
                nram_bytes=result.nram_bytes, body_ns=round(body_time(result), 3),
                total_ns=round(result.total_ns, 3),
                functional_check="passed" if args.check else "not_run",
                counts=result.counts,
            )
            if args.trace is not None:
                timeline = {**report, "buffers": result.layout, "marks_ns": result.marks,
                            "events": result.trace}
                args.trace.write_text(json.dumps(timeline, indent=2) + "\n")
    except (ModelError, OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
