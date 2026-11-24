"""ORM 数据模型（P2 负责实现）。

按 docs/04_architecture_and_api_contracts.md 第 2 节定义的六张表：
  1. trips                   行程主表
  2. trip_input_versions     版本化用户输入
  3. evidence_snapshots      证据快照
  4. itinerary_versions      行程版本
  5. agent_runs              Agent 运行记录
  6. simulation_receipts     本地模拟回执
  7. audit_logs              最小化审计日志

打地基阶段暂为空：导入 Base 供 database.py 使用。P2 开始后在此定义模型，
并在 database.py 中调用 Base.metadata.create_all(engine) 建表。
"""
from app.db.database import Base  # noqa: F401  # 复用基类，避免循环引用

__all__ = ["Base"]
