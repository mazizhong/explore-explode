from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .pipeline import SCHEDULES, body_time, build_pipeline, check_outputs
from .simulator import (
    LOAD, TRANS, Barrier, Buffer, Instruction, ModelError, Program, Rules,
    Signal, Wait, simulate,
)


class SimulatorTest(unittest.TestCase):
    def setUp(self):
        self.rules = Rules()

    def with_rule(self, **changes):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "rules.json"
            path.write_text(json.dumps({**self.rules.params, **changes}))
            return Rules(path)

    def test_schedules_keep_same_output_across_slot_and_lock_reuse(self):
        outputs = []
        times = []
        for schedule in SCHEDULES:
            program = build_pipeline(8192, 65, 3, schedule)
            result = simulate(program, self.rules, functional=True)
            check_outputs(program, result, 65, 3)
            outputs.append(tuple(result.values[f"g_out{i}"] for i in range(3)))
            times.append(body_time(result))
        self.assertEqual(outputs[0], outputs[1])
        self.assertEqual(outputs[0], outputs[2])
        self.assertGreater(times[0], times[1])
        self.assertGreater(times[1], times[2])

    def test_trans_issue_start_and_completion_are_distinct(self):
        result = simulate(build_pipeline(16384, 4, 4, "pv3"), self.rules, trace=True)
        first, second, *_ = [e for e in result.trace if e["opcode"] == TRANS]
        self.assertLess(second["issue_ns"], second["start_ns"])
        self.assertLess(second["start_ns"], first["ready_ns"])
        self.assertAlmostEqual(second["start_ns"] - first["start_ns"], 142.7)
        self.assertAlmostEqual(first["ready_ns"] - first["start_ns"], 239.0)

    def test_depth_backpressure_and_capacity(self):
        program = build_pipeline(16384, 4, 4, "pv3")
        result = simulate(program, self.with_rule(queue_depth=1), trace=True)
        first, second, *_ = [e for e in result.trace if e["opcode"] == TRANS]
        self.assertLess(second["dispatch_attempt_ns"], second["issue_ns"])
        self.assertGreaterEqual(second["issue_ns"], first["ready_ns"])
        with self.assertRaisesRegex(ModelError, "NRAM budget exceeded"):
            simulate(program, self.with_rule(nram_budget_bytes=131071))

    def test_missing_buffer_release_is_a_war_hazard(self):
        program = build_pipeline(16384, 3, 4, "pv2")
        instructions = tuple(op for op in program.instructions if op not in (
            Signal("simd", 30), Wait("mv", 30)
        ))
        with self.assertRaisesRegex(ModelError, "unsynchronized WAR on mv0"):
            simulate(replace(program, instructions=instructions), self.rules)

    def test_wrong_sync_stream_cannot_order_a_cross_stream_read(self):
        program = build_pipeline(8192, 1, 1, "serial")
        load0, load1, _, *remaining = program.instructions
        broken = (load0, load1, Barrier(("io1",)), *remaining)
        with self.assertRaisesRegex(ModelError, "unsynchronized RAW on in0"):
            simulate(replace(program, instructions=broken), self.rules)

    def test_pending_wait_does_not_publish_a_nonexistent_consumer(self):
        size = 8192
        buffers = (
            Buffer("g", "gdram", size, (1,) * (size // 2)),
            Buffer("src", "nram", size), Buffer("dst", "nram", size),
        )
        instructions = (
            Instruction(LOAD, "src", ("g",)), Signal("io0", 0),
            Wait("simd", 0), Signal("simd", 1), Wait("mv", 1),
            Instruction(TRANS, "dst", ("src",)),
        )
        with self.assertRaisesRegex(ModelError, "unsynchronized RAW on src"):
            simulate(Program(buffers, instructions), self.rules)

    def test_invalid_lock_and_unsupported_transfer_are_rejected(self):
        with self.assertRaisesRegex(ModelError, "no preceding P"):
            simulate(Program((), (Wait("mv", 0),)), self.rules)
        with self.assertRaisesRegex(ModelError, "no prior"):
            simulate(build_pipeline(2048, 1, 1, "serial"), self.rules)


if __name__ == "__main__":
    unittest.main()
