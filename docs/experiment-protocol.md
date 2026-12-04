# 实验协议

新建或恢复任务时，先读[顶层设计与共同上下文](concept.md)，据此选择先验、设计对照并评价结论。

每轮先冻结任务、候选、预算、数据划分、阈值与停止条件。记录代码提交、环境、随机种子及模型版本。按形状族和采集会话划分训练、校准与最终测试，避免把同一配置的重复样本跨集合。用另一个独立确认批次复测最终候选。

原始数据采用每次测量一条记录，建议字段为 run_id、split、seed、device、driver、toolchain、code_commit、model_version、shape、dtype、configuration、measurement_mode、repeat、runtime_us、metrics、metric_status、correctness、status。预测在测量前写入独立记录，以 run_id 关联。保留失败行、测量条件与排除理由，计数器缺失使用 null 与原因字段。

同一可行空间内比较随机搜索、仅运行时间的代价模型、冻结规则模型、E² 与 E² 去除 AI 的版本。小空间用枚举做参考，大空间用独立复测的最佳已知值作参考。预算同时报告实测次数、含计数器重放的执行次数和总耗时。比较确认后的运行时间、参考后悔值、排序误差、预测覆盖率、错误报警率、失效检出延迟及校准样本成本。通过模拟注入已知规则变化来度量定位准确率，真实设备上报告证据支持的解释与仍可竞争的假设。

具体参数和值在预试验后冻结，参数选择过程随实验记录保存。

- [Explore 前的硬件先验小实验](../worlds/mlu/tasks/instruction-timing/README.md)

- [GPU GEMM](../worlds/gpu/tasks/gemm/README.md)
- [MLU 分块转置与累加](../worlds/mlu/tasks/mv-simd/README.md)
- [MLU692 单 IPU 的 G2S 与 S2N 转置](../worlds/mlu/tasks/g2s-trans/README.md)
