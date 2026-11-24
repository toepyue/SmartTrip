# SmartTrip 协作指南

谢智行作为项目经理维护进度和验收标准。唐独彪、孙琮贺、王华川按[团队分工](docs/04-team-responsibilities.md)开发和测试各自的模块，通过短期分支提交后合入 `main`。每个里程碑由开发负责人提交测试结果与演示证据，谢智行按[开发计划](docs/05-development-plan.md)记录验收结论并跟进未通过项。

## 为什么不用 GitHub Issue 分配

- **模块边界清晰**：三份契约文件（`schemas.py`、`smarttrip.ts`、`tokyo.json`）已经把每个人的输入输出界定清楚，不需要 Issue 来反复对齐任务。
- **任务稳定**：12 个用例在 SRS 中一次定稿，不随开发频繁增删，分工表 + 开发计划足够跟踪。
- **重流程收益低**：维护 Issue 的编号、关联、状态会消耗本可用在实现上的时间。

因此任务清单直接写在[开发计划](docs/05-development-plan.md)里，进度在组会同步，不引入 Issue 分配机制。

## 开分支和提交

分支名用 `类型/模块-短描述`。短描述以小写英文字母开头，其余只用小写字母、数字和单个连字符。

| 工作 | 分支示例 | 提交前缀 |
|---|---|---|
| 新功能 | `feature/calculation-budget` | `feat:` |
| 缺陷修复 | `fix/api-accept-conflict` | `fix:` |
| 文档 | `docs/plan-milestones` | `docs:` |
| 测试 | `test/acceptance-suite` | `test:` |
| 重构 | `refactor/orchestrator-loop` | `refactor:` |
| 构建/依赖/配置 | `chore/project-scaffold` | `chore:` |

从干净工作区和最新主线开始：

```sh
git fetch origin
git switch --no-track -c feature/calculation-budget origin/main
# 完成并检查改动后推送
git push -u origin HEAD
```

提交信息格式 `类型(模块): 做了什么`，一次提交只做一件事。**禁止对 `main` 强推。**

## 合并规则

- 合并前本地必须通过：

  ```sh
  cd backend && .venv/bin/pytest
  cd frontend && pnpm run build
  ```

- 涉及模块核心逻辑时，该模块负责人需过目确认；契约改动必须通知对应使用方（见[分工文档](docs/04-team-responsibilities.md)的契约纪律）。
- 使用 **Squash and merge** 保持主线性；合并后删除任务分支。
- 主干保护与 CI **当前尚未配置**。在此之前，上述两条命令就是门禁，由合并人确认执行结果，不写"应该能过"。

## 本地环境与依赖

- 前端统一使用 **pnpm** 安装依赖（`pnpm install`），不要混用 npm 或 yarn。
- 仓库只保留 `pnpm-lock.yaml`；`package-lock.json`、`yarn.lock` 不要提交，避免多套包管理器产生的锁文件相互冲突。
- 后端统一使用 `backend/.venv` 虚拟环境，依赖版本以 `pyproject.toml` 为准。

## 不要提交的东西

- `.env`、密钥、令牌、真实个人信息；只用 `tokyo.json` 这类合成演示数据。
- `node_modules/`、`.venv/`、`dist/`、`*.db`、`.DS_Store`、`package-lock.json`、`yarn.lock`（已在 `.gitignore` 中）。
- 与本分支无关的格式化改动，避免评审噪声。

## 文档同步

文档只记录真实状态：未实现写"待实现"，未测指标写"待实测"。完成一个里程碑时更新[开发计划](docs/05-development-plan.md)对应检查点；契约变化时同步修改[数据与 API 契约](docs/03-data-and-api-contracts.md)。
