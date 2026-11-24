"""AgentOrchestrator（P1 负责）。

串起 理解 -> 规划 -> 执行(适配器) -> 观察 -> 校验(计算API) -> 提议 的循环，
在每个动作前校验 RunEnvelope 限额，支持 Stop 中止与迟到结果丢弃（UC-12）。
"""
