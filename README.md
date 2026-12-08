# steam-ai-gateway

基于 FastAPI 的 Steam 游戏内 AI 网关服务，位于游戏客户端与上游大语言模型供应商之间，承担 Steam 身份鉴权、多协议模型路由、动态游戏插件编排、多模态输入校验、限流计费、服务端会话托管与管理后台能力。

完整系统设计见 [docs/design.md](docs/design.md)。

## 核心功能

1. **Steam 身份鉴权与玩家隔离**：通过 Steam Web API（`ISteamUserAuth/AuthenticateUserTicket/v1/`）校验客户端票据与 `AppID` 所有权，按 `(app_id, steam_id)` 建档并签发短效玩家 JWT；调试测试支持 `AUTH_MOCK_MODE` 与 `AUTH_MOCK_ALLOWED_STEAM_IDS`（`mock:<steam_id>` 票据限定于 `AppID=480`，可访问所有允许 `AppID=480` 且已启用的插件，同时在配置 `STEAM_WEB_API_KEY` 时不影响真实 Steam 票据校验）。
2. **三协议多渠道路由与计费**：基于 `any-llm-sdk` 仅接入 `openai`、`anthropic`、`gemini` 三种上游协议。路由器按 `model_alias` 分组、按 `priority` 升序分层、层内按 `weight` 加权随机分发，支持 60 秒单渠道 RPM/TPM 滑窗限流、上游异常冷却、自动故障切换、参数自适应降级与缓存，并按渠道配置的每百万 Token 单价核算非流式与流式美元费用。
3. **动态插件托管与安全热重载**：扫描 `plugins/` 目录下的 `.zip` 与 `.py` 插件，支持 SHA-256 增量重载、失败回滚、Zip 路径穿越与解压体积防护及插件图标缓存；向插件提供受控的 `ctx.llm`、`ctx.session_store`、`ctx.plugin_settings`、`BaseGamePlugin` 及通用 JSON 解析与清洗工具。
4. **多模态输入校验**：`POST /api/game/{plugin_name}` 同时支持 `application/json`（Base64）与 `multipart/form-data`（文件上传），按槽位声明强制校验图片与音频的格式白名单、魔数头、数量与字节上限，并拒绝外部 URL。
5. **限流、配额、双模式上下文托管与封禁同步**：基于 Redis 实现全局与槽位级 RPM/TPM 限流、重复输入自动冷却、并发美元配额预占、服务端多轮会话托管，以及由槽位声明的客户端加密回传上下文模式（`zlib` + `AES-256-GCM`，支持多密钥轮换与可选数据库防回滚哈希校验），并提供数据库与 Redis 同步的玩家封禁管理。
6. **双管理后台与可观测性**：FastAPI 单进程托管静态 WebUI 控制台（`/ui`，支持总览看板、渠道 CRUD 与连通性探测、插件与槽位配置、玩家限额封禁、调用与审计日志检索）以及 SQLAdmin 底层数据表视图（`/admin`），支持通过 `ADMIN_PATH_PREFIX` 设置访问前缀；请求中间件统一注入 `X-Request-ID` 并输出脱敏单行 JSON 日志。

## 目录结构

```text
steam-ai-gateway/
├── alembic/                              # 数据库迁移脚本
├── docs/design.md                        # 系统设计文档
├── plugins/                              # 动态插件目录（默认附带 sample_npc 示例）
├── scripts/pack_plugin.py                # 插件目录打包脚本
├── skills/steam-ai-gateway-plugin/       # 面向 AI 编程助手的插件开发 Skill
├── src/steam_ai_gateway/                 # FastAPI 后端源码
│   ├── admin/                            # SQLAdmin 认证与数据表视图
│   ├── api/                              # health / auth / game / admin 路由
│   ├── clients/                          # Steam 客户端、三协议适配与多渠道路由
│   ├── core/                             # 配置、异常、JWT、脱敏日志、媒体校验
│   ├── db/                               # 异步数据库引擎与 Redis 客户端
│   ├── models/                           # ORM 数据模型
│   ├── plugins_core/                     # 插件契约、基类、通用工具与增量注册表
│   ├── repositories/                     # 数据仓储与统计聚合查询
│   ├── schemas/                          # Pydantic 严格请求与响应模型
│   ├── services/                         # 鉴权、网关编排、限流、配额、会话与封禁
│   └── main.py                           # 应用工厂与生命周期管理
├── web/                                  # React + Vite + TypeScript 管理控制台源码
├── .env.example                          # 完整环境变量模板与默认值
└── pyproject.toml
```

## 快速启动

环境要求：Python `3.13`（`>=3.13,<3.14`）与 [uv](https://docs.astral.sh/uv/)；构建 WebUI 控制台需要 Node.js 与 `pnpm`。

1. 安装依赖并初始化配置文件（完整配置项见 [.env.example](.env.example)）：

   ```powershell
   uv sync
   Copy-Item .env.example .env
   ```

   本地无外部依赖调试可在 `.env` 中开启 `AUTH_MOCK_MODE=true`、`LLM_MOCK_MODE=true` 与 `REDIS_USE_FAKE=true`。若生产环境使用 PostgreSQL，需额外执行 `uv add asyncpg`。

2. 执行数据库迁移并按需构建前端控制台：

   ```powershell
   uv run alembic upgrade head
   pnpm --dir web install
   pnpm --dir web build
   ```

3. 启动服务：

   ```powershell
   uv run uvicorn steam_ai_gateway.main:app --host 127.0.0.1 --port 8000 --reload
   ```

默认访问地址（配置 `ADMIN_PATH_PREFIX` 时，管理页面路径自动附加 `/<ADMIN_PATH_PREFIX>` 前缀）：

- 健康检查：`http://127.0.0.1:8000/healthz`
- WebUI 管理控制台：`http://127.0.0.1:8000/ui`
- SQLAdmin 数据表管理：`http://127.0.0.1:8000/admin`

## 核心接口概览

| 接口路径 | 鉴权方式 | 说明 |
| :--- | :--- | :--- |
| `GET /healthz` | 无 | 存活探针 |
| `POST /api/auth/steam`、`GET /api/auth/me` | 无 / 玩家 JWT | Steam 票据换取玩家 JWT 与身份查询 |
| `POST /api/game/{plugin_name}` | 玩家 JWT | 调用游戏插件（JSON 或 `multipart/form-data`，`stream=true` 时返回 SSE） |
| `POST /api/game/{plugin_name}/sessions`、`DELETE .../sessions/{session_id}` | 玩家 JWT | 服务端会话创建与释放（作用于声明 `server_session` 的槽位，多槽位时通过 `?slot=<slot>` 指定） |
| `POST /api/admin/auth/login`、`GET /api/admin/auth/me` | 无 / 管理员 JWT | 管理员登录与身份校验 |
| `/api/admin/*` | 管理员 JWT | 统计看板、渠道管理与探测、插件重扫与图标、玩家与封禁、日志查询 |

## 插件开发

详见本仓库附带的skill。

## 校验、测试与生产注意事项

```powershell
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
```