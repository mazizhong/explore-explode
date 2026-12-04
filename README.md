# Explore–Explode (E²)

E² 研究一个闭环：当硬件行为只被部分了解、已有文档也可能失准时，能否通过实验建立一个适用范围明确的规则模型，在其中优化特定计算，并用真实观测判断何时需要重新探索？

仓库的上层目标是通过实验更新先验，交付经过验证的任务结果、因果解释及其证据，以及仍待解释的观察。见[研究目标与认知闭合](docs/concept.md#总目标)。

进入正式 Explore 前，从[硬件先验](docs/hardware-priors.md)和[单指令小实验](experiments/hardware-priors/README.md)起步，练习从指令、资源和观测建立可检验的时间预测。

新窗口从[硬件规则实验交接](experiments/hardware-priors/STATE.md)恢复。这里记录当前轮次、可复算的证据和下一步。

1. **Explore** 从文档与体系结构知识提出可反驳的假设，通过受控实验与运行时间、性能监控计数器（PMU）更新模型。
2. **Explode** 在冻结版本的规则模型中搜索同语义、同精度要求的实现，输出候选、最优性依据与可检验的观测预测。
3. **验证** 实测候选。遇到可重复的预测偏差时，以对照实验定位测量条件、参数漂移或缺失规则，并将证据反馈给 Explore。

实验载体包括 GPU GEMM 和 [MLU 分块转置与累加](experiments/mlu-mv-simd/README.md)。MLU 已有可运行的 [Explore 硬件空间 v0.1](explore/mlu692/README.md)，GPU 实测待开展。按 [研究定位](docs/concept.md)、[数学框架](docs/formulation.md)、[相关工作](docs/literature.md)、[实验协议](experiments/README.md)、[GPU/GEMM 方案](experiments/gemm/README.md) 阅读。[路线图](ROADMAP.md) 列出各阶段验收条件。
