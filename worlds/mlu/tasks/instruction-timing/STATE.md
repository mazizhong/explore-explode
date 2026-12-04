# MLU 硬件规则实验交接

当前目标是从设备指令的取指、译码、发射、执行和结果可读出发，逐条建立能用实机验证的硬件规则。

## 恢复顺序

先读本页和[单指令实验报告](README.md)，再按报告中的文件指针查阅事前预测、修订判据和原始证据。新环境先运行 `cnmon info` 核对卡型和逻辑设备号。

## 当前检查点

MLU692 单 IPU 的 16 KiB NRAM → NRAM 转置，在原协议下的净耗时中位数为 240.5 ns，core 0 的 MV 计数增量为 278.5015 cycles。PMU 覆盖整个 kernel，取指、译码、发射等待、执行和同步放行仍待分别验证。已有分组实验在两条转置起观察到约 143 ns/份的平台，前端供给与 NRAM 访问等解释仍待区分。[单指令与分组实验](README.md) · [事前预测](runs/2026-12-03-mv/prediction.md) · [修订判据](runs/2026-12-03-mv/revision.md)

## 实验循环

沿用 `cnagent-skill` `2c0ebf744` 的固定评测、单变量对照、逐轮记录和源码快照方法。每轮先写入假设、适用条件、竞争解释、预测和判据。保留每次尝试的源码哈希、汇编、设备信息、原始输出和失败原因。完成分析后，记录规则的判定和下一条最能消除歧义的实验，再推进下一轮。整 kernel 的 PMU 计数、关闭 profiler 的设备计时与数据见证分别保留。 [cnagent-skill 的每轮实验](../../../../../cnagent-skill/.claude/skills/add-bangc-op/references/optimization-loop.md#每轮实验)
