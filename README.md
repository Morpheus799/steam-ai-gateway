# steam-ai-gateway

基于 FastAPI 的 Steam 游戏内 AI 网关服务，位于游戏客户端与上游大语言模型供应商之间，提供 Steam 身份鉴权、多协议模型路由、动态游戏插件托管、多模态校验、限流计费、多模式上下文管理与管理后台能力。

完整系统设计见 [docs/design.md](docs/design.md)。

## 核心功能

1. **Steam 身份鉴权与单活令牌**：校验 Steam 客户端票据与 `AppID` 归属并签发短效单活玩家 JWT，换票后旧令牌失效（正在进行的流式传输结束后回收）。调试阶段支持针对 `AppID=480` 的模拟登录白名单，且不影响真实 Steam 票据校验。
2. **三协议多渠道路由与计费**：仅接入 `openai`、`anthropic`、`gemini` 三种上游协议，按模型别名、优先级与权重分发请求，支持渠道级限流与故障自动切换。同步核算非流式与流式调用的 Token 用量与美元费用。
3. **动态游戏插件托管**：加载 `plugins/` 目录下的 `.py` 与 `.zip` 插件，支持后台上传、热重载与失败回滚。网关向插件提供受控的模型槽位与会话访问接口。
4. **多模态输入校验**：游戏接口同时支持 JSON（Base64）与 `multipart/form-data` 文件上传，按槽位声明校验图片与音频的格式、数量及体积上限，拒绝外部 URL。
5. **上下文管理、限流与封禁**：上下文模式由插件槽位声明，支持无状态、服务端 Redis 会话与客户端加密回传三种模式。内置全局与槽位级限流、玩家费用额度上限及封禁黑名单同步。
6. **双管理后台与日志观测**：内置 WebUI 管理控制台（`/ui`，支持看板、渠道、插件、玩家 Steam 资料与封禁、日志查询与系统设置）及 SQLAdmin 数据表视图（`/admin`），支持自定义管理路径前缀与 `X-Request-ID` 脱敏日志。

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
│   ├── schemas/                          # Pydantic 请求与响应模型
│   ├── services/                         # 鉴权、网关编排、限流、配额、会话与封禁
│   └── main.py                           # 应用工厂与生命周期管理
├── web/                                  # React + Vite + TypeScript 管理控制台源码
├── .env.example                          # 环境变量模板与默认值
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
| `/api/admin/*` | 管理员 JWT | 统计看板、渠道、插件、玩家与封禁、日志及系统设置 |

## 插件开发

详见 [skills/steam-ai-gateway-plugin/SKILL.md](skills/steam-ai-gateway-plugin/SKILL.md)。

## 校验与测试

```powershell
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
```
