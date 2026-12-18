# SmartTrip

一个旅行规划智能体（Agent）：在预算、时间、固定日程与偏好约束下，生成、确定性校验并安全重规划"有据可查（evidence-backed）"的行程，同时始终将决策权保留在用户手中。

> 系统分析与设计 · 第 10 组
> 成员：谢智行 · 孙琮贺 · 唐独彪 · 王华川

## 快速开始

### 后端（FastAPI + SQLite + pytest）

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest          # 跑测试
uvicorn app.main:app --reload   # 启动，访问 http://127.0.0.1:8000/health
```

### 开启 LIVE 真实第三方 API（可选，默认走 MOCK）

未配置 `.env` 时后端默认运行在 **MOCK 演示模式**（日常开发和 `pytest` 无需任何密钥）。如需调用 DeepSeek / Ignav / Hotelbeds 真实接口：

1. 将团队私下共享的 `.env` 放到 `backend/.env`（可参考 `backend/.env.example`），并确认 `SMARTTRIP_LIVE=1`。
2. 将 Hotelbeds mTLS 客户端证书（`.crt` 或 `.pem`）和私钥（`.key`）放到 `backend/secrets/` 目录。
3. 在 `backend/.env` 中将证书路径设为相对路径（支持从任意目录启动，Mac / Windows 通用）：
   ```env
   HOTELBEDS_CLIENT_CERT_PATH=secrets/hotelbeds_client.crt
   HOTELBEDS_CLIENT_KEY_PATH=secrets/hotelbeds_client.key
   ```
   > `.env`、`secrets/`、`*.key`、`*.pem`、`*.crt` 均已加入 `.gitignore`，切勿强制提交到 Git。

### 前端（Vite + React + TS + Tailwind）

```bash
cd frontend
npm install
npm run dev     # 开发服务器 http://localhost:5173
npm run build   # 生产构建
```

## 实时航班规划

登录后打开 **Flight chat**，助手使用英文回复，支持中文和英文输入。用一句话告诉旅行规划助手你的需求，例如「下个月 18 日从上海去纽约，22 日返回，优先便宜的航班」。助手会追问缺少的信息，自动查找两个方向的实时航班，按直飞、往返机票预算或中转偏好筛选，再由 DeepSeek 从已核实的组合中选择行程。发送时页面会说明需求将交给 DeepSeek 处理。结果页展示每段航班、当地时间、人民币报价及观测时间。

Flight chat 需要 `DEEPSEEK_API_KEY`，可选 `DEEPSEEK_MODEL`（默认 `deepseek-flash`）。航班数据优先使用已配置的 SerpApi（`SERPAPI_API_KEY`）查询两张单程票。没有配置 SerpApi 时，开启 `SMARTTRIP_LIVE=1` 并设置 `IGNAV_API_KEY` 即可查询 Ignav 往返票，无需酒店密钥。往返报价只计一次，外币按实时汇率折算人民币后参与比价。所有密钥仅配置在后端。实时航班入口只查询报价；东京的住宿、路线、缩短通勤演示在 `/trips/demo`。本地仅前端演示可设置 `VITE_USE_MOCK=true`。

## 个人账号

启动前后端后访问前端首页。首次使用选择 **Create an account**，以后用同一用户名和密码登录。可用中文、英文字母、数字、下划线作为用户名（3–32 个字符），密码为 10–128 个字符。新账号的 **My trips** 为空。点击历史行程旁的垃圾桶并确认 **Delete trip**，将永久删除该行程、全部版本和关联对话。右上角 **Sign out** 可退出。会话有效期为七天，刷新页面或重新登录仍使用同一个账号。

**New trip** 和 **Flight chat** 均不设行程天数上限。首尾两天都计入行程，结束日期不能早于开始日期。实际航班和酒店仍受供应商可查询日期与库存限制。

## 目录结构

```
docs/       项目文档（入口：docs/README.md；SRS、契约、分工、开发计划、风险、验收）
backend/    FastAPI 后端（calculation 计算内核 / adapters 夹具 / agent 编排 / api 路由）
frontend/   React 前端（四个核心页面）
CLAUDE.md   开发规范与硬性业务规则（动手前必读）
```

## 团队分工

| 成员 | 角色 | 主要职责 |
|---|---|---|
| 谢智行 | 项目经理 | 排定里程碑、跟踪进度与阻塞，维护验收标准，组织演示并记录验收结论 |
| 唐独彪 | P1 计算与编排 | 外部服务适配器（航班、酒店等）、计算内核、Agent 编排、计算与规划接口、模型调用前脱敏及相应测试 |
| 孙琮贺 | P2 数据与行程 | 数据库、东京原始样例、行程接口、会话隔离与路由挂载，编写端到端验收和安全测试 |
| 王华川 | P4 前端与版本交付 | 前端页面与 API 客户端、版本查看与接受、HTML/ICS 导出、模拟回执及相应测试 |

模块负责人提交实现、测试结果和演示证据。谢智行依据约定的标准组织验收，跟踪未通过项直至复验。详见[团队分工](docs/04-team-responsibilities.md)和[里程碑计划](docs/05-development-plan.md)。

**契约文件（全组唯一交集，改动需同步）：**
1. `backend/app/calculation/schemas.py` — 计算 API 输入输出契约
2. `docs/03-data-and-api-contracts.md` 第 4 节 + `frontend/src/types/smarttrip.ts` — REST 接口契约
3. `backend/app/adapters/fixtures/tokyo.json` — 演示数据集
