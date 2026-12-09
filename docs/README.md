# SmartTrip 项目文档

运行与测试见[项目 README](../README.md)，分支命名、提交与合并规则见[协作指南](../CONTRIBUTING.md)。任务分工以[四人分工](04-team-responsibilities.md)为准，进度在组会中同步。

第一次开工先读[开发计划](05-development-plan.md)，按[接口对齐文档 v1.3](../SmartTrip_首轮开发接口规范_v1.3.docx)和[东京三例 JSON](examples/tokyo-first-round.json)开发。[协作总图](开发流程图/01-三人协作总图.png)给出三人的交接顺序。

**基线文档**（改动需全组确认）：

| 资料 | 内容 |
|---|---|
| [需求规格 SRS](srs.md) | 12 个用例、业务规则 BR-01～06、非功能指标与验收标准 AT-01～12 |
| [数据与 API 契约](03-data-and-api-contracts.md) | 账号与会话两表、七张行程表、计算和 REST 接口、东京演示夹具 |

**团队协作文档**：

| 资料 | 内容 |
|---|---|
| [项目概述](00-project-brief.md) | 项目简介、目标用户、使用流程、范围与工程决策 |
| [用户角色与用例](01-users-and-use-cases.md) | 角色、12 个用例与验收方向 |
| [技术架构](02-architecture.md) | 模块边界、数据流、运行边界与技术栈 |
| [团队分工](04-team-responsibilities.md) | 项目经理的进度与验收职责、三名开发成员负责的模块、接口与测试 |
| [开发计划](05-development-plan.md) | 四个里程碑、检查点与需求裁剪规则 |
| [风险清单](06-risk-register.md) | 风险、触发信号、应对方式与责任人 |
| [用例验收对照表](01-users-and-use-cases.md#用例清单全部为-must) | UC-01～12 的验收条件及对应 AT 编号 |

> 约定：文档只记录真实发生的状态。未配置的东西写"未配置"，未验证的指标写"待实测"，不把计划写成事实。界面与演示均为英文。
