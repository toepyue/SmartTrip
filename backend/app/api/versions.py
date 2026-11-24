"""行程版本路由（P4 负责，UC-06/08/09）。

- GET  /api/v1/trips/{id}/versions/{ver_id}            查看方案与证据
- POST /api/v1/trips/{id}/versions/{ver_id}/accept     原子化接受（乐观锁+幂等）
- POST /api/v1/trips/{id}/versions/{ver_id}/reject     拒绝
- GET  /api/v1/trips/{id}/versions/{ver_id}/export     导出 HTML/ICS
"""
