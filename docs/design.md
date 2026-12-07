# 游戏内 AI 网关 Python 服务设计文档

## 1. 系统定位与边界

Python 游戏 AI 网关（基于 FastAPI 与自研异步多协议路由器）部署于游戏客户端与上游模型供应商之间，作为唯一暴露在公网的业务接入入口。网关独立承担身份鉴权、动态插件调度、限流封禁、抽样审计、多渠道模型路由与用量统计，不依赖外部 `new-api` 独立服务进程或第三方重型路由包装库。

网关解决以下 5 类问题：
1. **隔离上游密钥与通用接口**：所有上游模型供应商 API Key 仅保存在网关服务端数据库（`provider_channels` 表）中，避免游戏客户端与游戏插件接触上游密钥，并关闭面向公网的通用 OpenAI 接口。
2. **保护服务端提示词与模型参数**：游戏客户端仅上传业务载荷，全部 prompt 组装逻辑由服务端游戏插件执行，插件仅声明所需的逻辑 LLM 槽位（`LLMSlotSpec`），具体绑定的模型别名、采样参数与槽位风控规则由网关数据库（`plugin_configs` 与 `plugin_llm_bindings`）统一管控。
3. **桥接 Steam 账号体系与多游戏隔离**：校验 Steam 玩家身份与目标 `AppID` 所有权，在本地 `players` 表维护玩家档案、累计 Token 消耗、累计费用与单人费用上限。
4. **补齐游戏侧治理、审计与用量统计**：在网关入口与每次 `ctx.llm` 调用中执行全局与按槽位的频次限制（RPM/TPM）、单次输入字符数上限校验、玩家封禁与自动冷却、抽样对话原文留存（`audit_logs`）以及面向自建看板的全量调用指标统计（`usage_logs`，精确到插件与槽位维度）；内容级检测（如正则表达式匹配或专用检测槽位重试）由各游戏插件结合网关下发的槽位 `risk_config` 自行实现。
5. **承接多游戏自描述动态插件、多渠道路由与上下文托管**：通过统一路径 `POST /api/game/{plugin_name}` 与目录自动发现加载的自描述插件承接不同游戏的定制协议，通过自研异步多协议路由器（支持 OpenAI Chat Completions、Anthropic Messages、Google Gemini 协议）实现异构厂商协议转换与故障自动切换，并通过内核注入的受控接口 `ctx.llm` 与 `ctx.session_store` 支撑单次请求内的多模型编排与多轮上下文读写。

---

## 2. 整体请求流向

### 链路一：玩家登录换票
```text
[游戏客户端]
   │ POST /api/auth/steam
   │ 发送 Steam Auth Ticket（GetAuthTicketForWebApi）与目标 AppID
   ▼
[Python 网关] -> 调用 Steam Web API 校验票据、目标 AppID 所有权与 ownersteamid
   │ 在本地 players 表查询或首次注册 (app_id, steam_id) 玩家记录，核验封禁与启用状态
   ▼
[游戏客户端] 收到网关签发的短效 JWT（载荷包含 steam_id 与 app_id）
```

### 链路二：游戏内调用 AI（固定请求处理管线与受控句柄）
```text
[游戏客户端]
   │ POST /api/game/{plugin_name}
   │ 携带短效 JWT 与游戏插件定义的业务 JSON（或 multipart/form-data 附带图片与音频二进制文件）
   ▼
[网关内核：入口前置拦截（不可跳过）]
   │ 1. 校验 JWT、提取 steam_id 与 app_id
   │ 2. 从 PluginRegistry 读取插件 manifest，核验 app_id 同时满足 manifest.allowed_app_ids 与数据库 plugin_configs 启用状态
   │ 3. 查询 Redis 黑名单与冷却状态，核验玩家费用硬上限 quota_limit_usd，执行按 (app_id, steam_id) 的全局 RPM/TPM 限流校验
   │ 4. 构造绑定当前请求的 PluginContext，注入受控 SessionStore、受控 LLMClient（ctx.llm）与按槽位下发的 risk_config（ctx.slot_configs）
   ▼
[动态游戏插件：handle / handle_stream]
   │ 5. 校验客户端业务 JSON，通过 ctx.session_store 读取上下文，按业务逻辑发起 1 次或多次不同槽位的 ctx.llm 调用
   ▼
[网关内核：每次 ctx.llm.complete / ctx.llm.stream 内部强制执行（不可跳过）]
   │ 6. 核验 slot 属于插件 manifest.llm_slots 且已在 plugin_llm_bindings 绑定非空 model_alias 并启用；检查单次请求调用次数不超过 max_llm_calls_per_request
   │ 7. 执行槽位生效的 max_input_chars 校验、多模态槽位能力（supports_image/supports_audio）与媒体大小/数量/魔数头校验、槽位级 RPM/TPM 滑动窗口限流与重复输入检测
   │ 8. 按槽位绑定的 model_alias 与参数经自研多协议路由器转发至 provider_channels（默认 OpenAI Chat Completions 协议，按渠道 provider_protocol 自动转换为 Anthropic 或 Gemini 协议，并执行优先级分层、加权分发与 429/5xx 故障切换）
   │ 9. 按渠道配置的 input_price_per_1m_usd 与 output_price_per_1m_usd 核算非流式与流式美元费用，原子累加 players 用量，计入全局与槽位 TPM 窗口，写入带 slot_name 与 channel_name 的 usage_logs，并按 AUDIT_SAMPLE_RATE 抽样写入 audit_logs
   ▼
[动态游戏插件：收尾处理与响应返回]
   │ 10. 插件按需执行自身内容校验（结合 ctx.slot_configs 规则或专用校验槽位）后，通过 ctx.session_store 写回或压缩上下文（受容量、轮数与 TTL 硬上限约束）
   │ 11. 插件自行解析模型输出（如 JSON 反序列化或流式块封装），返回该游戏约定的协议格式
   ▼
[游戏客户端] 收到响应
```

### 链路三：服务端会话生命周期接口（可选显式控制）
- `POST /api/game/{plugin_name}/sessions`：显式创建会话并返回 `session_id`（也可按配置在首轮业务调用时自动创建）。
- `DELETE /api/game/{plugin_name}/sessions/{session_id}`：客户端正常结束对话时主动释放服务端会话（若客户端崩溃未调用，由 Redis 空闲 TTL 自动回收）。

---

## 3. 核心模块与作用

### 3.1 Steam 鉴权与本地玩家管理模块
- **票据校验**：接收游戏客户端提交的 Steam 票据，调用 Steam Web API (`ISteamUserAuth/AuthenticateUserTicket`) 验证玩家身份、目标 `AppID` 所有权与 `ownersteamid`。
- **会话签发**：校验通过后向游戏客户端签发短效 JWT，载荷同时携带 `steam_id` 与 `app_id`，减少后续业务请求对 Steam 接口的实时调用。
- **本地玩家档案与限额**：玩家首次鉴权通过时，在网关数据库的 `players` 表以 `(app_id, steam_id)` 联合唯一约束幂等创建玩家记录，维护累计请求数、累计输入/输出 Token、累计美元费用、单人费用上限（`quota_limit_usd`）与启用状态（`is_active`）。

### 3.2 自描述动态插件与多槽位绑定模块
- **插件自声明清单（`PluginManifest`）与压缩包形态**：每个游戏插件可为受控插件目录（`plugins/`）下的 `.zip` 压缩包（包含根目录 `main.py`、可选图标 `icon.ico` 或 `icon.png`、辅助 Python 子模块与只读数据文件）或独立 `.py` 模块；入口模块导出工厂函数 `create_plugin()` 并声明不可变清单 `manifest: PluginManifest`，包含 `name`、`display_name`、`version`、`author`、`description`、`allowed_app_ids`、`llm_slots`（1 个或多个 `LLMSlotSpec`，声明槽位标识、用途描述、建议默认参数及 `supports_stream`/`supports_image`/`supports_audio` 能力）以及 `supports_stream`。
- **目录自动发现、安全解压、哈希增量重载与数据库同步**：网关启动及重扫时同时扫描 `plugins/*.zip` 与 `plugins/*.py`（跳过 `_` 开头的文件与目录），按整文件 SHA-256 哈希执行增量重载与失败整体回滚。`.zip` 插件包经防路径穿越（Zip Slip）、禁止符号链接与解压条目/字节上限校验后解压至 `PLUGIN_RUNTIME_DIR` 下的隔离哈希目录，以独立包命名空间加载 `main.py` 与包内子模块，校验并缓存 `icon.ico`/`icon.png`（不写入关系型数据库），并通过 `sync_discovered_plugins` 将插件与声明槽位同步至 `plugin_configs` 与 `plugin_llm_bindings`（新建记录默认 `is_active=False`）。
- **双受控接口（`ctx.llm` 与 `ctx.session_store`）**：插件实现 `handle`（非流式）与 `handle_stream`（流式）入口，通过 `ctx.llm.complete(slot=...)` / `ctx.llm.stream(slot=...)` 编排单次请求内的 1 次或多次不同模型调用（例如对话槽位 `"chat"` 与历史摘要压缩槽位 `"summarize"`），通过 `ctx.slot_configs` 读取各槽位下发的自定义 `risk_config` 字典，并通过 `ctx.session_store` 读写或压缩历史上下文。插件不接触上游厂商 API Key、`LLMRouterService`、数据库会话或底层 Redis 客户端。
- **多模态图片与音频输入支持**：`ChatMessage.content` 支持纯文本 `str` 或由 `TextPart`、`ImagePart`、`AudioPart` 组成的内容块序列；`POST /api/game/{plugin_name}` 同时支持 JSON 内联 Base64 与 `multipart/form-data` 二进制文件上传。每个槽位通过 `LLMSlotSpec.supports_image` 与 `supports_audio` 独立声明模态能力，网关在转发前强制校验图片 MIME 白名单（JPEG/PNG/WebP/GIF）、音频格式白名单（WAV/MP3/OGG/FLAC/M4A/WebM）、二进制魔数头、单请求媒体数量与字节上限（支持在 `plugin_llm_bindings.risk_config` 中进一步收紧），并拒绝外部 URL 防止 SSRF；会话历史（`RedisSessionStore`）与抽样审计（`audit_logs`）仅保存文本与媒体占位摘要，不写入原始 Base64。
- **插件策略主表（`plugin_configs`）与槽位绑定子表（`plugin_llm_bindings`）**：
  - `plugin_configs` 按 `(app_id, plugin_name)` 唯一存储：同步自清单的元数据快照（`display_name`、`version`、`author`、`description`）、默认单次输入字符数上限（`max_input_chars`）、单次请求最大 LLM 调用次数（`max_llm_calls_per_request`，默认 `3`，防止插件循环调用导致费用失控）、可选热配置字典（`plugin_settings`）、会话限额参数与总开关（`is_active`）。
  - `plugin_llm_bindings` 通过外键关联 `plugin_configs.id`（级联删除），按 `(plugin_config_id, slot_name)` 唯一绑定后端模型与槽位风控规则：为插件声明的每个槽位独立指定 `model_alias`（对应 `provider_channels.model_alias`）、`temperature`、`max_tokens`、可选 `response_schema`、槽位级 `rpm_limit`、`tpm_limit`、`max_input_chars`、透传给插件的自定义 JSON 参数 `risk_config` 与单槽位开关 `is_active`。

### 3.3 上游模型路由与多协议转发模块（基于 `httpx` 自研）
- **数据库驱动的渠道池（`provider_channels`）**：管理员在数据库中配置多个上游模型渠道，每条记录包含渠道名、逻辑模型别名（`model_alias`）、协议类型（`provider_protocol`，默认 `openai`，支持 `openai`、`anthropic`、`gemini`）、上游模型名（`upstream_model`）、自定义 `api_base`、服务端密存 `api_key`、优先级（`priority` 数值越小越优先）、权重（`weight`）、单渠道 RPM/TPM 上限、超时时间、自定义每百万输入/输出 Token 单价（`input_price_per_1m_usd` 与 `output_price_per_1m_usd`）与启用开关。
- **3 套原生协议适配器**：
  - `OpenAIAdapter`（默认）：直发 OpenAI Chat Completions（`/chat/completions`），支持文本、`image_url` Data URI、`input_audio`、`response_format` 与 `stream_options`，兼容 OpenAI、DeepSeek、OpenRouter、vLLM 等兼容端点。
  - `AnthropicAdapter`：转换至 Anthropic Messages API（`/v1/messages`，`x-api-key`、`anthropic-version`、顶层 `system`、图片 Base64 块与 Anthropic SSE 事件）；遇音频输入时跳过并交由同别名下支持音频的其他渠道处理（若无可用渠道则返回 `400 AUDIO_INPUT_NOT_SUPPORTED`）。
  - `GeminiAdapter`：转换至 Google Gemini API（`generateContent` / `streamGenerateContent?alt=sse`，通过 `x-goog-api-key` 请求头鉴权，`systemInstruction`、图片与音频 `inlineData`、`generationConfig.responseSchema` 与 `usageMetadata`）。
- **自研多渠道路由与故障切换**：`LLMRouterService` 按 `model_alias` 分组、按 `priority` 升序分层、层内按 `weight` 执行无放回加权随机排序，结合 60 秒渠道级滑窗 RPM/TPM 检查与失败冷却机制，在渠道返回 `401`/`403`/`408`/`409`/`429`/`5xx` 或网络错误时自动切换至同别名下的下一可用渠道（后台变更渠道后自动热刷新）。
- **非流式与流式（SSE）统一适配及费用核算**：客户端中途断开流式连接时捕获 `asyncio.CancelledError` 并立即关闭上游 HTTP 流；非流式与流式调用均按渠道配置的每百万 Token 单价精确核算美元费用，并将所有上游故障转换为统一的 `ErrorResponse` 返回游戏客户端。

### 3.4 限流、槽位风控配置、封禁与审计模块
- **全局与槽位级限流及长度限制**：基于 Redis 滑动窗口按 `(app_id, steam_id)` 限制全局每分钟请求数（RPM）与每分钟 Token 数（TPM）；在每次 `ctx.llm` 调用时额外执行 `plugin_llm_bindings` 中配置的槽位级 `rpm_limit`、`tpm_limit` 与 `max_input_chars`（未单独设置 `max_input_chars` 时回退至 `plugin_configs.max_input_chars`）；统计连续限流、重复提交相同文本等异常行为并触发自动临时冷却。
- **插件侧内容规则配置透传**：网关不在基础设施层执行通用的提示词注入分类或输出文本过滤；管理员可在 `plugin_llm_bindings.risk_config` 字段为每个插件的每个 LLM 槽位配置 JSON 规则字典，网关在构造 `PluginContext` 时将其注入 `ctx.slot_configs`，由各插件自行实现正则表达式过滤或专用校验 LLM 槽位重试。
- **单源封禁与缓存同步**：封禁状态以网关本地数据库 `player_bans` 与 `players.is_active` 为唯一持久化数据源，`BanService` 在封禁与解封时同步更新数据库与 Redis 黑名单实现入口直接拦截，无跨系统状态同步风险。
- **抽样审计与用量分离**：网关按配置项 `AUDIT_SAMPLE_RATE` 抽样将对话原始输入与输出正文写入 `audit_logs`；每次 `ctx.llm` 调用的数值指标（含 `slot_name`、Token、费用、总耗时、首字延迟 TTFT、状态）写入轻量表 `usage_logs`，供统计看板高速聚合。

### 3.5 上下文与会话管理模块（`ContextStrategy` 与 `SessionStore`）
- **策略接口抽象**：上下文管理通过网关内部策略接口 `ContextStrategy` 抽象，并由 `plugin_configs.context_mode` 按插件配置：
  - `none`（无状态单轮）：使用 `NullSessionStore`，不保存历史消息，零 Redis 会话内存开销。
  - `server_session`（服务端 Redis 托管会话）：多轮对话历史由网关内核通过 `SessionStore` 保存在 Redis 中，游戏客户端仅提交本轮新增输入，禁止客户端明文上传历史对话。
  - 预留扩展点：后续可按需注册认证加密续传令牌策略（`signed_token`），主转发管线代码保持不变。
- **受控 `SessionStore` 插件读写接口**：主程序向插件传入绑定当前 `(app_id, steam_id, plugin_name)` 的 `SessionStore` 实例，允许插件读取历史列表、追加记录、将早期轮次压缩为摘要覆写或清空当前会话；底层由主程序强制校验键作用域隔离，禁止跨玩家或跨插件访问。
- **服务端会话 4 项生命周期硬上限（不依赖客户端必然发送 `stop`）**：
  1. **空闲超时（Idle TTL）**：默认 3600 秒，每次有效交互刷新 TTL，客户端崩溃或闲置超时后由 Redis 自动删除。
  2. **绝对最长寿命（Max Lifetime）**：默认 86400 秒，自 `created_at` 计算，到期强制终止。
  3. **最大保留轮数、总字节数与最大累计轮数**：按 `plugin_configs` 限制历史滑动窗口轮数（默认 10 轮）、单会话累计最大交互次数（默认 50 轮）与写入字节上限（64 KiB）。
  4. **单玩家并发会话数上限**：按 `(app_id, steam_id)` 限制同时活跃的会话数量（默认最多 5 个），超限时按策略拒绝新建或驱逐最旧会话。
- **异常中断保护**：`ctx.llm` 在触发长度超限、限流、配额耗尽或上游故障时立即抛出异常中断插件执行，防止失败或未完成的调用写入 `SessionStore`。

### 3.6 管理后台（`SQLAdmin`）与自建看板后端模块
- **配置与明细管理（`SQLAdmin`）**：通过 `SQLAdmin` 绑定网关数据库表，为管理员提供 7 张业务表的管理页面：上游模型渠道（`provider_channels`，含 API Key 脱敏显示与渠道热刷新）、插件策略主表（`plugin_configs`，支持触发重新扫描 `plugins/` 目录并同步槽位）、插件 LLM 槽位绑定与风控规则表（`plugin_llm_bindings`）、玩家档案与费用限额（`players`）、玩家封禁与冷却（`player_bans`）、抽样与审计原文记录（`audit_logs`）以及调用指标明细（`usage_logs`）。
- **统计看板后端 API（参考 `new-api` 看板维度）**：在管理员独立鉴权保护下提供结构化统计接口（如按时间粒度聚合总请求数、成功率、输入/输出 Token、美元费用、平均延迟与 TTFT；按 `app_id`、玩家 `steam_id`、插件 `plugin_name`、槽位 `slot_name`、模型 `model_alias` 分组排行），暂先交付后端接口与数据结构，后续可直接对接独立前端图表看板。
- **权限隔离与联动**：管理后台与统计 API 使用独立管理员认证机制，与游戏客户端 JWT 体系完全隔离；后台执行封禁、解封或渠道变更时同步刷新 Redis 黑名单或 `LLMRouterService` 渠道池。

---

## 4. 数据库核心表职责规划

| 表名 | 职责定位 | 关键约束与索引 |
| :--- | :--- | :--- |
| `players` | 玩家身份档案、累计请求数、累计 Token、累计美元费用、单人费用硬上限与启用开关 | 联合唯一约束 `(app_id, steam_id)` |
| `provider_channels` | 上游模型渠道池（逻辑模型别名、协议类型 `openai`/`anthropic`/`gemini`、上游模型名、自定义端点、API Key、优先级、权重、限额、自定义输入/输出单价、启用状态） | 唯一约束 `name`，索引 `model_alias` |
| `plugin_configs` | 动态插件准入策略、元数据快照、默认单次最大输入字符数、单次最大 LLM 调用次数、`plugin_settings`、会话限额与总开关 | 联合唯一约束 `(app_id, plugin_name)` |
| `plugin_llm_bindings` | 插件各声明 LLM 槽位与后端逻辑模型别名、采样参数、可选 `response_schema` 及槽位级 `rpm_limit`/`tpm_limit`/`max_input_chars`/`risk_config` 的一对多绑定表 | 外键 `plugin_config_id`（级联删除），联合唯一约束 `(plugin_config_id, slot_name)` |
| `usage_logs` | 全量调用数值指标（含 `slot_name`、Token、美元费用、总耗时、首字延迟 TTFT、命中渠道、调用状态），支撑自建看板聚合查询 | 索引 `request_id`、`app_id`、`steam_id`、`plugin_name`、`slot_name`、`model_alias`、`status`、`created_at` |
| `player_bans` | 玩家永久封禁、临时封禁与自动冷却历史记录（保留失效记录供追溯） | 复合索引 `(app_id, steam_id, is_active)`，单列索引 `steam_id` |
| `audit_logs` | 保存抽样核查或审计记录的原始输入与输出对话正文（只追加不修改） | 索引 `request_id`、`app_id`、`steam_id`、`plugin_name`、`event_type`、`created_at` |

---

## 5. 必须遵守的安全原则

1. **凭证隔离**：上游模型供应商 API Key 必须仅保存在网关服务端数据库 `provider_channels` 表中，管理后台展示与日志必须执行掩码脱敏，不应下发给游戏客户端或暴露给游戏插件。
2. **端口隔离**：关系型数据库与 Redis 必须仅监听内网地址；公网仅开放网关鉴权接口与游戏业务接口；管理后台（`SQLAdmin`）与统计看板 API 必须启用独立管理员鉴权，生产环境建议仅限内网或 VPN 访问。
3. **提示词与模型参数隔离**：全部 prompt 必须由服务端插件组装，每个槽位实际绑定的上游模型别名、采样参数与槽位风控规则必须由网关按 `plugin_llm_bindings` 注入，游戏客户端不得通过请求字段覆盖系统提示词或指定未授权模型。
4. **管线与插件隔离**：所有游戏插件必须经由网关内核入口与受控 `ctx.llm` 句柄调度，不应直接获取上游 API Key，不应直接请求上游模型供应商或操作底层 Redis 连接；请求准入必须同时校验插件 `manifest.allowed_app_ids` 与数据库 `plugin_configs` 启用状态，且每次请求受 `max_llm_calls_per_request` 调用次数上限约束。同进程自动加载的插件代码必须为已审查的受控代码。
5. **上下文防伪造隔离**：禁止开放由游戏客户端明文上传历史对话消息的接口；多轮对话历史必须通过受控 `SessionStore` 托管于服务端，限定 `(app_id, steam_id, plugin_name)` 作用域，且 `ctx.llm` 发生限流、超长或上游异常时立即抛出异常中断后置写入。
