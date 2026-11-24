"""REST 路由层。P1 维护计算与规划，P2 维护行程与会话归属校验，P4 维护版本与模拟交接。

接口契约见 docs/03-data-and-api-contracts.md 第 4 节。所有行程相关接口须经 deps 做 X-Session-Id 归属权校验。
"""
