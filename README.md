# Explore–Explode (E²)

E² 研究一个闭环：当硬件行为只被部分了解、已有文档也可能失准时，能否通过实验建立一个适用范围明确的规则模型，在其中优化特定计算，并用真实观测判断何时需要重新探索？

1. **Explore** 从文档与体系结构知识提出可反驳的假设，通过受控实验与运行时间、性能监控计数器（PMU）更新模型。
2. **Explode** 在冻结版本的规则模型中搜索同语义、同精度要求的实现，输出候选、最优性依据与可检验的观测预测。
3. **验证** 实测候选。遇到可重复的预测偏差时，以对照实验定位测量条件、参数漂移或缺失规则，并将证据反馈给 Explore。

首个载体为 GPU GEMM。本仓库当前是研究协议与实施计划，尚无 GPU 实测结果。按 [研究定位](docs/concept.md)、[数学框架](docs/formulation.md)、[相关工作](docs/literature.md)、[实验协议](experiments/README.md)、[GPU/GEMM 方案](experiments/gemm/README.md) 阅读。[路线图](ROADMAP.md) 列出各阶段验收条件。
