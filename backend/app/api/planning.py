"""规划运行路由（P3 负责，UC-03/04/07/12）。

- GET  /api/v1/trips/{id}/options                搜索候选选项（最多 3 个/类）
- POST /api/v1/trips/{id}/runs/generate          启动生成运行
- POST /api/v1/trips/{id}/runs/replan            启动重规划
- GET  /api/v1/trips/{id}/runs/{run_id}          轮询运行状态
- POST /api/v1/trips/{id}/runs/{run_id}/stop     中止运行
"""
