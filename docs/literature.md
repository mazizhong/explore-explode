# 相关工作与阅读边界

| 资料 | 与 E² 的关系及适用边界 |
| --- | --- |
| [Abel 与 Reineke，uops.info，ASPLOS 2019](https://www.uops.info/paper.html) | 自动化微基准可测量指令延迟、吞吐和端口使用。研究对象是 Intel CPU，GPU 需要自己的可观测量和对照。 |
| [Jia 等，Dissecting the NVIDIA Volta GPU Architecture via Microbenchmarking，2018](https://arxiv.org/abs/1804.06826) | 用 GPU 微基准推断架构行为。Volta 的具体测量结论不能直接用作 RTX 4090 的规则。该引用为预印本。 |
| [Rainforth 等，Modern Bayesian Experimental Design](https://arxiv.org/abs/2302.14545) | 综述如何用预期效用来选择实验。信息增益取决于候选模型与观测假设，需评估错误先验下的表现。 |
| [Schmidt 与 Lipson，Distilling Free-Form Natural Laws from Experimental Data，Science 2009](https://pdodds.w3.uvm.edu/files/papers/others/2009/schmidt2009a.pdf#page=2) | 从数据搜索解析关系，为规则候选生成提供先例。找到可拟合关系后仍需对照实验区分竞争解释。 |
| [Zheng 等，Ansor，OSDI 2020](https://www.usenix.org/conference/osdi20/presentation/zheng) | 用分层生成、进化搜索和学习型代价模型优化张量程序。用于设计调优基线，比较时匹配搜索空间或明确报告差异。 |
| [NVIDIA，CUTLASS Efficient GEMM](https://docs.nvidia.com/cutlass/latest/media/docs/cpp/efficient_gemm.html) 与 [Triton GEMM 教程](https://triton-lang.org/main/getting-started/tutorials/03-matrix-multiplication.html) | 两种可实现的分块和调度参考，锁定环境与源码版本后再比较。 |
| [NVIDIA，Nsight Compute Profiling Guide](https://docs.nvidia.com/nsight-compute/ProfilingGuide/index.html) | 指标、重放、开销和分析条件的操作参考。指标按设备与权限实测确认。 |

后续文献核查重点为系统辨识中的模型失配、序贯变点检测、双重控制，以及已有调优系统在计数器验证失败后重新选择诊断实验的机制。目前的资料用于定位与设计对照，创新性仍待专项核查。
