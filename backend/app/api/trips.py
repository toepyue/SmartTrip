"""行程 CRUD 路由（P3 负责，UC-01/02/11）。

- POST   /api/v1/trips                      创建行程 + 解析自然语言目标
- POST   /api/v1/trips/{id}/inputs/confirm  确认并保存输入版本
- POST   /api/v1/trips/{id}/consent         更新日历/模型授权
- GET    /api/v1/trips                      列出会话拥有的行程
- DELETE /api/v1/trips/{id}                 级联删除行程
"""
