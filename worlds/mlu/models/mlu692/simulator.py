"""A single-IPU instruction simulator for the MLU692 Explore prior."""

from collections import deque
from dataclasses import dataclass, field
import hashlib
import json
import math
from pathlib import Path

LANES = ("io0", "io1", "mv", "simd")
TRANS = "trans.tiling.async.nram.nram.b16"
ADD = "fuse.nram.s16"
LOAD = "ld.async.nram.gdram"
STORE = "st.async.gdram.nram"
DEFAULT_RULES = Path(__file__).with_name("space-v0.1.json")


class ModelError(ValueError):
    """The program or rules fall outside this model's domain."""


class Rules:
    def __init__(self, path=DEFAULT_RULES):
        raw = Path(path).read_bytes()
        self.fingerprint = hashlib.sha256(raw).hexdigest()
        self.params = json.loads(raw)
        p = self.params
        if (p["device"], p["arch"]) != ("MLU692-M9", "mtp_617"):
            raise ModelError("expected MLU692-M9 / mtp_617 rules")
        self.version = p["version"]
        self.budget = p["nram_budget_bytes"]
        self.alignment = p["nram_alignment_bytes"]
        self.depth = p["queue_depth"]
        for value in (self.budget, self.alignment, self.depth):
            if value is not None and (type(value) is not int or value <= 0):
                raise ModelError("capacity, alignment and finite queue depth must be positive integers")
        if self.budget is None or self.alignment is None:
            raise ModelError("NRAM budget and alignment are required")
        self.issue = self._cost(p["issue_interval_ns"], positive=True)
        self.sync = self._cost(p["sync_overhead_ns"])
        self.release = self._cost(p["pv_release_ns"])
        self.io_latency = self._cost(p["io"]["latency_ns"])
        self.io_rate = self._cost(p["io"]["bytes_per_ns"], positive=True)
        self.transpose = {
            int(size): (self._cost(t["latency_ns"], positive=True),
                        self._cost(t["interval_ns"], positive=True))
            for size, t in p["transpose"].items()
        }
        if any(size <= 0 or size % 2048 or interval > latency
               for size, (latency, interval) in self.transpose.items()):
            raise ModelError("TRANS timing requires whole 32x32 b16 tiles and interval <= latency")
        self.add = {int(size): self._cost(t, positive=True)
                    for size, t in p["add_ns"].items()}

    @staticmethod
    def _cost(value, positive=False):
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ModelError("timing costs must be finite and nonnegative")
        if positive and value == 0:
            raise ModelError("timing rate or interval must be positive")
        return value

    def timing(self, opcode, size):
        if opcode == TRANS and size in self.transpose:
            return self.transpose[size]
        if opcode == ADD and size in self.add:
            return self.add[size], self.add[size]
        if opcode in IO_LANES:
            duration = self.io_latency + size / self.io_rate
            return duration, duration
        raise ModelError(f"no prior for {opcode} at {size} bytes")


IO_LANES = {
    op + suffix: lane
    for op in (LOAD, STORE)
    for suffix, lane in (("", "io0"), (".io0", "io0"), (".io1", "io1"))
}


@dataclass(frozen=True)
class Buffer:
    name: str
    space: str
    size: int
    initial: tuple[int, ...] | None = None


@dataclass(frozen=True)
class Instruction:
    opcode: str
    dst: str
    src: tuple[str, ...]


@dataclass(frozen=True)
class Barrier:
    lanes: tuple[str, ...] = LANES


@dataclass(frozen=True)
class Signal:
    lane: str
    lock: int


@dataclass(frozen=True)
class Wait:
    lane: str
    lock: int


@dataclass(frozen=True)
class Mark:
    name: str


Operation = Instruction | Barrier | Signal | Wait | Mark


@dataclass(frozen=True)
class Program:
    buffers: tuple[Buffer, ...]
    instructions: tuple[Operation, ...]


@dataclass
class Lane:
    next_start: float = 0.0
    finish: float = 0.0
    gate: float = 0.0
    frontier: dict[str, int] = field(default_factory=dict)
    waiting: dict[str, int] = field(default_factory=dict)
    outstanding: deque = field(default_factory=deque)


@dataclass(frozen=True)
class Access:
    pc: int
    finish: float
    lane: str


@dataclass
class Result:
    total_ns: float
    nram_bytes: int
    layout: dict
    marks: dict[str, float]
    counts: dict[str, int]
    trace: list[dict]
    values: dict[str, tuple[int, ...]]


def merge(frontier, other):
    for lane, pc in other.items():
        frontier[lane] = max(frontier.get(lane, 0), pc)


def allocate(buffers, rules):
    layout = {}
    offsets = {"nram": 0, "gdram": 0}
    for buffer in buffers:
        if buffer.name in layout or buffer.space not in offsets:
            raise ModelError(f"duplicate buffer or unsupported address space: {buffer.name}")
        if type(buffer.size) is not int or buffer.size <= 0 or buffer.size % 2:
            raise ModelError(f"{buffer.name}: positive, even buffer size required")
        if buffer.initial is not None and (
            len(buffer.initial) * 2 != buffer.size
            or any(type(x) is not int or not -32768 <= x <= 32767 for x in buffer.initial)
        ):
            raise ModelError(f"{buffer.name}: expected one signed 16-bit value per element")
        alignment = rules.alignment if buffer.space == "nram" else 2
        offset = ((offsets[buffer.space] + alignment - 1) // alignment) * alignment
        layout[buffer.name] = {"space": buffer.space, "offset": offset, "bytes": buffer.size}
        offsets[buffer.space] = offset + buffer.size
    used = offsets["nram"]
    if used > rules.budget:
        raise ModelError(f"NRAM budget exceeded: {used} > {rules.budget} bytes")
    return layout, used


def operands(op, buffers):
    if op.opcode in IO_LANES:
        lane = IO_LANES[op.opcode]
        spaces = ("nram", "gdram") if op.opcode.startswith("ld.") else ("gdram", "nram")
    elif op.opcode == TRANS:
        lane, spaces = "mv", ("nram", "nram")
    elif op.opcode == ADD:
        lane, spaces = "simd", ("nram", "nram", "nram")
    else:
        raise ModelError(f"unsupported instruction: {op.opcode}")
    names = (op.dst, *op.src)
    if any(name not in buffers for name in names):
        raise ModelError(f"{op.opcode}: unknown operand in {names}")
    specs = [buffers[name] for name in names]
    if tuple(b.space for b in specs) != spaces or len({b.size for b in specs}) != 1:
        raise ModelError(f"{op.opcode}: expected spaces {spaces} and equal-size operands")
    if op.opcode == TRANS and op.dst == op.src[0]:
        raise ModelError("TRANS requires separate source and destination buffers")
    return lane, specs[0].size


def evaluate(op, values, size):
    source = values[op.src[0]]
    if op.opcode == TRANS:
        rows = size // (32 * 2)
        return tuple(source[row * 32 + col] for col in range(32) for row in range(rows))
    if op.opcode == ADD:
        result = tuple(a + b for a, b in zip(source, values[op.src[1]]))
        if any(x < -32768 or x > 32767 for x in result):
            raise ModelError("s16 overflow is outside the functional model's domain")
        return result
    return source


def simulate(program, rules, *, functional=False, trace=False):
    layout, used = allocate(program.buffers, rules)
    buffers = {b.name: b for b in program.buffers}
    initialized = {b.name for b in program.buffers if b.initial is not None}
    values = {b.name: b.initial for b in program.buffers if b.name in initialized} if functional else {}
    lanes = {name: Lane() for name in LANES}
    reads = {name: {} for name in buffers}
    writes = {name: {} for name in buffers}
    scalar_frontier = {}
    locks = {}
    marks, counts, events = {}, {}, []
    front = 0.0

    for pc, op in enumerate(program.instructions, 1):
        dispatch_attempt = front
        issue = start = finish = front
        lane_name = "scalar"
        detail = {}
        if isinstance(op, Instruction):
            label = op.opcode
            lane_name, size = operands(op, buffers)
            duration, interval = rules.timing(label, size)
            lane = lanes[lane_name]
            if rules.depth is not None:
                while lane.outstanding and lane.outstanding[0] <= issue:
                    lane.outstanding.popleft()
                if len(lane.outstanding) == rules.depth:
                    issue = lane.outstanding.popleft()
                    while lane.outstanding and lane.outstanding[0] <= issue:
                        lane.outstanding.popleft()
            merge(lane.frontier, scalar_frontier)
            merge(lane.frontier, lane.waiting)
            lane.waiting.clear()
            waits = {"issue": issue, "interval": lane.next_start, "pv": lane.gate}
            for name in op.src:
                for access in writes[name].values():
                    check_access(access, lane_name, lane.frontier, waits, pc, name, "RAW")
                if name not in initialized:
                    raise ModelError(f"pc {pc}: read of uninitialized {name}")
            for histories, hazard in ((reads, "WAR"), (writes, "WAW")):
                for access in histories[op.dst].values():
                    check_access(access, lane_name, lane.frontier, waits, pc, op.dst, hazard)
            start = max(waits.values())
            finish = max(start + duration, lane.finish)
            lane.frontier[lane_name] = pc
            lane.next_start, lane.finish = start + interval, finish
            if rules.depth is not None:
                lane.outstanding.append(finish)
            access = Access(pc, finish, lane_name)
            for name in op.src:
                reads[name][lane_name] = access
            writes[op.dst][lane_name] = access
            initialized.add(op.dst)
            if functional:
                values[op.dst] = evaluate(op, values, size)
            detail = {"dst": op.dst, "src": op.src, "bytes": size, "start_constraints_ns": waits}
        elif isinstance(op, Barrier):
            if not op.lanes or any(name not in lanes for name in op.lanes):
                raise ModelError(f"pc {pc}: invalid sync streams {op.lanes}")
            label = "sync"
            for name in op.lanes:
                merge(scalar_frontier, lanes[name].frontier)
            finish = max(issue, *(lanes[name].finish for name in op.lanes)) + rules.sync
            detail = {"streams": op.lanes}
        elif isinstance(op, (Signal, Wait)):
            if op.lane not in lanes or type(op.lock) is not int or not 0 <= op.lock < 64:
                raise ModelError(f"pc {pc}: invalid P/V stream or lock")
            lane = lanes[op.lane]
            action = "p" if isinstance(op, Signal) else "v"
            label = f"sync.{action}.{op.lane}"
            if isinstance(op, Signal):
                if op.lock in locks:
                    raise ModelError(f"pc {pc}: P overwrites unpaired lock {op.lock}")
                locks[op.lock] = (pc, lane.finish, lane.frontier.copy())
                detail = {"lock": op.lock, "producer_ready_ns": lane.finish}
            else:
                if op.lock not in locks:
                    raise ModelError(f"pc {pc}: V has no preceding P for lock {op.lock}")
                producer, ready, frontier = locks.pop(op.lock)
                lane.gate = max(lane.gate, max(issue, ready) + rules.release)
                merge(lane.waiting, frontier)
                detail = {"lock": op.lock, "producer_pc": producer, "stream_ready_ns": lane.gate}
        elif isinstance(op, Mark):
            if op.name in marks:
                raise ModelError(f"pc {pc}: duplicate mark {op.name}")
            marks[op.name] = issue
            if trace:
                events.append({"pc": pc, "opcode": "mark", "name": op.name, "issue_ns": issue})
            continue
        else:
            raise ModelError(f"pc {pc}: invalid operation {op!r}")

        counts[label] = counts.get(label, 0) + 1
        front = max(issue + rules.issue, finish) if isinstance(op, Barrier) else issue + rules.issue
        if trace:
            events.append({"pc": pc, "opcode": label, "lane": lane_name,
                           "dispatch_attempt_ns": dispatch_attempt, "issue_ns": issue,
                           "start_ns": start, "ready_ns": finish, **detail})

    if locks:
        raise ModelError(f"unpaired P locks at end of program: {sorted(locks)}")
    total = max(front, *(lane.finish for lane in lanes.values()))
    return Result(total, used, layout, marks, counts, events, values)


def check_access(access, lane, frontier, waits, pc, name, hazard):
    if access.lane == lane:
        waits[hazard] = max(waits.get(hazard, 0.0), access.finish)
    elif frontier.get(access.lane, 0) < access.pc:
        raise ModelError(f"pc {pc}: unsynchronized {hazard} on {name} against pc {access.pc} ({access.lane})")
