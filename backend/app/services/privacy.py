"""隐私脱敏器（P3 负责）。

调用 LLM 前剥离 PII（姓名、会议标题、参会人、邮箱、证件、支付信息、
精确住址），并校验 trip.model_consent == True（NFR-A6）。
"""
