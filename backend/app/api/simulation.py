"""模拟交接路由（P3 负责，UC-10）。

- POST /api/v1/trips/{id}/simulations  幂等创建本地模拟回执（actual_charge="0.00"）
零真实财务影响；重复点击幂等（Idempotency-Key）。
"""
