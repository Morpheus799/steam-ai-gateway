import { useMemo, useState, type FormEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  LayoutGrid,
  List,
  Loader2,
  Pencil,
  Play,
  Plus,
  RefreshCw,
  Search,
  Trash2,
} from 'lucide-react';
import { toast } from 'sonner';

import { ActiveBadge, ProtocolBadge } from '@/components/StatusBadges';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { EmptyState } from '@/components/ui/data-helpers';
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input, Label, NativeSelect } from '@/components/ui/input';
import { Switch } from '@/components/ui/switch';
import { ApiError, apiRequest, buildQueryString } from '@/lib/api';
import { cn, formatInt } from '@/lib/utils';
import type {
  ProviderChannel,
  ProviderChannelCreatePayload,
  ProviderChannelListResponse,
  ProviderChannelTestResponse,
  ProviderChannelUpdatePayload,
  ProviderProtocol,
} from '@/types/api';

const PROTOCOL_DEFAULT_BASE: Record<ProviderProtocol, string> = {
  openai: 'https://api.openai.com/v1',
  anthropic: 'https://api.anthropic.com',
  gemini: 'https://generativelanguage.googleapis.com/v1beta',
};

const PROTOCOL_AUTH_HINT: Record<ProviderProtocol, string> = {
  openai: '使用 Authorization: Bearer <api_key>（兼容 DeepSeek / OpenRouter / vLLM）',
  anthropic: '使用 x-api-key 请求头与 anthropic-version: 2023-06-01（支持文本与图片）',
  gemini: '使用 x-goog-api-key 请求头（支持文本、图片与音频）',
};

interface ChannelFormState {
  name: string;
  model_alias: string;
  provider_protocol: ProviderProtocol;
  upstream_model: string;
  api_base: string;
  api_key: string;
  priority: string;
  weight: string;
  rpm_limit: string;
  tpm_limit: string;
  timeout_seconds: string;
  input_price_per_1m_usd: string;
  output_price_per_1m_usd: string;
  is_active: boolean;
}

function emptyChannelForm(): ChannelFormState {
  return {
    name: '',
    model_alias: '',
    provider_protocol: 'openai',
    upstream_model: '',
    api_base: '',
    api_key: '',
    priority: '0',
    weight: '1',
    rpm_limit: '',
    tpm_limit: '',
    timeout_seconds: '30',
    input_price_per_1m_usd: '0.000000',
    output_price_per_1m_usd: '0.000000',
    is_active: true,
  };
}

function formFromChannel(ch: ProviderChannel): ChannelFormState {
  return {
    name: ch.name,
    model_alias: ch.model_alias,
    provider_protocol: ch.provider_protocol,
    upstream_model: ch.upstream_model,
    api_base: ch.api_base ?? '',
    api_key: '',
    priority: String(ch.priority),
    weight: String(ch.weight),
    rpm_limit: ch.rpm_limit !== null ? String(ch.rpm_limit) : '',
    tpm_limit: ch.tpm_limit !== null ? String(ch.tpm_limit) : '',
    timeout_seconds: String(ch.timeout_seconds),
    input_price_per_1m_usd: String(ch.input_price_per_1m_usd),
    output_price_per_1m_usd: String(ch.output_price_per_1m_usd),
    is_active: ch.is_active,
  };
}

export function ChannelsPage() {
  const queryClient = useQueryClient();
  const [viewMode, setViewMode] = useState<'grouped' | 'table'>('grouped');
  const [searchQuery, setSearchQuery] = useState('');
  const [protocolFilter, setProtocolFilter] = useState('');
  const [activeFilter, setActiveFilter] = useState('');
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [editing, setEditing] = useState<ProviderChannel | null>(null);
  const [form, setForm] = useState<ChannelFormState>(emptyChannelForm);
  const [testingId, setTestingId] = useState<number | null>(null);

  const queryParams = useMemo(
    () => ({
      q: searchQuery.trim() || undefined,
      provider_protocol: protocolFilter || undefined,
      is_active: activeFilter === '' ? undefined : activeFilter === 'true',
    }),
    [searchQuery, protocolFilter, activeFilter],
  );

  const channelsQuery = useQuery({
    queryKey: ['channels', queryParams],
    queryFn: () =>
      apiRequest<ProviderChannelListResponse>(
        `/api/admin/channels${buildQueryString(queryParams)}`,
      ),
  });

  const saveMutation = useMutation({
    mutationFn: async () => {
      const priority = Number(form.priority);
      const weight = Number(form.weight);
      const timeoutSeconds = Number(form.timeout_seconds);
      if (!Number.isInteger(priority)) throw new Error('priority 必须为整数');
      if (!Number.isInteger(weight) || weight < 1) throw new Error('weight 必须为大于等于 1 的整数');
      if (!Number.isFinite(timeoutSeconds) || timeoutSeconds <= 0) {
        throw new Error('timeout_seconds 必须大于 0');
      }

      const rpm = form.rpm_limit.trim() ? Number(form.rpm_limit.trim()) : null;
      const tpm = form.tpm_limit.trim() ? Number(form.tpm_limit.trim()) : null;
      if (rpm !== null && (!Number.isInteger(rpm) || rpm < 1)) {
        throw new Error('rpm_limit 必须为正整数或留空');
      }
      if (tpm !== null && (!Number.isInteger(tpm) || tpm < 1)) {
        throw new Error('tpm_limit 必须为正整数或留空');
      }

      const inPrice = form.input_price_per_1m_usd.trim() || '0';
      const outPrice = form.output_price_per_1m_usd.trim() || '0';
      if (Number.isNaN(Number(inPrice)) || Number(inPrice) < 0) {
        throw new Error('输入单价必须为非负数字');
      }
      if (Number.isNaN(Number(outPrice)) || Number(outPrice) < 0) {
        throw new Error('输出单价必须为非负数字');
      }

      if (editing) {
        const payload: ProviderChannelUpdatePayload = {
          name: form.name.trim(),
          model_alias: form.model_alias.trim(),
          provider_protocol: form.provider_protocol,
          upstream_model: form.upstream_model.trim(),
          api_base: form.api_base.trim() || null,
          priority,
          weight,
          rpm_limit: rpm,
          tpm_limit: tpm,
          timeout_seconds: timeoutSeconds,
          input_price_per_1m_usd: inPrice,
          output_price_per_1m_usd: outPrice,
          is_active: form.is_active,
        };
        if (form.api_key.trim()) {
          payload.api_key = form.api_key.trim();
        }
        return apiRequest<ProviderChannel>(`/api/admin/channels/${editing.id}`, {
          method: 'PATCH',
          body: payload,
        });
      }

      if (!form.api_key.trim()) {
        throw new Error('新增渠道时必须填写 API Key');
      }
      const payload: ProviderChannelCreatePayload = {
        name: form.name.trim(),
        model_alias: form.model_alias.trim(),
        provider_protocol: form.provider_protocol,
        upstream_model: form.upstream_model.trim(),
        api_base: form.api_base.trim() || null,
        api_key: form.api_key.trim(),
        priority,
        weight,
        rpm_limit: rpm,
        tpm_limit: tpm,
        timeout_seconds: timeoutSeconds,
        input_price_per_1m_usd: inPrice,
        output_price_per_1m_usd: outPrice,
        is_active: form.is_active,
      };
      return apiRequest<ProviderChannel>('/api/admin/channels', {
        method: 'POST',
        body: payload,
      });
    },
    onSuccess: () => {
      toast.success(editing ? '渠道配置已更新并触发路由热刷新' : '渠道已创建并加入路由池');
      setDrawerOpen(false);
      queryClient.invalidateQueries({ queryKey: ['channels'] });
      queryClient.invalidateQueries({ queryKey: ['plugins'] });
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : '保存渠道失败');
    },
  });

  const toggleMutation = useMutation({
    mutationFn: ({ id, is_active }: { id: number; is_active: boolean }) =>
      apiRequest<ProviderChannel>(`/api/admin/channels/${id}`, {
        method: 'PATCH',
        body: { is_active },
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['channels'] });
      toast.success('渠道启用状态已更新');
    },
    onError: (err) => {
      toast.error(err instanceof ApiError ? err.message : '切换状态失败');
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: number) =>
      apiRequest(`/api/admin/channels/${id}`, { method: 'DELETE' }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['channels'] });
      queryClient.invalidateQueries({ queryKey: ['plugins'] });
      toast.success('渠道已删除并刷新路由器');
    },
    onError: (err) => {
      toast.error(err instanceof ApiError ? err.message : '删除渠道失败');
    },
  });

  const handleProbe = async (ch: ProviderChannel) => {
    setTestingId(ch.id);
    try {
      const res = await apiRequest<ProviderChannelTestResponse>(
        `/api/admin/channels/${ch.id}/test`,
        { method: 'POST' },
      );
      if (res.ok) {
        toast.success(
          `渠道 ${res.channel_name} 连通正常（${res.latency_ms} ms）`,
          { description: res.preview ? `返回预览：${res.preview}` : undefined },
        );
      } else {
        toast.error(
          `渠道 ${res.channel_name} 探测失败（${res.latency_ms} ms）`,
          { description: res.error ?? `HTTP ${res.status_code ?? 'unknown'}` },
        );
      }
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '探测请求失败');
    } finally {
      setTestingId(null);
    }
  };

  const openCreate = () => {
    setEditing(null);
    setForm(emptyChannelForm());
    setDrawerOpen(true);
  };

  const openEdit = (ch: ProviderChannel) => {
    setEditing(ch);
    setForm(formFromChannel(ch));
    setDrawerOpen(true);
  };

  const handleDelete = (ch: ProviderChannel) => {
    if (!window.confirm(`确认删除渠道「${ch.name}」（模型别名 ${ch.model_alias}）？`)) {
      return;
    }
    deleteMutation.mutate(ch.id);
  };

  const items = channelsQuery.data?.items ?? [];

  const groupedByAlias = useMemo(() => {
    const map = new Map<string, ProviderChannel[]>();
    for (const ch of items) {
      const list = map.get(ch.model_alias) ?? [];
      list.push(ch);
      map.set(ch.model_alias, list);
    }
    return Array.from(map.entries());
  }, [items]);

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    saveMutation.mutate();
  };

  return (
    <div className="space-y-5">
      {/* Toolbar */}
      <Card>
        <CardContent className="flex flex-wrap items-center justify-between gap-3 pt-4">
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative w-60">
              <Search className="pointer-events-none absolute left-2.5 top-2 h-4 w-4 text-muted-foreground" />
              <Input
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="搜索渠道名 / 别名 / 上游模型"
                className="h-8 pl-8 text-xs"
              />
            </div>
            <NativeSelect
              value={protocolFilter}
              onChange={(e) => setProtocolFilter(e.target.value)}
              className="h-8 w-32 text-xs"
            >
              <option value="">全部协议</option>
              <option value="openai">openai</option>
              <option value="anthropic">anthropic</option>
              <option value="gemini">gemini</option>
            </NativeSelect>
            <NativeSelect
              value={activeFilter}
              onChange={(e) => setActiveFilter(e.target.value)}
              className="h-8 w-28 text-xs"
            >
              <option value="">全部状态</option>
              <option value="true">仅启用</option>
              <option value="false">仅停用</option>
            </NativeSelect>
          </div>

          <div className="flex items-center gap-2">
            <div className="inline-flex items-center rounded-lg border border-border bg-muted/50 p-0.5">
              <button
                type="button"
                onClick={() => setViewMode('grouped')}
                className={cn(
                  'inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-xs font-medium cursor-pointer',
                  viewMode === 'grouped'
                    ? 'bg-card text-foreground shadow-2xs'
                    : 'text-muted-foreground hover:text-foreground',
                )}
              >
                <LayoutGrid className="h-3.5 w-3.5" />
                按别名分组
              </button>
              <button
                type="button"
                onClick={() => setViewMode('table')}
                className={cn(
                  'inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-xs font-medium cursor-pointer',
                  viewMode === 'table'
                    ? 'bg-card text-foreground shadow-2xs'
                    : 'text-muted-foreground hover:text-foreground',
                )}
              >
                <List className="h-3.5 w-3.5" />
                平铺表格
              </button>
            </div>
            <Button
              variant="outline"
              size="sm"
              onClick={() => channelsQuery.refetch()}
              disabled={channelsQuery.isFetching}
            >
              <RefreshCw className={cn('h-3.5 w-3.5', channelsQuery.isFetching && 'animate-spin')} />
            </Button>
            <Button size="sm" onClick={openCreate}>
              <Plus className="h-3.5 w-3.5" />
              新增渠道
            </Button>
          </div>
        </CardContent>
      </Card>

      {/* Channels List */}
      {items.length === 0 ? (
        <EmptyState
          title="尚未配置任何上游模型渠道"
          description="新增渠道后，可在「插件与槽位」页将插件槽位绑定至对应的 model_alias"
          action={
            <Button size="sm" onClick={openCreate}>
              <Plus className="h-3.5 w-3.5" />
              新增首个渠道
            </Button>
          }
        />
      ) : viewMode === 'grouped' ? (
        <div className="space-y-4">
          {groupedByAlias.map(([alias, list]) => {
            const activeCount = list.filter((c) => c.is_active).length;
            return (
              <Card key={alias}>
                <CardHeader className="flex flex-row items-center justify-between border-b border-border py-3">
                  <div className="flex items-center gap-2.5">
                    <CardTitle className="font-mono-num text-sm">{alias}</CardTitle>
                    <Badge variant="default">{list.length} 条渠道</Badge>
                    <Badge variant={activeCount > 0 ? 'success' : 'secondary'}>
                      {activeCount} 条启用
                    </Badge>
                  </div>
                  <span className="text-[11px] text-muted-foreground">
                    按 priority 升序分层，同层按 weight 加权随机分发
                  </span>
                </CardHeader>
                <CardContent className="p-0">
                  <ChannelTable
                    channels={list}
                    testingId={testingId}
                    onProbe={handleProbe}
                    onEdit={openEdit}
                    onDelete={handleDelete}
                    onToggle={(ch, checked) =>
                      toggleMutation.mutate({ id: ch.id, is_active: checked })
                    }
                    showAliasColumn={false}
                  />
                </CardContent>
              </Card>
            );
          })}
        </div>
      ) : (
        <Card>
          <CardContent className="p-0">
            <ChannelTable
              channels={items}
              testingId={testingId}
              onProbe={handleProbe}
              onEdit={openEdit}
              onDelete={handleDelete}
              onToggle={(ch, checked) =>
                toggleMutation.mutate({ id: ch.id, is_active: checked })
              }
              showAliasColumn
            />
          </CardContent>
        </Card>
      )}

      {/* Create / Edit Drawer */}
      <Dialog open={drawerOpen} onOpenChange={setDrawerOpen}>
        <DialogContent mode="drawer">
          <DialogHeader>
            <DialogTitle>{editing ? `编辑渠道：${editing.name}` : '新增上游模型渠道'}</DialogTitle>
            <DialogDescription>
              保存后后端将自动执行 LLMRouterService 热刷新；编辑时 API Key 留空则保留原密钥不变。
            </DialogDescription>
          </DialogHeader>
          <form onSubmit={handleSubmit} className="flex min-h-0 flex-1 flex-col">
            <DialogBody className="space-y-4">
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <Label htmlFor="ch-name">渠道名称（唯一）*</Label>
                  <Input
                    id="ch-name"
                    required
                    value={form.name}
                    onChange={(e) => setForm({ ...form, name: e.target.value })}
                    placeholder="例如 openai-gpt4o-mini-main"
                  />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="ch-alias">逻辑模型别名 (model_alias) *</Label>
                  <Input
                    id="ch-alias"
                    required
                    list="existing-model-aliases"
                    value={form.model_alias}
                    onChange={(e) => setForm({ ...form, model_alias: e.target.value })}
                    placeholder="例如 game-chat-fast"
                  />
                  <datalist id="existing-model-aliases">
                    {(channelsQuery.data?.model_aliases ?? []).map((a) => (
                      <option key={a} value={a} />
                    ))}
                  </datalist>
                </div>
              </div>

              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <Label htmlFor="ch-protocol">上游协议 *</Label>
                  <NativeSelect
                    id="ch-protocol"
                    value={form.provider_protocol}
                    onChange={(e) =>
                      setForm({
                        ...form,
                        provider_protocol: e.target.value as ProviderProtocol,
                      })
                    }
                  >
                    <option value="openai">openai (OpenAI Chat Completions 兼容)</option>
                    <option value="anthropic">anthropic (Anthropic Messages API)</option>
                    <option value="gemini">gemini (Google Gemini API)</option>
                  </NativeSelect>
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="ch-upstream">上游模型名 (upstream_model) *</Label>
                  <Input
                    id="ch-upstream"
                    required
                    value={form.upstream_model}
                    onChange={(e) => setForm({ ...form, upstream_model: e.target.value })}
                    placeholder="如 gpt-4o-mini / claude-3-5-haiku-latest"
                  />
                </div>
              </div>

              <div className="rounded-lg border border-border bg-muted/40 px-3 py-2 text-xs text-muted-foreground">
                {PROTOCOL_AUTH_HINT[form.provider_protocol]}
              </div>

              <div className="space-y-1.5">
                <Label htmlFor="ch-base">自定义 API Base URL（留空使用协议默认端点）</Label>
                <Input
                  id="ch-base"
                  value={form.api_base}
                  onChange={(e) => setForm({ ...form, api_base: e.target.value })}
                  placeholder={`默认：${PROTOCOL_DEFAULT_BASE[form.provider_protocol]}`}
                />
              </div>

              <div className="space-y-1.5">
                <Label htmlFor="ch-key">
                  API Key {editing ? `（当前脱敏：${editing.api_key_masked}，留空保持不变）` : '*'}
                </Label>
                <Input
                  id="ch-key"
                  type="password"
                  required={!editing}
                  value={form.api_key}
                  onChange={(e) => setForm({ ...form, api_key: e.target.value })}
                  placeholder={editing ? '留空保持原密钥不变' : '请输入上游 API Key'}
                />
              </div>

              <div className="grid grid-cols-2 gap-4 sm:grid-cols-3">
                <div className="space-y-1.5">
                  <Label htmlFor="ch-priority">优先级 (越小越优先)</Label>
                  <Input
                    id="ch-priority"
                    type="number"
                    value={form.priority}
                    onChange={(e) => setForm({ ...form, priority: e.target.value })}
                  />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="ch-weight">权重 (weight ≥ 1)</Label>
                  <Input
                    id="ch-weight"
                    type="number"
                    min={1}
                    value={form.weight}
                    onChange={(e) => setForm({ ...form, weight: e.target.value })}
                  />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="ch-timeout">超时秒数</Label>
                  <Input
                    id="ch-timeout"
                    type="number"
                    step="0.5"
                    min={1}
                    value={form.timeout_seconds}
                    onChange={(e) => setForm({ ...form, timeout_seconds: e.target.value })}
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-4">
                <div className="space-y-1.5">
                  <Label htmlFor="ch-rpm">单渠道 RPM 上限（留空不限）</Label>
                  <Input
                    id="ch-rpm"
                    type="number"
                    min={1}
                    value={form.rpm_limit}
                    onChange={(e) => setForm({ ...form, rpm_limit: e.target.value })}
                    placeholder="不限"
                  />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="ch-tpm">单渠道 TPM 上限（留空不限）</Label>
                  <Input
                    id="ch-tpm"
                    type="number"
                    min={1}
                    value={form.tpm_limit}
                    onChange={(e) => setForm({ ...form, tpm_limit: e.target.value })}
                    placeholder="不限"
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-4">
                <div className="space-y-1.5">
                  <Label htmlFor="ch-in-price">输入单价 (USD / 1M Token)</Label>
                  <Input
                    id="ch-in-price"
                    value={form.input_price_per_1m_usd}
                    onChange={(e) =>
                      setForm({ ...form, input_price_per_1m_usd: e.target.value })
                    }
                    className="font-mono-num"
                  />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="ch-out-price">输出单价 (USD / 1M Token)</Label>
                  <Input
                    id="ch-out-price"
                    value={form.output_price_per_1m_usd}
                    onChange={(e) =>
                      setForm({ ...form, output_price_per_1m_usd: e.target.value })
                    }
                    className="font-mono-num"
                  />
                </div>
              </div>

              <div className="flex items-center justify-between rounded-lg border border-border px-3.5 py-2.5">
                <div>
                  <p className="text-xs font-medium">启用该渠道</p>
                  <p className="text-[11px] text-muted-foreground">
                    停用后渠道立即移出路由候选集，不影响已有绑定关系
                  </p>
                </div>
                <Switch
                  checked={form.is_active}
                  onCheckedChange={(checked) => setForm({ ...form, is_active: checked })}
                />
              </div>
            </DialogBody>
            <DialogFooter>
              <Button variant="outline" onClick={() => setDrawerOpen(false)}>
                取消
              </Button>
              <Button type="submit" disabled={saveMutation.isPending}>
                {saveMutation.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : null}
                {editing ? '保存修改' : '创建渠道'}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function ChannelTable({
  channels,
  testingId,
  onProbe,
  onEdit,
  onDelete,
  onToggle,
  showAliasColumn,
}: {
  channels: ProviderChannel[];
  testingId: number | null;
  onProbe: (ch: ProviderChannel) => void;
  onEdit: (ch: ProviderChannel) => void;
  onDelete: (ch: ProviderChannel) => void;
  onToggle: (ch: ProviderChannel, active: boolean) => void;
  showAliasColumn: boolean;
}) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-xs">
        <thead>
          <tr className="border-b border-border bg-muted/30 text-muted-foreground">
            <th className="px-4 py-2.5 font-medium">渠道名称</th>
            {showAliasColumn ? <th className="px-3 py-2.5 font-medium">模型别名</th> : null}
            <th className="px-3 py-2.5 font-medium">协议 / 上游模型</th>
            <th className="px-3 py-2.5 font-medium">密钥 (脱敏)</th>
            <th className="px-3 py-2.5 text-right font-medium">优先级 / 权重</th>
            <th className="px-3 py-2.5 text-right font-medium">RPM / TPM</th>
            <th className="px-3 py-2.5 text-right font-medium">单价 (USD/1M)</th>
            <th className="px-3 py-2.5 font-medium">状态</th>
            <th className="px-4 py-2.5 text-right font-medium">操作</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {channels.map((ch) => (
            <tr key={ch.id} className="hover:bg-muted/30">
              <td className="px-4 py-3">
                <div className="font-medium text-foreground">{ch.name}</div>
                <div className="mt-0.5 max-w-[220px] truncate text-[11px] text-muted-foreground">
                  {ch.api_base || PROTOCOL_DEFAULT_BASE[ch.provider_protocol]}
                </div>
              </td>
              {showAliasColumn ? (
                <td className="px-3 py-3 font-mono-num font-medium">{ch.model_alias}</td>
              ) : null}
              <td className="px-3 py-3">
                <div className="flex items-center gap-1.5">
                  <ProtocolBadge protocol={ch.provider_protocol} />
                  <span className="font-mono-num">{ch.upstream_model}</span>
                </div>
              </td>
              <td className="px-3 py-3 font-mono-num text-muted-foreground">
                {ch.api_key_masked}
              </td>
              <td className="px-3 py-3 text-right font-mono-num">
                P{ch.priority} / W{ch.weight}
              </td>
              <td className="px-3 py-3 text-right font-mono-num text-muted-foreground">
                {ch.rpm_limit ? formatInt(ch.rpm_limit) : '∞'} /{' '}
                {ch.tpm_limit ? formatInt(ch.tpm_limit) : '∞'}
              </td>
              <td className="px-3 py-3 text-right font-mono-num">
                <div>入 ${Number(ch.input_price_per_1m_usd).toFixed(4)}</div>
                <div className="text-muted-foreground">
                  出 ${Number(ch.output_price_per_1m_usd).toFixed(4)}
                </div>
              </td>
              <td className="px-3 py-3">
                <div className="flex items-center gap-2">
                  <Switch
                    checked={ch.is_active}
                    onCheckedChange={(checked) => onToggle(ch, checked)}
                  />
                  <ActiveBadge active={ch.is_active} />
                </div>
              </td>
              <td className="px-4 py-3 text-right">
                <div className="inline-flex items-center gap-1">
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => onProbe(ch)}
                    disabled={testingId === ch.id}
                    title="测试连通性"
                  >
                    {testingId === ch.id ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Play className="h-3.5 w-3.5" />
                    )}
                    探测
                  </Button>
                  <Button variant="ghost" size="icon" onClick={() => onEdit(ch)} title="编辑">
                    <Pencil className="h-3.5 w-3.5" />
                  </Button>
                  <Button
                    variant="ghost"
                    size="icon"
                    onClick={() => onDelete(ch)}
                    title="删除"
                    className="text-destructive hover:text-destructive"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </Button>
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
