"""可选 LLM 规划器（P3 负责，里程碑 4 再做）。

仅在 model_consent=True 且配置 API Key 时启用；发送前须经 privacy 脱敏。
失败或未配置时无缝降级到 deterministic_planner。
"""
