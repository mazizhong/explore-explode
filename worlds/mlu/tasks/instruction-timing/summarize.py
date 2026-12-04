"""Summarize the MV prior lab's device timings and paired PMU samples."""

import csv
import sys
from collections import defaultdict
from pathlib import Path
from statistics import linear_regression, median


def read_csv(path):
    with path.open(newline="") as source:
        return list(csv.DictReader(source))


def summarize_timing(path):
    timings = defaultdict(lambda: defaultdict(list))
    for row in read_csv(path):
        timings[int(row["group_size"])][int(row["tiles"])].append(int(row["elapsed_us"]))
    for group, by_tiles in sorted(timings.items()):
        tiles = sorted(by_tiles)
        if len(tiles) != 3 or any(len(by_tiles[n]) != 7 for n in tiles):
            raise ValueError(f"{path}: incomplete samples for group {group}")
        medians = [median(by_tiles[n]) for n in tiles]
        slope = linear_regression(tiles, medians).slope * 1000
        print(f"{path.stem}  g={group}  {slope:.3f} ns/tile  medians={medians} us")


def summarize_latency(launches, counters=None):
    rows = read_csv(launches)
    by_size = defaultdict(list)
    for row in rows:
        by_size[int(row["bytes"])].append(row)
    counter_rows = read_csv(counters) if counters else None
    if counters and len(counter_rows) != len(rows) + 2 * len(by_size):
        raise ValueError("PMU row count does not match launches plus warmup pairs")

    offset = 0
    for size, launches_at_size in by_size.items():
        pairs = defaultdict(dict)
        if counters:
            offset += 2
        for row in launches_at_size:
            mode = row["mode"]
            stats = {"elapsed_us": int(row["elapsed_us"])}
            if counters:
                record = counter_rows[offset]
                kernel_type = "true" if mode == "copy" else "false"
                if f"measure<{kernel_type}>" not in record["Kernel Name"]:
                    raise ValueError(f"PMU launch order mismatch at row {offset}")
                stats.update({key: int(value) for key, value in record.items()
                              if key.startswith("tp_core")})
                offset += 1
            pairs[int(row["sample"])][mode] = stats

        if size != 16384:
            continue
        repeats = {int(row["repeats"]) for row in launches_at_size}
        if len(repeats) != 1:
            raise ValueError("Mixed repeat counts within a size")
        repeat = repeats.pop()
        for sample, pair in sorted(pairs.items()):
            copy, empty = pair["copy"], pair["empty"]
            ns = (copy["elapsed_us"] - empty["elapsed_us"]) * 1000 / repeat
            deltas = {key: (copy[key] - empty[key]) / repeat for key in copy
                      if key.startswith("tp_core") and copy[key] != empty[key]}
            print(f"{launches.stem}  sample={sample}  {ns:.3f} ns/transpose  {deltas}")


if __name__ == "__main__":
    run = Path(sys.argv[1])
    for timing in sorted(run.glob("timing-*.csv")):
        summarize_timing(timing)
    summarize_latency(run / "latency.csv")
    summarize_latency(run / "pmu-launches.csv", run / "pmu-cores.csv")
