export type ProviderProtocol = 'openai' | 'anthropic' | 'gemini';
export type BanType = 'temporary' | 'permanent';
export type Granularity = 'hour' | 'day';
export type GroupByField = 'app_id' | 'steam_id' | 'plugin_name' | 'slot_name' | 'model_alias';
export type SortByField = 'cost' | 'requests' | 'tokens';
export type PlayerSortField = 'created_at' | 'last_login_at' | 'total_cost_usd' | 'total_requests';

export interface ApiErrorEnvelope {
  error?: {
    code?: string;
    message?: string;
    request_id?: string;
  };
}

export interface AdminLoginResponse {
  access_token: string;
  token_type: 'bearer';
  expires_in: number;
  username: string;
}

export interface CurrentAdminResponse {
  username: string;
  issued_at: string;
  expires_at: string;
}

export interface StatsOverviewResponse {
  total_requests: number;
  success_requests: number;
  failed_requests: number;
  success_rate: number;
  total_prompt_tokens: number;
  total_completion_tokens: number;
  total_tokens: number;
  total_cost_usd: string;
  avg_latency_ms: number;
  avg_ttft_ms: number | null;
  active_players: number;
}

interface StatsTimeBucket {
  bucket: string;
  total_requests: number;
  success_requests: number;
  failed_requests: number;
  total_prompt_tokens: number;
  total_completion_tokens: number;
  total_tokens: number;
  total_cost_usd: string;
  avg_latency_ms: number;
}

export interface StatsTimeseriesResponse {
  granularity: Granularity;
  items: StatsTimeBucket[];
}

interface StatsBreakdownItem {
  key: string;
  total_requests: number;
  success_requests: number;
  failed_requests: number;
  success_rate: number;
  total_prompt_tokens: number;
  total_completion_tokens: number;
  total_tokens: number;
  total_cost_usd: string;
  avg_latency_ms: number;
  avg_ttft_ms: number | null;
}

export interface StatsBreakdownResponse {
  group_by: GroupByField;
  sort_by: SortByField;
  items: StatsBreakdownItem[];
}

export interface ProviderChannel {
  id: number;
  name: string;
  model_alias: string;
  provider_protocol: ProviderProtocol;
  upstream_model: string;
  api_base: string | null;
  api_key_masked: string;
  priority: number;
  weight: number;
  rpm_limit: number | null;
  tpm_limit: number | null;
  timeout_seconds: number;
  input_price_per_1m_usd: string;
  output_price_per_1m_usd: string;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface ProviderChannelListResponse {
  items: ProviderChannel[];
  model_aliases: string[];
}

export interface ProviderChannelCreatePayload {
  name: string;
  model_alias: string;
  provider_protocol: ProviderProtocol;
  upstream_model: string;
  api_base: string | null;
  api_key: string;
  priority: number;
  weight: number;
  rpm_limit: number | null;
  tpm_limit: number | null;
  timeout_seconds: number;
  input_price_per_1m_usd: string;
  output_price_per_1m_usd: string;
  is_active: boolean;
}

export interface ProviderChannelUpdatePayload {
  name?: string;
  model_alias?: string;
  provider_protocol?: ProviderProtocol;
  upstream_model?: string;
  api_base?: string | null;
  api_key?: string | null;
  priority?: number;
  weight?: number;
  rpm_limit?: number | null;
  tpm_limit?: number | null;
  timeout_seconds?: number;
  input_price_per_1m_usd?: string;
  output_price_per_1m_usd?: string;
  is_active?: boolean;
}

export interface ProviderChannelTestResponse {
  channel_id: number;
  channel_name: string;
  ok: boolean;
  latency_ms: number;
  status_code: number | null;
  preview: string;
  error: string | null;
}

export interface PluginBindingItem {
  id: number;
  plugin_config_id: number;
  slot_name: string;
  model_alias: string;
  temperature: number;
  max_tokens: number;
  response_schema: Record<string, unknown> | null;
  rpm_limit: number | null;
  tpm_limit: number | null;
  max_input_chars: number | null;
  risk_config: Record<string, unknown> | null;
  is_active: boolean;
  slot_description: string;
  supports_stream: boolean;
  supports_image: boolean;
  supports_audio: boolean;
  default_reasoning_effort:
    | 'none'
    | 'minimal'
    | 'low'
    | 'medium'
    | 'high'
    | 'xhigh'
    | 'max'
    | 'auto'
    | null;
  context_mode: 'none' | 'server_session' | 'encrypted_client';
  anti_rollback: boolean;
  max_context_bytes: number | null;
  max_history_turns: number | null;
  declared_in_manifest: boolean;
  created_at: string;
  updated_at: string;
}

export interface PluginConfigItem {
  id: number;
  app_id: number;
  plugin_name: string;
  display_name: string;
  version: string;
  author: string;
  description: string;
  max_input_chars: number;
  max_llm_calls_per_request: number;
  plugin_settings: Record<string, unknown> | null;
  max_history_turns: number;
  max_total_turns: number;
  session_idle_ttl_seconds: number;
  session_max_lifetime_seconds: number;
  max_concurrent_sessions: number;
  is_active: boolean;
  loaded: boolean;
  package_format: 'py' | 'zip' | null;
  source_filename: string | null;
  has_icon: boolean;
  icon_etag: string | null;
  file_hash: string | null;
  llm_bindings: PluginBindingItem[];
  created_at: string;
  updated_at: string;
}

export interface PluginDeleteResponse {
  deleted_config_ids: number[];
  plugin_name: string;
  file_deleted: boolean;
  deleted_filename: string | null;
}

interface PluginInventorySummary {
  total_configs: number;
  active_configs: number;
  loaded_plugins: number;
  zip_plugins: number;
  py_plugins: number;
}

export interface PluginListResponse {
  items: PluginConfigItem[];
  available_model_aliases: string[];
  summary: PluginInventorySummary;
}

export interface PluginRescanResponse {
  added: string[];
  updated: string[];
  removed: string[];
  unchanged: string[];
  synced_configs: number;
}

export interface PluginUploadResponse {
  filename: string;
  size_bytes: number;
  overwritten: boolean;
  added: string[];
  updated: string[];
  removed: string[];
  unchanged: string[];
  synced_configs: number;
}

export interface PluginConfigUpdatePayload {
  is_active?: boolean;
  max_input_chars?: number;
  max_llm_calls_per_request?: number;
  max_history_turns?: number;
  max_total_turns?: number;
  session_idle_ttl_seconds?: number;
  session_max_lifetime_seconds?: number;
  max_concurrent_sessions?: number;
  plugin_settings?: Record<string, unknown> | null;
}

export interface PluginBindingUpdatePayload {
  model_alias?: string;
  temperature?: number;
  max_tokens?: number;
  response_schema?: Record<string, unknown> | null;
  rpm_limit?: number | null;
  tpm_limit?: number | null;
  max_input_chars?: number | null;
  risk_config?: Record<string, unknown> | null;
  is_active?: boolean;
}

export interface PlayerItem {
  id: number;
  app_id: number;
  steam_id: string;
  is_mock_player: boolean;
  steam_persona_name: string | null;
  steam_avatar_url: string | null;
  steam_profile_url: string | null;
  total_requests: number;
  total_prompt_tokens: number;
  total_completion_tokens: number;
  total_cost_usd: string;
  quota_limit_usd: string | null;
  last_login_at: string | null;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface PaginatedResponse<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

export interface PlayerUpdatePayload {
  quota_limit_usd?: string | null;
  is_active?: boolean;
}

export interface PlayerBanItem {
  id: number;
  app_id: number;
  steam_id: string;
  ban_type: BanType;
  reason: string;
  operator: string;
  expire_at: string | null;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface PlayerBanCreatePayload {
  app_id: number;
  steam_id: string;
  ban_type: BanType;
  duration_seconds?: number | null;
  reason: string;
}

export interface UsageLogItem {
  id: number;
  request_id: string;
  app_id: number;
  steam_id: string;
  plugin_name: string;
  slot_name: string;
  model_alias: string;
  channel_name: string | null;
  status: string;
  prompt_tokens: number;
  completion_tokens: number;
  cost_usd: string;
  latency_ms: number;
  ttft_ms: number | null;
  created_at: string;
}

export interface AuditLogItem {
  id: number;
  app_id: number;
  request_id: string;
  steam_id: string;
  plugin_name: string;
  event_type: string;
  matched_rule: string | null;
  player_input: string | null;
  model_output: string | null;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  created_at: string;
}

export interface RequestTraceResponse {
  request_id: string;
  usage_logs: UsageLogItem[];
  audit_logs: AuditLogItem[];
}

interface EditableSystemSettings {
  steam_api_base_url: string;
  steam_web_api_key_masked: string;
  has_steam_web_api_key: boolean;
  steam_api_timeout_seconds: number;
  jwt_expire_seconds: number;
  admin_jwt_expire_seconds: number;
  rate_limit_rpm_default: number;
  rate_limit_tpm_default: number;
  cooldown_strike_threshold: number;
  cooldown_duration_seconds: number;
  audit_sample_rate: number;
  max_images_per_request: number;
  max_image_bytes: number;
  max_audios_per_request: number;
  max_audio_bytes: number;
  admin_login_max_failures: number;
  admin_login_fail_window_seconds: number;
  admin_login_lockout_seconds: number;
  auth_ip_rpm_limit: number;
  default_max_context_bytes: number;
  default_max_context_history_turns: number;
}

interface AdminAccountStatus {
  username: string;
  has_password_override: boolean;
  credentials_version: number;
}

interface ReadonlyRuntimeInfo {
  app_name: string;
  app_env: string;
  debug: boolean;
  log_level: string;
  db_dialect: string;
  redis_mode: string;
  auth_mock_mode: boolean;
  auth_mock_allowed_steam_ids_count: number;
  llm_mock_mode: boolean;
  plugins_dir: string;
  ui_base_path: string;
  sqladmin_base_path: string;
  outbound_proxy_configured: boolean;
  trusted_proxy_ips: string[];
}

export interface SystemSettingsResponse {
  editable: EditableSystemSettings;
  overridden_keys: string[];
  admin_account: AdminAccountStatus;
  readonly: ReadonlyRuntimeInfo;
}

export interface SystemSettingsUpdatePayload {
  steam_api_base_url?: string;
  steam_web_api_key?: string;
  clear_steam_web_api_key?: boolean;
  steam_api_timeout_seconds?: number;
  jwt_expire_seconds?: number;
  admin_jwt_expire_seconds?: number;
  rate_limit_rpm_default?: number;
  rate_limit_tpm_default?: number;
  cooldown_strike_threshold?: number;
  cooldown_duration_seconds?: number;
  audit_sample_rate?: number;
  max_images_per_request?: number;
  max_image_bytes?: number;
  max_audios_per_request?: number;
  max_audio_bytes?: number;
  admin_login_max_failures?: number;
  admin_login_fail_window_seconds?: number;
  admin_login_lockout_seconds?: number;
  auth_ip_rpm_limit?: number;
  default_max_context_bytes?: number;
  default_max_context_history_turns?: number;
}

interface LockedIpItem {
  ip: string;
  ttl_seconds: number;
  reason: string;
}

export interface LockedIpListResponse {
  items: LockedIpItem[];
}

export interface AdminCredentialsUpdatePayload {
  current_password: string;
  new_username?: string;
  new_password?: string;
}

export interface AdminCredentialsUpdateResponse {
  access_token: string;
  token_type: 'bearer';
  expires_in: number;
  username: string;
  credentials_version: number;
}
