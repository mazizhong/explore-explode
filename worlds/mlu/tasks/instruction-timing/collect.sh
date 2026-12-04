#!/usr/bin/env bash
set -euo pipefail

# Run on logical MLU device 0. A new directory preserves previous runs.
lab=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
src=$(realpath "${MLU_EXPERIMENTS:-$lab/../../../../../mlu-experiments}")
envrun="$src/env/with-neuware.sh"
out=$(mktemp -d "${TMPDIR:-/tmp}/e2-mv-prior.XXXXXX")
printf 'Run directory: %s\n' "$out"
cnmon info > "$out/device.txt"
"$envrun" cncc --version > "$out/compiler.txt"
"$envrun" cnperf-cli --version > "$out/profiler.txt"
git -C "$src" rev-parse HEAD > "$out/source-revision.txt"

pipeline="$src/experiments/mv-trans-pipeline/bench.mlu"
latency="$src/experiments/mv-trans-latency/bench.mlu"
patch -o "$out/extension.mlu" "$pipeline" "$lab/group-extension.patch"
sha256sum "$pipeline" "$latency" "$out/extension.mlu" > "$out/source.sha256"

compile() {
    "$envrun" bash -c 'cncc -std=c++17 -O3 --bang-mlu-arch=mtp_617 -L"$NEUWARE_HOME/lib64" -L"$NEUWARE_HOME/lib" "$1" -lcnrt -lstdc++ -o "$2"' bash "$1" "$out/$2"
    "$envrun" cncc --bang-device-only -S -std=c++17 -O3 --bang-mlu-arch=mtp_617 "$1" -o "$out/$2.s"
}
compile "$pipeline" pipeline
compile "$latency" latency
compile "$out/extension.mlu" extension

sweep() {
    local run=$1 binary=$2 lengths=$3
    shift 3
    printf 'mode,group_size,bytes,tiles,adds,sample,elapsed_us\n' > "$out/timing-$run.csv"
    local tiles_list group tiles
    read -r -a tiles_list <<< "$lengths"
    for group in "$@"; do
        for tiles in "${tiles_list[@]}"; do
            timeout 30 "$envrun" "$out/$binary" mv "$group" 16384 "$tiles" 4 7 >> "$out/timing-$run.csv"
        done
    done
}
sweep a pipeline '960 1920 3840' 1 8 2 4
sweep b pipeline '3840 1920 960' 4 2 8 1

timeout 90 "$envrun" cnperf-cli record --pmu \
    --events tp_core__mv_inst_cycles,tp_core__io0_inst_cycles,tp_core__io1_inst_cycles \
    -o "$out/latency.cnperf-rep" "$out/latency" 2000 3 > "$out/pmu.log"
"$envrun" cnperf-cli kernel --detail --csv -o "$out/pmu" "$out/latency.cnperf-rep"
cp "$out/pmu/cnperf_kernel/card0_tp_core.csv" "$out/pmu-cores.csv"
awk -F, '/^bytes,repeats,sample,mode,elapsed_us$/ || ($1 ~ /^[0-9]+$/ && NF == 5)' "$out/pmu.log" > "$out/pmu-launches.csv"

timeout 30 "$envrun" "$out/extension" mv 1 16384 3840 4 7 > "$out/warmup-c.csv"
sweep c extension '960 1920 3840' 1 8 2 3 6
timeout 30 "$envrun" "$out/extension" mv 1 16384 3840 4 7 > "$out/warmup-d.csv"
sweep d extension '3840 1920 960' 6 3 2 8 1
timeout 30 "$envrun" "$out/latency" 2000 3 > "$out/latency.csv"
python3 "$lab/summarize.py" "$out"
