"""Run matched MLU692 SRAM-to-NRAM transpose descriptors on device 0."""
import argparse
import csv
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import random
import re
import subprocess
from tempfile import TemporaryDirectory

from analyze import MODES

HERE = Path(__file__).resolve().parent
ENV = HERE.parents[2] / "mlu-experiments/env/with-neuware.sh"
PROBE = HERE / "bench.mlu"
OP = "trans.tiling.async.nram.sram.b16"
EVENTS = ("mv_inst_cycles", "mv_inst_executed")
COLS = 128


def descriptor(rows, axis, parts, cut):
    row_count = rows // parts if cut == "rows" else rows
    col_count = COLS // parts if cut == "cols" else COLS
    if row_count * col_count * parts != rows * COLS:
        raise ValueError("Equal pieces required")
    src = [col_count * 2, row_count, COLS * 2, 1, 0, 1, 0, 1, 0, 1, 0]
    dst = [row_count * 2, col_count, rows * 2, 1, 0, 1, 0, 1, 0, 1, 0]
    if axis == 2:
        # Keep the whole matrix inside a single inner transpose.
        src[3:5] = [parts, row_count * COLS * 2]
        dst[0] = rows * 2
    elif axis:
        index = 2 * axis - 1
        src[index:index + 2] = [parts, row_count * COLS * 2 if cut == "rows" else col_count * 2]
        dst[index:index + 2] = [parts, row_count * 2 if cut == "rows" else col_count * rows * 2]
    return ", ".join(map(str, src + dst))


def configs():
    for kib in (16, 32, 64, 96, 128, 192, 256, 320):
        for axis in (0, 2, 3, 4, 5):
            yield kib * 4, axis, 1 if axis == 0 else 2, "rows"
    for rows in (248, 256, 264):
        if rows != 256:
            yield rows, 0, 1, "rows"
            yield rows, 3, 2, "rows"
        yield rows, 3, 2, "cols"
    for kib in (96, 192):
        for parts in (3, 4, 6):
            yield kib * 4, 3, parts, "rows"
    # Same-size fine splits spanning the documented inner-height threshold.
    for rows, parts in ((224, 32), (224, 28), (224, 56), (256, 32), (256, 64)):
        if rows == 224 and parts == 32:
            yield rows, 0, 1, "rows"
        yield rows, 3, parts, "rows"


def label(config):
    return "-".join(map(str, config))


def build(work, config):
    rows, axis, parts, cut = config
    desc = descriptor(*config)
    binary = work / label(config)
    flags = ["-std=c++17", "-O3", "--bang-mlu-arch=mtp_617",
             f"-DTRANSPOSE_ROWS={rows}", f'-DTRANSPOSE_DESCRIPTOR="{desc}"']
    cmd = 'cncc "$@" -L"$NEUWARE_HOME/lib64" -L"$NEUWARE_HOME/lib" -lcnrt -lstdc++ -o "$0"'
    subprocess.run([ENV, "bash", "-c", cmd, binary, *flags, PROBE], check=True)
    asm = binary.with_suffix(".s")
    subprocess.run([ENV, "cncc", *flags, "--bang-device-only", "-S", PROBE, "-o", asm], check=True)
    # A single static TRANS between the two stream waits in the timed loop.
    body = asm.read_text().split(".visible .kernel _Z7measureIL4Mode2", 1)[1]
    body = body.split(".visible .kernel", 1)[0]
    loop = re.compile(r"sync\.io;\s*(?://[^\n]*\s*)*" + re.escape(OP)
                      + r"\s+\[[^\]]+\],\s*\[[^\]]+\],\s*" + re.escape(desc)
                      + r";\s*(?://[^\n]*\s*)*sync\.move;")
    if not loop.search(body):
        raise ValueError(f"inspect assembly for {binary}")


def measure(work, cfg, repeats, samples, profile):
    binary = work / label(cfg)
    cmd = [binary, str(repeats), str(samples), "0"]
    if profile:
        report = work / "current.cnperf-rep"
        cmd = ["cnperf-cli", "record", "--pmu", "--events",
               ",".join("tp_core__" + e for e in EVENTS), "-f", "-o", report, *cmd]
    output = subprocess.check_output([ENV, *cmd], text=True)
    lines = (s for s in output.splitlines() if s.startswith("repeats,sample,") or re.match(r"^\d+,-?\d+,", s))
    launches = list(csv.DictReader(lines))
    if len(launches) != (samples + 1) * 4:
        raise ValueError("missing measurements")
    if profile:
        dest = work / "pmu"
        subprocess.run([ENV, "cnperf-cli", "kernel", "--detail", "--csv", "-f", "-o", dest, report],
                       check=True, stdout=subprocess.DEVNULL)
        with (dest / "cnperf_kernel/card0_tp_core.csv").open() as f:
            kernels = [r for r in csv.DictReader(f) if "measure<" in r["Kernel Name"]]
        if len(kernels) != len(launches):
            raise ValueError("PMU launch count mismatch")
    pairs = {}
    for i, r in enumerate(launches):
        if r["sram_ok"] != "1" or r["nram_ok"] != "1":
            raise ValueError(f"incorrect output for {cfg}")
        values = [int(r["elapsed_us"])]
        if profile:
            kernel = kernels[i]
            mode = int(re.search(r"measure<\(Mode\)(\d)>", kernel["Kernel Name"])[1])
            if MODES[mode] != r["mode"]:
                raise ValueError("PMU launch order mismatch")
            values += [int(kernel[f"tp_core0__{event}({unit})"]) for event, unit in
                       zip(EVENTS, ("cycles", "counts"))]
        pairs.setdefault(int(r["sample"]), {})[r["mode"]] = values
    for i in range(samples):
        yield i, pairs[i]["empty"], pairs[i]["transpose"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    cases = list(configs())
    assert len(cases) == len(set(cases))
    fields = ["session", "rows", "axis", "parts", "cut", "profiled", "sample", "repeats",
              "empty_us", "transpose_us", "empty_cycles", "transpose_cycles",
              "empty_insts", "transpose_insts"]
    with TemporaryDirectory(prefix="dual-tiling-") as temp:
        work = Path(temp)
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda c: build(work, c), cases))
        with (args.out / "pairs.csv").open("x") as f:
            writer = csv.writer(f, lineterminator="\n")
            writer.writerow(fields)
            for session, repeats in (("a", 1000), ("b", 1800)):
                order = cases.copy()
                random.Random(session).shuffle(order)
                for case in order:
                    for profiled in (False, True):
                        for i, empty, trans in measure(work, case, repeats, 5, profiled):
                            counts = [empty[1], trans[1], empty[2], trans[2]] if profiled else [""] * 4
                            writer.writerow([session, *case, int(profiled), i, repeats,
                                             empty[0], trans[0], *counts])
                        f.flush()


if __name__ == "__main__":
    main()
