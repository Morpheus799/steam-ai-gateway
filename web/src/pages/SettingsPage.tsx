import { useEffect, useState, type FormEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Info,
  KeyRound,
  Loader2,
  RotateCcw,
  Save,
  Shield,
  SlidersHorizontal,
} from 'lucide-react';
import { toast } from 'sonner';

import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input, Label } from '@/components/ui/input';
import { Switch } from '@/components/ui/switch';
import { useAuth } from '@/contexts/AuthContext';
import { ApiError, apiRequest } from '@/lib/api';
import type {
  AdminCredentialsUpdatePayload,
  AdminCredentialsUpdateResponse,
  SystemSettingsResponse,
  SystemSettingsUpdatePayload,
} from '@/types/api';

function formatMiB(bytesStr: string): string {
  const num = Number(bytesStr);
  if (!Number.isFinite(num) || num <= 0) return '-';
  return `${(num / (1024 * 1024)).toFixed(2)} MiB`;
}

export function SettingsPage() {
  const queryClient = useQueryClient();
  const { replaceSessionToken } = useAuth();

  const settingsQuery = useQuery({
    queryKey: ['system-settings'],
    queryFn: () => apiRequest<SystemSettingsResponse>('/api/admin/settings'),
  });

  // Admin credentials form state
  const [currentPassword, setCurrentPassword] = useState('');
  const [newUsername, setNewUsername] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');

  // Editable global runtime parameters state
  const [steamApiBaseUrl, setSteamApiBaseUrl] = useState('');
  const [steamWebApiKey, setSteamWebApiKey] = useState('');
  const [clearSteamKey, setClearSteamKey] = useState(false);
  const [steamTimeout, setSteamTimeout] = useState('');
  const [jwtExpire, setJwtExpire] = useState('');
  const [adminJwtExpire, setAdminJwtExpire] = useState('');
  const [rpmDefault, setRpmDefault] = useState('');
  const [tpmDefault, setTpmDefault] = useState('');
  const [strikeThreshold, setStrikeThreshold] = useState('');
  const [cooldownDuration, setCooldownDuration] = useState('');
  const [auditSampleRate, setAuditSampleRate] = useState('');
  const [maxImages, setMaxImages] = useState('');
  const [maxImageBytes, setMaxImageBytes] = useState('');
  const [maxAudios, setMaxAudios] = useState('');
  const [maxAudioBytes, setMaxAudioBytes] = useState('');

  const data = settingsQuery.data;
  const overriddenSet = new Set(data?.overridden_keys ?? []);

  useEffect(() => {
    if (!data) return;
    setNewUsername(data.admin_account.username);
    setSteamApiBaseUrl(data.editable.steam_api_base_url);
    setSteamWebApiKey('');
    setClearSteamKey(false);
    setSteamTimeout(String(data.editable.steam_api_timeout_seconds));
    setJwtExpire(String(data.editable.jwt_expire_seconds));
    setAdminJwtExpire(String(data.editable.admin_jwt_expire_seconds));
    setRpmDefault(String(data.editable.rate_limit_rpm_default));
    setTpmDefault(String(data.editable.rate_limit_tpm_default));
    setStrikeThreshold(String(data.editable.cooldown_strike_threshold));
    setCooldownDuration(String(data.editable.cooldown_duration_seconds));
    setAuditSampleRate(String(data.editable.audit_sample_rate));
    setMaxImages(String(data.editable.max_images_per_request));
    setMaxImageBytes(String(data.editable.max_image_bytes));
    setMaxAudios(String(data.editable.max_audios_per_request));
    setMaxAudioBytes(String(data.editable.max_audio_bytes));
  }, [data]);

  const credentialsMutation = useMutation({
    mutationFn: async () => {
      if (!currentPassword) {
        throw new Error('请输入当前管理员密码');
      }
      const trimmedUser = newUsername.trim();
      const userChanged = Boolean(trimmedUser && trimmedUser !== data?.admin_account.username);
      const pwdChanged = Boolean(newPassword);
      if (!userChanged && !pwdChanged) {
        throw new Error('请修改用户名或输入新密码后再提交');
      }
      if (pwdChanged) {
        if (newPassword.length < 8) {
          throw new Error('新密码长度至少为 8 位');
        }
        if (newPassword !== confirmPassword) {
          throw new Error('两次输入的新密码不一致');
        }
      }
      const payload: AdminCredentialsUpdatePayload = {
        current_password: currentPassword,
      };
      if (userChanged) payload.new_username = trimmedUser;
      if (pwdChanged) payload.new_password = newPassword;

      return apiRequest<AdminCredentialsUpdateResponse>('/api/admin/settings/credentials', {
        method: 'POST',
        body: payload,
      });
    },
    onSuccess: async (resp) => {
      await replaceSessionToken(resp.access_token);
      setCurrentPassword('');
      setNewPassword('');
      setConfirmPassword('');
      queryClient.invalidateQueries({ queryKey: ['system-settings'] });
      toast.success(
        `管理员凭据已更新（用户名：${resp.username}，版本 v${resp.credentials_version}），旧会话已失效`,
      );
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : '更新管理员凭据失败');
    },
  });

  const saveParamsMutation = useMutation({
    mutationFn: async () => {
      const payload: SystemSettingsUpdatePayload = {
        steam_api_base_url: steamApiBaseUrl.trim(),
        steam_api_timeout_seconds: Number(steamTimeout),
        jwt_expire_seconds: Number(jwtExpire),
        admin_jwt_expire_seconds: Number(adminJwtExpire),
        rate_limit_rpm_default: Number(rpmDefault),
        rate_limit_tpm_default: Number(tpmDefault),
        cooldown_strike_threshold: Number(strikeThreshold),
        cooldown_duration_seconds: Number(cooldownDuration),
        audit_sample_rate: Number(auditSampleRate),
        max_images_per_request: Number(maxImages),
        max_image_bytes: Number(maxImageBytes),
        max_audios_per_request: Number(maxAudios),
        max_audio_bytes: Number(maxAudioBytes),
        clear_steam_web_api_key: clearSteamKey,
      };
      if (!clearSteamKey && steamWebApiKey.trim()) {
        payload.steam_web_api_key = steamWebApiKey.trim();
      }

      return apiRequest<SystemSettingsResponse>('/api/admin/settings', {
        method: 'PATCH',
        body: payload,
      });
    },
    onSuccess: () => {
      setSteamWebApiKey('');
      setClearSteamKey(false);
      queryClient.invalidateQueries({ queryKey: ['system-settings'] });
      toast.success('全局运行参数已保存并实时生效');
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : '保存全局参数失败');
    },
  });

  const resetMutation = useMutation({
    mutationFn: () =>
      apiRequest<SystemSettingsResponse>('/api/admin/settings/reset', { method: 'POST' }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['system-settings'] });
      toast.success('已清除数据库参数覆盖并恢复 .env 默认值（管理员账号密码不受影响）');
    },
    onError: (err) => {
      toast.error(err instanceof ApiError ? err.message : '恢复默认配置失败');
    },
  });

  const handleSaveCredentials = (e: FormEvent) => {
    e.preventDefault();
    credentialsMutation.mutate();
  };

  const handleSaveParams = (e: FormEvent) => {
    e.preventDefault();
    saveParamsMutation.mutate();
  };

  const handleReset = () => {
    if (
      !window.confirm(
        '确认清除数据库中所有全局运行参数覆盖并恢复为 .env 初始值？（已修改的管理员用户名与密码将保留）',
      )
    ) {
      return;
    }
    resetMutation.mutate();
  };

  const renderFieldLabel = (label: string, settingKey: string) => (
    <div className="flex items-center justify-between gap-1">
      <Label>{label}</Label>
      {overriddenSet.has(settingKey) ? (
        <Badge variant="info" className="px-1.5 py-0 text-[10px]">
          已覆盖
        </Badge>
      ) : null}
    </div>
  );

  if (settingsQuery.isLoading || !data) {
    return (
      <div className="flex items-center justify-center py-20 text-xs text-muted-foreground">
        <Loader2 className="mr-2 h-4 w-4 animate-spin" />
        正在加载系统配置...
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* 1. Admin Account & Password */}
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <CardTitle className="flex items-center gap-2">
                <KeyRound className="h-4 w-4 text-primary" />
                管理员账号与密码
              </CardTitle>
              <CardDescription>
                修改后持久化至数据库（PBKDF2-HMAC-SHA256 哈希存储）并立即同步至 WebUI 与 SQLAdmin；旧令牌与旧后台会话即刻失效
              </CardDescription>
            </div>
            <div className="flex items-center gap-2">
              <Badge variant="outline" className="font-mono-num">
                凭据版本 v{data.admin_account.credentials_version}
              </Badge>
              <Badge variant={data.admin_account.has_password_override ? 'info' : 'secondary'}>
                {data.admin_account.has_password_override ? '数据库密码哈希' : '.env 初始密码'}
              </Badge>
            </div>
          </div>
        </CardHeader>
        <CardContent>
          <form onSubmit={handleSaveCredentials} className="space-y-4">
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-4">
              <div className="space-y-1.5">
                <Label htmlFor="cred-current">当前密码 *</Label>
                <Input
                  id="cred-current"
                  type="password"
                  required
                  autoComplete="current-password"
                  value={currentPassword}
                  onChange={(e) => setCurrentPassword(e.target.value)}
                  placeholder="验证当前管理员密码"
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="cred-user">管理员用户名</Label>
                <Input
                  id="cred-user"
                  value={newUsername}
                  onChange={(e) => setNewUsername(e.target.value)}
                  placeholder="admin"
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="cred-new">新密码（≥ 8 位，留空不改）</Label>
                <Input
                  id="cred-new"
                  type="password"
                  autoComplete="new-password"
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  placeholder="留空保持当前密码"
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="cred-confirm">确认新密码</Label>
                <Input
                  id="cred-confirm"
                  type="password"
                  autoComplete="new-password"
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  placeholder="再次输入新密码"
                />
              </div>
            </div>
            <div className="flex justify-end">
              <Button type="submit" disabled={credentialsMutation.isPending}>
                {credentialsMutation.isPending ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Shield className="h-4 w-4" />
                )}
                更新管理员凭据
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>

      {/* 2 & 3. Global Runtime Parameters Form */}
      <form onSubmit={handleSaveParams} className="space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <SlidersHorizontal className="h-4 w-4" />
            <span>
              以下全局参数保存在数据库 system_settings 表中，提交后实时生效，重启服务后继续保持
            </span>
            {data.overridden_keys.length > 0 ? (
              <Badge variant="info">当前覆盖 {data.overridden_keys.length} 项</Badge>
            ) : null}
          </div>
          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={resetMutation.isPending || data.overridden_keys.length === 0}
              onClick={handleReset}
            >
              {resetMutation.isPending ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <RotateCcw className="h-3.5 w-3.5" />
              )}
              恢复 .env 默认参数
            </Button>
            <Button type="submit" size="sm" disabled={saveParamsMutation.isPending}>
              {saveParamsMutation.isPending ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Save className="h-3.5 w-3.5" />
              )}
              保存全局参数
            </Button>
          </div>
        </div>

        {/* Rate Limits, Cooldown, Audit & Token TTL */}
        <Card>
          <CardHeader>
            <CardTitle>全局限流、冷却、抽样审计与 JWT 有效期</CardTitle>
            <CardDescription>
              单玩家默认滑动窗口上限、违规自动冷却阈值、对话审计抽样率以及令牌签发时长
            </CardDescription>
          </CardHeader>
          <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="space-y-1.5">
              {renderFieldLabel('默认全局 RPM 上限 (次/分)', 'rate_limit_rpm_default')}
              <Input
                type="number"
                min={1}
                value={rpmDefault}
                onChange={(e) => setRpmDefault(e.target.value)}
                className="font-mono-num"
              />
            </div>
            <div className="space-y-1.5">
              {renderFieldLabel('默认全局 TPM 上限 (Token/分)', 'rate_limit_tpm_default')}
              <Input
                type="number"
                min={100}
                value={tpmDefault}
                onChange={(e) => setTpmDefault(e.target.value)}
                className="font-mono-num"
              />
            </div>
            <div className="space-y-1.5">
              {renderFieldLabel('触发自动冷却违规次数', 'cooldown_strike_threshold')}
              <Input
                type="number"
                min={1}
                value={strikeThreshold}
                onChange={(e) => setStrikeThreshold(e.target.value)}
                className="font-mono-num"
              />
            </div>
            <div className="space-y-1.5">
              {renderFieldLabel('自动冷却持续秒数', 'cooldown_duration_seconds')}
              <Input
                type="number"
                min={10}
                value={cooldownDuration}
                onChange={(e) => setCooldownDuration(e.target.value)}
                className="font-mono-num"
              />
            </div>
            <div className="space-y-1.5">
              {renderFieldLabel(
                `抽样审计比例 (${(Number(auditSampleRate || 0) * 100).toFixed(1)}%)`,
                'audit_sample_rate',
              )}
              <Input
                type="number"
                step="0.01"
                min={0}
                max={1}
                value={auditSampleRate}
                onChange={(e) => setAuditSampleRate(e.target.value)}
                className="font-mono-num"
              />
            </div>
            <div className="space-y-1.5">
              {renderFieldLabel('玩家 JWT 有效期 (秒)', 'jwt_expire_seconds')}
              <Input
                type="number"
                min={60}
                max={86400}
                value={jwtExpire}
                onChange={(e) => setJwtExpire(e.target.value)}
                className="font-mono-num"
              />
            </div>
            <div className="space-y-1.5">
              {renderFieldLabel('管理员 JWT 有效期 (秒)', 'admin_jwt_expire_seconds')}
              <Input
                type="number"
                min={60}
                max={86400}
                value={adminJwtExpire}
                onChange={(e) => setAdminJwtExpire(e.target.value)}
                className="font-mono-num"
              />
            </div>
          </CardContent>
        </Card>

        {/* Steam Auth & Multimodal Limits */}
        <Card>
          <CardHeader>
            <CardTitle>Steam 鉴权与全局多模态上限</CardTitle>
            <CardDescription>
              Steam Publisher Web API 参数以及图片/音频全局数量与体积上限（允许登录的 AppID 由已启用插件清单自动决定）
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-5">
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              <div className="space-y-1.5">
                {renderFieldLabel('Steam API 基地址', 'steam_api_base_url')}
                <Input
                  value={steamApiBaseUrl}
                  onChange={(e) => setSteamApiBaseUrl(e.target.value)}
                  className="font-mono-num text-xs"
                />
              </div>
              <div className="space-y-1.5">
                {renderFieldLabel('Steam 请求超时 (秒)', 'steam_api_timeout_seconds')}
                <Input
                  type="number"
                  step="0.5"
                  min={0.5}
                  max={120}
                  value={steamTimeout}
                  onChange={(e) => setSteamTimeout(e.target.value)}
                  className="font-mono-num"
                />
              </div>
            </div>

            <div className="grid grid-cols-1 gap-4 md:grid-cols-3 items-end">
              <div className="space-y-1.5 md:col-span-2">
                {renderFieldLabel(
                  `Steam Web API Key (${
                    data.editable.has_steam_web_api_key
                      ? `已配置：${data.editable.steam_web_api_key_masked}`
                      : '未配置'
                  })`,
                  'steam_web_api_key',
                )}
                <Input
                  type="password"
                  disabled={clearSteamKey}
                  value={steamWebApiKey}
                  onChange={(e) => setSteamWebApiKey(e.target.value)}
                  placeholder={
                    data.editable.has_steam_web_api_key
                      ? '留空保持原密钥不变'
                      : '输入 Steam Publisher Web API Key'
                  }
                />
              </div>
              <div className="flex h-9 items-center justify-between rounded-md border border-border px-3">
                <span className="text-xs text-muted-foreground">保存时清空密钥</span>
                <Switch checked={clearSteamKey} onCheckedChange={setClearSteamKey} />
              </div>
            </div>

            <div className="grid grid-cols-1 gap-4 border-t border-border pt-4 sm:grid-cols-2 lg:grid-cols-4">
              <div className="space-y-1.5">
                {renderFieldLabel('单次最大图片数 (1-16)', 'max_images_per_request')}
                <Input
                  type="number"
                  min={1}
                  max={16}
                  value={maxImages}
                  onChange={(e) => setMaxImages(e.target.value)}
                  className="font-mono-num"
                />
              </div>
              <div className="space-y-1.5">
                {renderFieldLabel(
                  `单图最大字节 (${formatMiB(maxImageBytes)})`,
                  'max_image_bytes',
                )}
                <Input
                  type="number"
                  min={1024}
                  value={maxImageBytes}
                  onChange={(e) => setMaxImageBytes(e.target.value)}
                  className="font-mono-num"
                />
              </div>
              <div className="space-y-1.5">
                {renderFieldLabel('单次最大音频数 (1-8)', 'max_audios_per_request')}
                <Input
                  type="number"
                  min={1}
                  max={8}
                  value={maxAudios}
                  onChange={(e) => setMaxAudios(e.target.value)}
                  className="font-mono-num"
                />
              </div>
              <div className="space-y-1.5">
                {renderFieldLabel(
                  `单音频最大字节 (${formatMiB(maxAudioBytes)})`,
                  'max_audio_bytes',
                )}
                <Input
                  type="number"
                  min={1024}
                  value={maxAudioBytes}
                  onChange={(e) => setMaxAudioBytes(e.target.value)}
                  className="font-mono-num"
                />
              </div>
            </div>
          </CardContent>
        </Card>
      </form>

      {/* 4. Read-only Startup Environment Info */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Info className="h-4 w-4 text-muted-foreground" />
            只读启动环境信息
          </CardTitle>
          <CardDescription>
            以下基础设施参数在进程启动时绑定，需修改 .env 并重启网关进程生效
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="grid grid-cols-2 gap-3 text-xs sm:grid-cols-3 lg:grid-cols-4">
            <ReadonlyCell label="应用名称" value={data.readonly.app_name} />
            <ReadonlyCell label="运行环境 (APP_ENV)" value={data.readonly.app_env} />
            <ReadonlyCell label="数据库引擎" value={data.readonly.db_dialect} />
            <ReadonlyCell label="Redis 模式" value={data.readonly.redis_mode} />
            <ReadonlyCell label="日志级别" value={data.readonly.log_level} />
            <ReadonlyCell label="Debug 模式" value={data.readonly.debug ? 'true' : 'false'} />
            <ReadonlyCell
              label="Auth Mock"
              value={data.readonly.auth_mock_mode ? 'enabled' : 'disabled'}
            />
            <ReadonlyCell
              label="LLM Mock"
              value={data.readonly.llm_mock_mode ? 'enabled' : 'disabled'}
            />
            <ReadonlyCell label="插件目录" value={data.readonly.plugins_dir} />
            <ReadonlyCell label="WebUI 挂载路径" value={data.readonly.ui_base_path} />
            <ReadonlyCell label="SQLAdmin 路径" value={data.readonly.sqladmin_base_path} />
            <ReadonlyCell
              label="出站代理"
              value={data.readonly.outbound_proxy_configured ? '已配置' : '未配置'}
            />
          </div>
        </CardContent>
      </Card>
    </div>
  );
}

function ReadonlyCell({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg border border-border bg-muted/25 px-3 py-2">
      <div className="text-[11px] text-muted-foreground">{label}</div>
      <div className="mt-0.5 truncate font-mono-num font-medium text-foreground" title={value}>
        {value}
      </div>
    </div>
  );
}
