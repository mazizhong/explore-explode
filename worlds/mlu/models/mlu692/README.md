# MLU692-M9 单 IPU 硬件空间 v0.1

新建或恢复任务时，先读[顶层设计与共同上下文](../../../../docs/concept.md)，再读[本世界的先验与任务](../../README.md)，据此选择先验、设计对照并评价结论。

本目录把 E² 的 Explore 先验实现为一个指令级模拟器。硬件空间由版本化规则、可分配的资源和合法的状态转换构成。给定一段指令流，模拟器返回可行性、指令轨迹与模拟时间，也可执行数据语义并返回结果。后续 Explode 可以冻结规则文件和 SHA-256，复用同一接口为同语义候选评分。[E² 数学框架](../../../../docs/formulation.md)

## 空间的表达

| 层 | v0.1 的表示 |
|---|---|
| 适用域 | MLU692-M9、mtp_617、单 IPU。TRANS 固定源矩阵为 32 列、行数是 32 的倍数、目标按转置后行主序布局。默认成本表覆盖 8、16、32 KiB。SIMD 数据语义为无溢出的 `s16` 向量累加。 |
| 存储 | GDRAM 与 IPU 私有 NRAM。操作数是独立分配、无别名的整块缓冲区。分配结果带字节偏移和 NRAM 占用。 |
| 指令和执行流 | GDRAM ↔ NRAM 的异步 load/store 走 IO0 或 IO1，`trans.tiling.async.nram.nram.b16` 走 MV，`fuse.nram.s16` 的加法子集走 SIMD。指令采用具体助记符，寄存器与 tiling 编码折叠为命名缓冲区和固定布局。 |
| 状态与时序 | Scalar 按程序顺序发射。每条流维护最早可启动时间、最近指令完成时间、P/V 放行时间及可选的在飞上限。功能指令在发射、队列间隔和依赖均满足后启动。完成延迟和连续启动间隔独立，允许多个 TRANS 重叠。 |
| 同步和可行性 | `Barrier` 阻塞 Scalar，等待指定流上已提交的功能指令完成。`Signal` 拍下生产者流的完成边界，`Wait` 约束消费者流后续指令的启动。同流同址的读写、写读和写写按完成边界保守排序。跨流冲突必须有可传递的同步边，偶然错开的预测时间也会报告缺失同步。 |
| 观测 | 每条指令的发射请求、实际发射、开始和结果就绪时间，以及操作数、等待约束和指令计数。区分 NRAM 内的计时段与含 GDRAM 搬运的总时间。功能模式在通过依赖检查的指令流上计算内存值。 |

Cluster 中的 SRAM/MPU、WRAM、Tensor/LT–CT、CDP/Bank 仲裁、跨核通信和 PMU 计数属于后续需要单独取证的机制。当前规则对这部分查询没有可用预测。时间单位是 ns，模型轨迹中的时间戳是推演结果。

## 先验与可区分的实验

规则快照在 [space-v0.1.json](space-v0.1.json)。工作区先验来源为同级 `cnagent-skill` 的 `2c0ebf744` 及 `mlu-experiments` 的 `44e0a49` 和其保留的实测与汇编。以下 cnagent-skill 路径相对其 `.claude/skills/add-bangc-op/references/`。

| 规则 | 依据与验证边界 | 下一轮可以区分的实验 |
|---|---|---|
| 存储容量和分配 | `programming/memory-hierarchy.md` 记录 617 上 NRAM 随 WRAM 配置变化。初版以该文档 512 KiB NRAM 配置为基准，自行预留 32 KiB，取 480 KiB 模型预算和 128 B 分配对齐。后两项是模拟器配置。 | 查询与编译同一设备、工具链和 WRAM 配置，验证跨预算边界的静态分配。 |
| IO 路由与耗时 | IPU MLISA §4.73 支持此处 load/store 路由。首段延迟 1000 ns 借自 `playbook/io-latency.md` 的背景量级，16 B/ns 是可替换的占位值。IO0 与 IO1 独立调度属于模型假设。 | 分别扫 load/store 大小，比较 IO0、IO1、同流与双流，测量并发时共享带宽与完成延迟。 |
| TRANS 完成时间和间隔 | `mv-trans-latency` 的配对差分中位数作有效完成延迟。`mv-trans-pipeline` 八条一组的斜率作持续启动间隔的代理，样本含组尾同步及控制开销。8 KiB 时两套基准的单条数值也有偏差。 | 固定大小，扫每组 1/2/4/8 条和组数，配对空同步，复测批大小是否造成预测残差。 |
| SIMD 单条服务时间 | 实测汇编中是 `fuse.nram.s16` 加法。用 SIMD 单流的 3/4/4 次累加总斜率除以条数，得到每个大小的代价。该量也含循环及发射的影响，改变累加次数时需要复核线性假设。 | 固定字节数，扫累加次数，对照展开前后的汇编和单流斜率，估计固定循环项与每条累加斜率。 |
| 发射、等待与流重叠 | IPU MLISA §4.89–4.90、`programming/sync-pv-semaphore.md` 与 617 试验汇编给出流和同步语义。1 ns 发射间隔、零同步固定成本、无有限队列深度是初始假设。 | 固定搬运和计算量，分别插入无关指令与额外 P/V，再扫缓冲深度。独立指令组的大小拐点约束在飞上限，同步密度对照约束放行成本。 |

## 运行

在 explore-explode 根目录执行，使用 Python 3.10+ 标准库。

```bash
python3 -m worlds.mlu.models.mlu692.pipeline --schedule pv3 --bytes 16384 --tiles 12 --adds 4 --check --trace /tmp/mlu692-trace.json
python3 -m worlds.mlu.models.mlu692.pipeline --pilot
python3 -m unittest worlds.mlu.models.mlu692.test_simulator
```

可选调度是 `serial`、`pv2` 和 `pv3`。同一输入序列按固定次序累加到三个逻辑槽，各调度只有 TRANS 物理槽数与同步指令不同。输入搬入、累加区预置及输出回写位于稳态计时区外。CLI 的 `--check` 逐元素对照独立 CPU 参考，`--trace` 导出含标记和分配的 JSON。可复制规则文件，给新文件改版本并用 `--rules path/to/rules.json` 试验一个新假设。

也可直接提交自己的指令流。下面是一条从 GDRAM 加载到 NRAM，再转置并回写的最小程序，P/V 只约束 MV 流，MV 流屏障约束后续回写。

```python
from worlds.mlu.models.mlu692.simulator import (
    LOAD, STORE, TRANS, Barrier, Buffer, Instruction, Program, Rules,
    Signal, Wait, simulate,
)

size = 8192
program = Program(
    (
        Buffer("x", "gdram", size, (1,) * (size // 2)),
        Buffer("in", "nram", size),
        Buffer("tmp", "nram", size),
        Buffer("y", "gdram", size),
    ),
    (
        Instruction(LOAD, "in", ("x",)),
        Signal("io0", 7),
        Wait("mv", 7),
        Instruction(TRANS, "tmp", ("in",)),
        Barrier(("mv",)),
        Instruction(STORE + ".io1", "y", ("tmp",)),
    ),
)
result = simulate(program, Rules(), functional=True, trace=True)
assert result.values["y"] == (1,) * (size // 2)
```

## pilot 对照与模型修订

`--pilot` 用 960、1920、3840 份的总时间拟合斜率，比较 16 KiB、4 次累加的模型与历史记录。pilot 的逻辑槽随物理缓冲深度变化，因此下表用于诊断先验，后续验证需要用固定逻辑槽的同语义设备实验。[原始 pilot](../../tasks/mv-simd/runs/2026-12-03-pilot.csv)

| 调度 | v0.1 模拟 (ns/份) | pilot (ns/份) | 实测减模拟 (ns/份) |
|---|---:|---:|---:|
| 双缓冲 P/V | 207.550 | 259.003 | +51.453 |
| 三缓冲 P/V | 176.100 | 192.708 | +16.608 |

模型内双缓冲的复用距离限制推进速度，三缓冲的斜率达到 SIMD 单流成本。将 `pv_release_ns` 单独设为 15 ns，模型中双缓冲变为 222.550 ns/份，三缓冲仍为 176.100 ns/份。将 `queue_depth` 单独设为 1，两种深度均为 239 ns/份。这些数值是可复跑的敏感性对照。实机部分仍需固定逻辑槽并检查汇编，再用改变同步密度和增加独立 TRANS 的实验区分放行开销、发射受限或共享资源造成的偏差。预测和原始数据使用的模型版本应随各轮记录。[MLU 实验方案](../../tasks/mv-simd/README.md)
