# MLU692 单 IPU 的 G2S 与 S2N 转置

新建或恢复任务时，先读[顶层设计与共同上下文](../../../../docs/concept.md)，再读[本世界的先验与任务](../../README.md)，据此选择先验、设计对照并评价结论。

验证对象是单 Cluster 内一个 IPU 处理连续、对齐的 `256 × 128` BF16 块。从 GDRAM 搬 65,536 B 到 SRAM，等整块就绪，再由 MV 转置成 NRAM 中的 `128 × 256`。只搬动 16 位数据位模式。当前探针用 IO 和 MV 的队列同步实现依赖，计时段位于 kernel 内，输入准备、结果回写和 Host launch 位于计时段外。

## 测量前的预测

历史 MLU692-M9 的 64 KiB GDRAM → NRAM 读为 1313 ns，NRAM → NRAM 32 列转置为 609 ns。分别作为目标路径两段的先验，合计 **1922 ns**。这两项从不同的地址空间或尺寸布局迁移而来。PMU 事件计数单独分析，端到端延迟用关闭 profiler 的设备端时间。

先检查先验的成本形式能否在原路径预测同尺寸。对两组历史 IO 扫描与一组 MV 扫描分别拟合 `启动时间 + 字节数 × 单字节成本`，每组都留出全部 64 KiB 数据。历史 IO 两次预测分别为 1300.97 和 1300.68 ns，相对实测误差为 −0.92% 和 −1.01%。MV 预测 612.31 ns，相对实测误差为 +0.54%。这是原路径留尺寸检验，目标路径的迁移误差需用下面的实测判定。

## 实验与判定

每个采集样本包含四个 kernel，轮换发射顺序。每轮循环都有 `sync.io` 和 `sync.move`，改动因素只有计时区内两条搬运指令是否存在。每种模式都验证 SRAM 和 NRAM 全部 32,768 个元素。未写入的目标应保留预置的不同数据。

| 模式 | 计时区内 G2S | 计时区内 S2N 转置 |
|---|---|---|
| empty | 无 | 无 |
| g2s | 有 | 无 |
| transpose | 无，SRAM 在计时外填好 | 有 |
| both | 有 | 有，等待 IO 放行 |

对每个样本先扣同组 empty 再除以循环次数。报告各阶段相对先验的误差，并计算每次的交互项：

```text
Δ = (T_both - T_g2s - T_transpose + T_empty) / repeats
```

用三种循环长度、至少两次独立会话区分时间量化与可重复的偏差。作为本轮 Explore 的事前判据，三种净时延的中位数与先验分别比较，误差在 ±10% 内视为时延先验通过初筛。以两段净时延之和的 5% 为交互容差，只有两次会话都满足才暂时接受可加模型。若单段偏离而交互项小，优先修订对应方向的成本。若两段匹配而交互显著，优先测量同步放行和串联时的资源干扰。窗口只覆盖此形状和同步方式。

PMU 报告 IO0、IO1、MV 周期及读写字节的匹配差分，同时保留各事件有增量的 core 列。预期 G2S 带来 IO0 增量，S2N 转置带来 MV 增量，完整路径在两者都有增量。核对各模式列来源再解释差值。外部读字节用来检查 G2S，MV 的 SRAM 源字节是否在该事件可见需实测。对照扣除可抵消共同的输入准备、见证复制及部分循环开销。

## 复跑

从同时包含 `explore-explode` 和 `mlu-experiments` 的工作区运行。用 `cnmon info` 确认目标逻辑设备为 MLU692，再设设备号。下面使用逻辑设备 0 并创建新的采集目录。

```bash
device=0
out=$(mktemp -d "$PWD/mlu-experiments/.env/build/g2s-trans.XXXXXX")
bench="$PWD/explore-explode/worlds/mlu/tasks/g2s-trans/bench.mlu"
analyze="$PWD/explore-explode/worlds/mlu/tasks/g2s-trans/analyze.py"
envrun="$PWD/mlu-experiments/env/with-neuware.sh"
cnmon info > "$out/device-info.txt"
"$envrun" cncc --version > "$out/cncc-version.txt"
"$envrun" bash -c 'cncc -std=c++17 -O3 --bang-mlu-arch=mtp_617 -L"$NEUWARE_HOME/lib64" -L"$NEUWARE_HOME/lib" "$1" -lcnrt -lstdc++ -o "$2"' bash "$bench" "$out/bench"
"$envrun" cncc --bang-device-only -S -std=c++17 -O3 --bang-mlu-arch=mtp_617 "$bench" -o "$out/device.s"
sha256sum "$bench" > "$out/source.sha256"
for repeats in 500 1000 2000; do
    "$envrun" "$out/bench" "$repeats" 9 "$device" > "$out/timing-$repeats.csv"
    python3 "$analyze" timing "$out/timing-$repeats.csv" > "$out/timing-$repeats.json"
done
"$envrun" cnperf-cli record --pmu \
    --events tp_core__io0_inst_cycles,tp_core__io1_inst_cycles,tp_core__mv_inst_cycles,tp_core__read_bytes,tp_core__write_bytes \
    -o "$out/pmu.cnperf-rep" "$out/bench" 1000 3 "$device" > "$out/pmu-launches.csv"
"$envrun" cnperf-cli kernel --detail --csv -o "$out/pmu" "$out/pmu.cnperf-rep"
python3 "$analyze" pmu "$out/pmu-launches.csv" "$out/pmu/cnperf_kernel/card${device}_tp_core.csv" > "$out/pmu.json"
python3 "$analyze" historical mlu-experiments/experiments
```

## 当前证据

cncc 5.8.3 编译 `mtp_617` 通过。生成的汇编确认只有 coreId 0 走搬运路径，完整模式循环依次为 `ld.nopred.stride.async.sram.gdram.io0`、`sync.io`、`trans.tiling.async.nram.sram.b16`、`sync.move`。编译时节点可见 MLU590-M9U。后续在 MLU692-M9 上的纯转置尺寸扫描见下节。

## MLU692-M9 实测的 SRAM → NRAM 转置时间

用上面的四模式探针扫描 40 个尺寸，单 IPU，源矩阵连续、128 列、每元素 2 B，转置后行主序。以源矩阵 KiB 数 K 计量数据量，每个源元素只计一次。对每组样本计算 `1000 × (transpose_us − empty_us) / repeats`，然后取 9 组配对差分的中位数。每次迭代对同一块数据执行一次转置并等待完成。各次运行均通过 SRAM、NRAM 的逐元素校验。

在 K = 8, 16, …, 320 的实测网格上，净耗时（ns/次）的经验模型为

```text
K = 8              T = 250.0
K = 16, 24, …, 320  T = 164.2684 + 114.7807 × ceil(K / 16)
```

- 事先选定 8、16、32、96、160、256 KiB 六个训练点。最初按数据量拟合的直线为 `173.8438 + 7.12254 × K`。第一轮 26 个留出点中，24 KiB 的预测偏差最大，低估 12.34%，超过事前规定的 5%。
- 在第一轮验证中发现 24/32、40/48 KiB 等尺寸的实测耗时成对接近。修订为 16 KiB 阶梯，系数沿用五个 16 KiB 整数倍训练点的线性拟合，8 KiB 单独取训练中位数。在同样的 32 个尺寸上更换进程并将循环次数从 1500 提到 2200，修订公式对各尺寸中位数的最大相对误差为 0.050% 以内。
- 冻结公式并保存预测后，扩展到全新的 264、272、…、320 KiB。每个尺寸在两次采集中分别测 1500 和 2200 次循环。16 个验证中位数的最大绝对偏差为 0.46 ns，最大相对误差为 0.022% 以内。上述误差衡量同一张卡和同一测量协议下的中位数预测。阶梯的内部硬件成因仍待实验区分。

[每个尺寸的实测、预测和残差](runs/2026-12-03-s2n-size/summary.csv) · [扩展实验的事前预测](runs/2026-12-03-s2n-size/extension-predictions.csv) · [设备、工具链与原始计时文件](runs/2026-12-03-s2n-size)

复跑时，在前面的 cncc 命令中传入 `-DTRANSPOSE_ROWS=<行数>`，取行数为 `4 × K`，其余形状参数沿用探针默认值。设备号为 0，每尺寸每轮在独立进程中预热一组后采 9 组，轮换四模式发射次序。初次扫描的宿主源码对行数还有 1024 的编译期上限，扩展至 320 KiB 时移除了该上限，运行目录保留两版 SHA-256。从仓库根目录可复算全部系数和误差。

```bash
python3 worlds/mlu/tasks/g2s-trans/analyze.py size-sweep worlds/mlu/tasks/g2s-trans/runs/2026-12-03-s2n-size
```

### 单 IPU 的转置周期与有效字节数

对相同 40 个尺寸使用 `cnperf-cli record --pmu --events tp_core__mv_inst_cycles`。对每个尺寸做两轮采集，循环次数分别为 1500 和 2200。每轮跳过预热后，检查五对 transpose/empty 的全核计数。每对只有 core 0 的 MV 事件有差值，取该差值除以循环次数。两轮共 400 对样本的逐对净周期均符合以下公式，K 为源矩阵 KiB 数。

```text
K = 8              C = 288 MV cycles
K = 16, 24, …, 320  C = 192 + 128 × ceil(K / 16) MV cycles
```

在 16 KiB 整数倍尺寸之间，每新增 16384 个源字节多出 128 个 MV 周期，边际效率为 128 B/MV cycle。整块平均效率为 `1024 × K / C`，64 KiB 为 93.09 B/MV cycle。192 是给定指令、布局与实验协议下的周期截距。其内部来源与独立指令的流水启动间隔仍待测量。[逐次配对计数](runs/2026-12-03-s2n-size/pmu-pairs.csv) · [各尺寸的周期与效率](runs/2026-12-03-s2n-size/pmu-summary.csv)
