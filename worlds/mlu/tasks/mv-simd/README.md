# MLU 上的分块转置与累加

新建或恢复任务时，先读[顶层设计与共同上下文](../../../../docs/concept.md)，再读[本世界的先验与任务](../../README.md)，据此选择先验、设计对照并评价结论。

首轮载体为 MLU692-M9（mtp_617）单 IPU 上的 FP16 分块转置与逐元素累加。输入按 32 列切块，每块先在 NRAM 内转置，再按固定顺序累加到对应的逻辑槽。累加次数和输入序列属于任务规格，缓冲深度与同步策略属于实现变量。比较不同缓冲深度前，先用同一输入和固定参考验证逻辑累加结果。首轮只建模 NRAM 内的稳态，设备端计时排除 GDRAM 搬运。

## Explore

[硬件空间 v0.1](../../models/mlu692/README.md) 用现有 `s16` pilot 的指令与计时建立单 IPU 先验，提供同一逻辑槽的逐块同步和 P/V 调度模拟。FP16 是本方案计划验证的任务。

以同一工作区的 `mlu-experiments` 为测量来源。起点为提交 `44e0a49` 下的三个实验。

| 微基准 | 带入模型的量 |
| --- | --- |
| `mv-trans-latency` | 单条 TRANS 等到结果可用的时间，以空 `sync.move` 作配对对照 |
| `mv-trans-pipeline` 的 MV 单流 | 独立 TRANS 成组提交时的持续完成间隔 |
| `mv-trans-pipeline` 的 SIMD 单流 | 相同数据量和累加次数下的计算服务时间 |

先检验两条竞争解释。第一条是缓冲深度改变 MV 的提前量，收益应随 MV 等待与 SIMD 服务时间之比改变。第二条是收益主要来自不同调度引入的 P/V、循环或缓冲槽开销。固定字节数，改变每份数据的累加次数，观察深度收益是否随着 SIMD 时间增加而收敛。用每条同步的 MV、批量 MV 和 SIMD 单流作为对照，检查设备汇编中的指令与同步。仅凭整 kernel 的 MV 周期无法确定单条 TRANS 的发射时刻。

参考实验中，16 KiB、每份累加 4 次时，两缓冲和三缓冲分别为 259.3 和 192.7 ns/份。8 KiB、7 次时两种深度均约 310 ns/份。这些数据已经用于提出假设，归入探索数据。SIMD PMU 事件曾读出零值，首轮将其标为不可用，记录事件名和原因，以 SIMD 单流计时和汇编校验工作量。

## Explode 与验证

1. 对每个固定工作负载，枚举逐块同步、两缓冲 P/V 和三缓冲 P/V。逐块同步候选需要补齐与流水候选相同的计算和输出校验。现有 MV 单流和 SIMD 单流只测流水的一部分，用于拟合与诊断。现有 P/V 基准在物理槽内累加，改变槽数会改变累加分组。进入同语义选优前，需固定逻辑累加槽数，将它与物理流水缓冲深度解耦。
2. 使用首条完成延迟、MV 完成间隔、SIMD 服务时间和有限缓冲深度建立时序模型，显式记录同步和循环成本。对每个候选检查 NRAM 占用和槽位依赖。冻结版本后，先写入每份稳态耗时、MV 周期变化方向或区间、候选排序以及最优性依据，再上卡采集。
3. 在 8、16、32 KiB 和多个计算强度上预试验。冻结时按工作负载和会话留出配置与最终确认批次。各配置测多个循环长度，用设备端总时间对份数的斜率估算稳态时间。计时与 cnperf 分开执行，以相同配置关联。独立会话复测稳定对照与排序异常的候选。
4. 如果失配集中在计算较轻的配置，优先做固定计算量的缓冲深度对照，核查提前量和同步成本。对照也漂移时先检查频率、负载和测量协议。记录新证据，再更新模型。用同等实测预算比较随机搜索、仅时间模型和冻结规则模型，报告确认后的性能与选优后悔值。

## 复跑 Explore 微基准

在工作区的 `mlu-experiments/` 中执行。下列命令复跑 16 KiB、4 次累加的初始对照。完整尺寸扫掠和 cnperf 采集命令见该仓库的 `experiments/mv-trans-pipeline/README.md`。

```bash
mkdir -p .env/build
./env/with-neuware.sh bash -c 'cncc -std=c++17 -O3 --bang-mlu-arch=mtp_617 -I"$NEUWARE_HOME/include" -L"$NEUWARE_HOME/lib64" experiments/mv-trans-pipeline/bench.mlu -lcnrt -lstdc++ -o .env/build/e2-mv-trans-pipeline'
for tiles in 960 1920 3840; do
    for spec in 'mv 1' 'mv 8' 'simd 3' 'pv 2' 'pv 3'; do
        read -r mode slots <<< "$spec"
        timeout 10 ./env/with-neuware.sh .env/build/e2-mv-trans-pipeline "$mode" "$slots" 16384 "$tiles" 4 7
    done
done
```
