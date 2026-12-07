# steam-ai-gateway

基于 FastAPI 的 Steam 游戏内 AI 网关服务，位于游戏客户端与上游大语言模型供应商之间，承担 Steam 身份鉴权、动态插件编排、多协议模型路由、多模态输入校验、限流封禁、服务端会话托管、管理后台与统计看板接口。

详细架构与设计约束见 [docs/design.md](docs/design.md)。

---

## 核心功能

1. **Steam 鉴权与玩家隔离**：调用 Steam Web API (`ISteamUserAuth/AuthenticateUserTicket/v1/`) 校验客户端票据与 `AppID` 所有权，在本地 `players` 表以 `(app_id, steam_id)` 联合唯一约束幂等建档并签发短效玩家 JWT。
2. **自描述动态插件（`.zip` 与 `.py` 双形态）与增量重载**：启动时同时扫描 `plugins/*.zip`（包含 `main.py`、可选 `icon.ico`/`icon.png`、辅助子模块与数据文件）与 `plugins/*.py` 并自动同步至数据库；支持整文件 SHA-256 哈希增量重载、Zip Slip 与 Zip Bomb 防护、隔离包命名空间加载、图标缓存展示以及失败整体回滚。
3. **三协议原生适配器与自研多渠道路由**：基于 `httpx.AsyncClient` 实现 OpenAI Chat Completions（默认）、Anthropic Messages 与 Google Gemini 三套原生协议适配器；`LLMRouterService` 按 `model_alias` 分组、按 `priority` 升序分层、层内按 `weight` 加权随机分发，支持 60 秒单渠道 RPM/TPM 滑窗限流、上游异常冷却与自动故障切换，并按渠道配置的每百万 Token 单价核算非流式与流式美元费用。
4. **多模态图片与音频输入**：`POST /api/game/{plugin_name}` 同时支持 `application/json`（内联 Base64）与 `multipart/form-data`（二进制文件上传）；网关强制校验槽位模态声明（`supports_image`、`supports_audio`）、MIME 与音频格式白名单、二进制魔数头、媒体数量与字节上限，并拒绝外部 URL 防止 SSRF；会话历史与抽样审计仅保存文本与媒体摘要，不写入原始 Base64。
5. **限流、槽位风控透传、会话托管与封禁同步**：基于 Redis 滑动窗口限制全局及按槽位 RPM/TPM 与重复输入自动冷却；通过 `plugin_llm_bindings.risk_config` 向插件透传槽位级自定义规则字典（`ctx.slot_configs`）；提供受 4 项硬上限约束的服务端 Redis 会话存储（空闲 TTL、绝对最长寿命、最大历史/累计轮数与 64 KiB 容量、单玩家并发会话数）；`BanService` 同步维护数据库封禁记录与 Redis 黑名单。
6. **双管理后台（独立 WebUI 控制台 + SQLAdmin）**：
   - 独立 WebUI 控制台构建为纯静态产物（`web/dist`）并由 FastAPI 主进程托管于 `/ui`，采用独立管理员 JWT 鉴权，支持默认跟随操作系统主题（无系统偏好时默认深色）与顶栏手动切换，提供总览看板、模型渠道池、插件与槽位配置、玩家限额与封禁、调用与审计日志及多槽位 `request_id` 链路追踪。
   - 保留 `SQLAdmin` 挂载于 `/admin`，使用独立会话认证查看与编辑 7 张底层业务表。
7. **管理员 REST API 与结构化日志**：在独立管理员 JWT 鉴权保护下提供统计聚合、模型渠道 CRUD 与连通性探测、插件与槽位配置、玩家与封禁管理以及分页日志查询接口；HTTP 中间件注入 `X-Request-ID` 并输出脱敏单行 JSON 日志。

---

## 目录结构

```text
steam-ai-gateway/
├── alembic/                       # 数据库迁移脚本与环境配置
├── docs/
│   └── design.md                  # 系统设计文档
├── plugins/
│   ├── _sample_npc_src/           # 示例压缩包插件源码（_ 开头不直接加载）
│   └── sample_npc.zip             # 示例多槽位、多模态与图标插件包
├── scripts/
│   └── pack_plugin.py             # 插件目录打包为 .zip 的工具脚本
├── src/steam_ai_gateway/
│   ├── admin/                     # SQLAdmin 认证与 7 张业务表管理视图
│   ├── api/                       # FastAPI 路由（health / auth / game / admin）
│   ├── clients/                   # Steam 客户端、三协议适配器与多渠道路由器
│   ├── core/                      # 配置、异常、JWT 安全、脱敏 JSON 日志、媒体校验
│   ├── db/                        # SQLAlchemy 异步引擎与 Redis 客户端构造
│   ├── models/                    # 7 张业务表 ORM 模型
│   ├── plugins_core/              # 插件契约定义与 SHA-256 增量注册表
│   ├── repositories/              # 数据库仓储与统计聚合查询
│   ├── schemas/                   # Pydantic 严格请求/响应模型
│   ├── services/                  # 鉴权、网关编排、限流、会话托管与封禁服务
│   └── main.py                    # 应用工厂、lifespan 与中间件装配
├── web/                           # React + Vite + TypeScript 独立管理控制台前端
├── .env.example                   # 环境变量模板
├── alembic.ini
└── pyproject.toml
```

---

## 环境要求与本地启动

- Python `3.13`（`>=3.13,<3.14`）
- [uv](https://docs.astral.sh/uv/) 包管理器

### 1. 安装依赖

```powershell
uv sync
```

若生产环境使用 PostgreSQL（`postgresql+asyncpg://...`），需额外安装异步驱动：

```powershell
uv add asyncpg
```

### 2. 配置环境变量

复制 `.env.example` 为 `.env` 并按需修改：

```powershell
Copy-Item .env.example .env
```

本地无需外部 Steam API、上游模型密钥或独立 Redis 实例即可启动调试，可在 `.env` 中设置：

```env
AUTH_MOCK_MODE=true
LLM_MOCK_MODE=true
REDIS_USE_FAKE=true
```

### 3. 初始化数据库

```powershell
uv run alembic upgrade head
```

### 4. 构建 WebUI 控制台（可选，单进程托管于 `/ui`）

需要 Node.js 与 `pnpm`：

```powershell
pnpm --dir web install
pnpm --dir web build
```

若仅进行前端开发调试，可先启动后端服务，再执行 `pnpm --dir web dev`（Vite 自动将 `/api` 与 `/admin` 代理至 `http://127.0.0.1:8000`）。

### 5. 启动服务

```powershell
uv run uvicorn steam_ai_gateway.main:app --host 127.0.0.1 --port 8000 --reload
```

启动后可访问以下地址（若配置了 `ADMIN_PATH_PREFIX`，WebUI 与 SQLAdmin 路径前自动附加 `/<ADMIN_PATH_PREFIX>`；`/docs`、`/redoc` 与 `/openapi.json` 默认关闭隐藏）：
- 健康检查：`http://127.0.0.1:8000/healthz`
- WebUI 管理控制台：`http://127.0.0.1:8000/ui`（默认开发账号 `admin`，密码见 `.env` 中 `ADMIN_PASSWORD`）
- SQLAdmin 底层数据表：`http://127.0.0.1:8000/admin`

---

## 环境变量说明

| 变量名 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `APP_NAME` | `steam-ai-gateway` | 应用名称与后台标题前缀 |
| `APP_ENV` | `dev` | 运行环境：`dev`、`test`、`prod` |
| `DEBUG` | `false` | FastAPI 与 SQLAdmin 调试开关 |
| `HOST` / `PORT` | `127.0.0.1` / `8000` | 服务监听地址与端口 |
| `LOG_LEVEL` | `INFO` | 日志级别：`DEBUG`、`INFO`、`WARNING`、`ERROR`、`CRITICAL` |
| `DB_URL` | `sqlite+aiosqlite:///./data/gateway.db` | SQLAlchemy 异步数据库连接串 |
| `DB_ECHO` | `false` | 是否输出 SQLAlchemy SQL 语句日志 |
| `JWT_SECRET_KEY` | 开发占位值 | 玩家 JWT 签名密钥（`prod` 环境必须修改且不少于 32 字节） |
| `JWT_ALGORITHM` | `HS256` | JWT 签名算法 |
| `JWT_EXPIRE_SECONDS` | `1800` | 玩家 JWT 有效期（秒，范围 `60` 至 `86400`） |
| `STEAM_API_BASE_URL` | `https://partner.steam-api.com` | Steam Web API 基地址 |
| `STEAM_WEB_API_KEY` | 空字符串 | Steam Publisher Web API Key |
| `STEAM_API_TIMEOUT_SECONDS` | `5.0` | Steam Web API 请求超时时间（秒） |
| `AUTH_MOCK_MODE` | `false` | 模拟 Steam 鉴权开关（接受 `mock:<steam_id>` 票据，`prod` 禁止开启） |
| `OUTBOUND_PROXY` | 空 | 可选出站 HTTP 代理地址（网关禁用环境变量自动代理继承） |
| `PLUGINS_DIR` | `plugins` | 动态插件目录路径（同时加载 `.zip` 与 `.py`） |
| `PLUGIN_RUNTIME_DIR` | `data/.plugin_runtime` | `.zip` 插件包安全解压运行目录 |
| `WEBUI_DIST_DIR` | `web/dist` | WebUI 静态构建产物目录（托管于 `/ui`） |
| `LLM_MOCK_MODE` | `false` | 模拟模型响应开关（`prod` 禁止开启） |
| `REDIS_URL` | `redis://127.0.0.1:6379/0` | Redis 连接地址 |
| `REDIS_USE_FAKE` | `true` | 使用内存 `fakeredis` 开关（`prod` 禁止开启） |
| `RATE_LIMIT_RPM_DEFAULT` | `30` | 单玩家每分钟全局请求上限 |
| `RATE_LIMIT_TPM_DEFAULT` | `60000` | 单玩家每分钟全局 Token 上限 |
| `COOLDOWN_STRIKE_THRESHOLD` | `5` | 触发临时自动冷却的连续违规次数阈值 |
| `COOLDOWN_DURATION_SECONDS` | `300` | 自动冷却持续时间（秒） |
| `AUDIT_SAMPLE_RATE` | `0.0` | 对话抽样写入 `audit_logs` 的比例（`0.0` 至 `1.0`） |
| `MAX_IMAGES_PER_REQUEST` | `4` | 单次请求最多允许携带的图片数（`1` 至 `16`） |
| `MAX_IMAGE_BYTES` | `4194304` | 单张图片解码后最大字节数（默认 4 MiB） |
| `MAX_AUDIOS_PER_REQUEST` | `2` | 单次请求最多允许携带的音频数（`1` 至 `8`） |
| `MAX_AUDIO_BYTES` | `8388608` | 单段音频解码后最大字节数（默认 8 MiB） |
| `ADMIN_USERNAME` | `admin` | 管理员用户名 |
| `ADMIN_PASSWORD` | 开发占位值 | 管理员密码（`prod` 环境必须修改） |
| `ADMIN_SESSION_SECRET` | 开发占位值 | 后台会话与管理员 JWT 独立签名密钥（`prod` 必须修改且不少于 32 字节） |
| `ADMIN_JWT_EXPIRE_SECONDS` | `3600` | 管理员 API JWT 有效期（秒，范围 `60` 至 `86400`） |
| `ADMIN_PATH_PREFIX` | 空字符串 | WebUI 与 SQLAdmin 的可选路径前缀（例如 `portal-9x2k` 时挂载至 `/portal-9x2k/ui` 与 `/portal-9x2k/admin`，不影响 `/api/*`） |
| `TRUSTED_PROXY_IPS` | `["127.0.0.1", "::1"]` | 可信反向代理 / 隧道 IP 列表，仅当直连对端命中该列表时采信 `CF-Connecting-IP` 与 `X-Forwarded-For` |
| `ADMIN_LOGIN_MAX_FAILURES` | `5` | 管理员登录（WebUI 与 SQLAdmin 共用）在统计窗口内允许的最大失败次数 |
| `ADMIN_LOGIN_FAIL_WINDOW_SECONDS` | `300` | 管理员登录失败计数的时间窗口（秒） |
| `ADMIN_LOGIN_LOCKOUT_SECONDS` | `900` | 管理员登录触发 IP 锁定的持续时长（秒） |
| `AUTH_IP_RPM_LIMIT` | `60` | `POST /api/auth/steam` 单来源 IP 每分钟最大请求数 |

---

## 核心接口一览

### 1. 基础与玩家鉴权
- `GET /healthz`：存活探针，返回 `{"status": "ok"}`。
- `POST /api/auth/steam`：提交 `{"app_id": 480, "ticket": "...", "identity": null, "plugin_name": null}`（`plugin_name` 可选；传入时校验指定插件存在、支持该 `app_id` 且已启用，未传入时校验该 `app_id` 存在至少 1 个已加载且已启用的插件），返回可访问该 `app_id` 下全部已启用插件的玩家 Bearer JWT。
- `GET /api/auth/me`：携带玩家 `Authorization: Bearer <token>`，返回当前玩家声明信息。

### 2. 游戏插件调用与服务端会话（需玩家 JWT）
- `POST /api/game/{plugin_name}`：
  - 支持 `application/json` 提交业务字段（含 `stream: true/false`、可选 Base64 `images`/`audios`）。
  - 支持 `multipart/form-data` 提交表单字段 `payload`（JSON 字符串）以及文件字段 `images`/`image` 与 `audios`/`audio`。
  - `stream=false` 返回插件 JSON 响应；`stream=true` 返回 `text/event-stream`（`event: delta`、`event: done`、`event: error`）。
- `POST /api/game/{plugin_name}/sessions`：当插件配置 `context_mode="server_session"` 时显式创建会话并返回 `session_id`（HTTP `201`）。
- `DELETE /api/game/{plugin_name}/sessions/{session_id}`：主动释放指定服务端会话。

### 3. 管理后台与看板统计接口
- `GET /admin`：SQLAdmin 管理界面（独立会话 Cookie 认证），管理 `provider_channels`、`plugin_configs`、`plugin_llm_bindings`、`players`、`player_bans`、`usage_logs`、`audit_logs`。
- `POST /api/admin/auth/login`：提交 `{"username": "...", "password": "..."}`，签发独立管理员 JWT（签名密钥与玩家 JWT 隔离）。
- `GET /api/admin/auth/me`：校验管理员 JWT 并返回管理员信息。
- `GET /api/admin/stats/overview`：按 `start_at`、`end_at`、`app_id`、`steam_id`、`plugin_name`、`slot_name`、`model_alias` 聚合总请求数、成功率、Token、美元费用、平均延迟、平均首字延迟 TTFT 与去重活跃玩家数。
- `GET /api/admin/stats/timeseries`：按 `granularity=hour|day` 返回时间序列聚合数据。
- `GET /api/admin/stats/breakdown`：按 `group_by=app_id|steam_id|plugin_name|slot_name|model_alias`、`sort_by=cost|requests|tokens` 与 `limit` 返回分组排行。
- `POST /api/admin/plugins/rescan`：触发插件目录 SHA-256 增量重载并同步数据库，返回 `added`、`updated`、`removed`、`unchanged` 与 `synced_configs`。
- `GET /api/admin/plugins/{plugin_name}/icon`：携带管理员 JWT 获取插件包内的 `icon.ico` 或 `icon.png` 图标字节与 `ETag`（管理后台 `/admin/plugin-config/list` 亦自动展示图标缩略图）。

---

## 上游渠道协议与自定义计费

在 `provider_channels` 中配置上游渠道时，通过 `provider_protocol` 指定转发协议（默认 `openai`）：

| `provider_protocol` | 默认 `api_base` | 多模态输入支持 | 鉴权请求头 |
| :--- | :--- | :--- | :--- |
| `openai` | `https://api.openai.com/v1` | 文本、图片（`image_url` Data URI）、音频（`input_audio`） | `Authorization: Bearer <api_key>` |
| `anthropic` | `https://api.anthropic.com` | 文本、图片（`image` Base64）；音频请求自动跳过并尝试同别名下其他兼容渠道 | `x-api-key` + `anthropic-version: 2023-06-01` |
| `gemini` | `https://generativelanguage.googleapis.com/v1beta` | 文本、图片（`inlineData`）、音频（`inlineData`） | `x-goog-api-key` |

每次非流式与流式调用均按渠道配置的 `input_price_per_1m_usd` 与 `output_price_per_1m_usd` 核算美元费用：

$$\text{cost\_usd} = \frac{\text{prompt\_tokens} \times p_{\text{in}} + \text{completion\_tokens} \times p_{\text{out}}}{1{,}000{,}000}$$

---

## 动态插件开发约定

`plugins/` 目录同时支持两种插件形态（均忽略文件名以 `_` 开头的条目，重名 `manifest.name` 会拒绝加载）：

1. **压缩包插件（`.zip`，推荐）**：根目录包含必需的 `main.py`、可选的 `icon.ico` 或 `icon.png`（上限 256 KiB）以及任意辅助模块与数据文件（如 `helpers/`、`data/`）。可用 `uv run python scripts/pack_plugin.py <source_dir> plugins/<name>.zip` 打包（完整源码示例见 [plugins/_sample_npc_src/](plugins/_sample_npc_src/main.py)）。
2. **单文件插件（`.py`）**：直接放置单个 `.py` 模块便于本地调试。

插件入口（`main.py` 或单文件 `.py`）需导出工厂函数 `create_plugin()` 并返回满足 `GamePlugin` 协议的实例：

1. 声明不可变属性 `manifest: PluginManifest`，明确 `name`、`allowed_app_ids` 与 1 个或多个 `LLMSlotSpec`（含 `supports_stream`、`supports_image`、`supports_audio`）。
2. 实现 `async def handle(self, payload, ctx)` 与 `async def handle_stream(self, payload, ctx)`。
3. 可通过 `Path(__file__).parent` 或 `ctx.plugin_dir` 读取包内只读数据文件，通过包内相对导入（例如 `from .helpers.parser import parse_json_reply`）复用辅助模块。
4. 仅通过 `ctx.llm.complete(slot=..., messages=..., player_input=...)`、`ctx.llm.stream(...)`、`ctx.session_store` 与 `ctx.slot_configs` 与网关交互，不直接持有上游 API Key 或访问底层数据库连接。
5. 网关启动或触发重扫后，新发现的插件与槽位会自动同步到 `plugin_configs` 与 `plugin_llm_bindings`（默认 `is_active=False`），由管理员在 `/admin` 完成 `model_alias` 绑定、槽位限额与 `risk_config` 配置后启用。

---

## 代码检查与测试

```powershell
uv run ruff check .
uv run ruff format --check .
uv run pytest -v
```

测试套件使用 `tmp_path` 隔离 SQLite 数据库、`fakeredis` 与 `httpx.MockTransport`，不依赖外部网络，不会修改 `data/gateway.db`。

---

## 生产上线安全检查项

1. 设置 `APP_ENV=prod`，替换默认 `JWT_SECRET_KEY`、`ADMIN_PASSWORD` 与 `ADMIN_SESSION_SECRET`（密钥长度均不少于 32 字节），并关闭 `AUTH_MOCK_MODE`、`LLM_MOCK_MODE` 与 `REDIS_USE_FAKE`。
2. 关系型数据库与 Redis 仅监听内网地址，公网入口仅暴露网关服务；建议对 `/admin` 与 `/api/admin/*` 额外施加内网访问控制或反向代理 IP 白名单。
3. 上游 API Key 仅存放于服务端 `provider_channels` 表中；同进程自动加载的 `.py` 插件代码必须经过代码审查。
