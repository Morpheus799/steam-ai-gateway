import { useEffect, useMemo, useRef, useState, type DragEvent, type FormEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertCircle,
  CheckCircle2,
  Code2,
  Download,
  FileArchive,
  FolderSync,
  Loader2,
  Save,
  Search,
  Sliders,
  Trash2,
  Upload,
  X,
} from 'lucide-react';
import { toast } from 'sonner';

import { PluginIcon } from '@/components/PluginIcon';
import { ActiveBadge, ModalityBadges } from '@/components/StatusBadges';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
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
import { Input, Label, Textarea } from '@/components/ui/input';
import { Switch } from '@/components/ui/switch';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { ApiError, apiDownloadFile, apiRequest, buildQueryString } from '@/lib/api';
import { cn, parseJsonObjectField, parsePositiveInt, stringifyJsonPretty } from '@/lib/utils';
import type {
  PluginBindingItem,
  PluginBindingUpdatePayload,
  PluginConfigItem,
  PluginConfigUpdatePayload,
  PluginDeleteResponse,
  PluginListResponse,
  PluginRescanResponse,
  PluginUploadResponse,
} from '@/types/api';

export function PluginsPage() {
  const queryClient = useQueryClient();
  const [searchQuery, setSearchQuery] = useState('');
  const [appIdFilter, setAppIdFilter] = useState('');
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<PluginConfigItem | null>(null);
  const [deleteDiskFile, setDeleteDiskFile] = useState(true);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploadOverwrite, setUploadOverwrite] = useState(true);
  const [uploadDragging, setUploadDragging] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [downloadingName, setDownloadingName] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [rescanReport, setRescanReport] = useState<PluginRescanResponse | null>(null);

  const queryParams = useMemo(
    () => ({
      q: searchQuery.trim() || undefined,
      app_id: parsePositiveInt(appIdFilter),
    }),
    [searchQuery, appIdFilter],
  );

  const pluginsQuery = useQuery({
    queryKey: ['plugins', queryParams],
    queryFn: () =>
      apiRequest<PluginListResponse>(`/api/admin/plugins${buildQueryString(queryParams)}`),
  });

  const rescanMutation = useMutation({
    mutationFn: () =>
      apiRequest<PluginRescanResponse>('/api/admin/plugins/rescan', { method: 'POST' }),
    onSuccess: (report) => {
      setRescanReport(report);
      toast.success(`插件目录重扫完成，共同步 ${report.synced_configs} 项配置`);
      queryClient.invalidateQueries({ queryKey: ['plugins'] });
    },
    onError: (err) => {
      toast.error(err instanceof ApiError ? err.message : '插件重载失败，已保持旧注册表不变');
    },
  });

  const quickToggleMutation = useMutation({
    mutationFn: ({ id, is_active }: { id: number; is_active: boolean }) =>
      apiRequest<PluginConfigItem>(`/api/admin/plugins/${id}`, {
        method: 'PATCH',
        body: { is_active },
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['plugins'] });
      toast.success('插件开关状态已更新');
    },
    onError: (err) => {
      toast.error(err instanceof ApiError ? err.message : '更新插件状态失败');
    },
  });

  const deleteMutation = useMutation({
    mutationFn: ({ id, deleteFile }: { id: number; deleteFile: boolean }) =>
      apiRequest<PluginDeleteResponse>(
        `/api/admin/plugins/${id}${buildQueryString({ delete_file: deleteFile })}`,
        { method: 'DELETE' },
      ),
    onSuccess: (res) => {
      setDeleteTarget(null);
      if (selectedId !== null && res.deleted_config_ids.includes(selectedId)) {
        setSelectedId(null);
      }
      queryClient.invalidateQueries({ queryKey: ['plugins'] });
      if (res.file_deleted && res.deleted_filename) {
        toast.success(
          `已卸载插件 ${res.plugin_name}，删除磁盘文件 ${res.deleted_filename} 及 ${res.deleted_config_ids.length} 条配置记录`,
        );
      } else {
        toast.success(
          `已删除插件 ${res.plugin_name} 的 ${res.deleted_config_ids.length} 条数据库配置记录`,
        );
      }
    },
    onError: (err) => {
      toast.error(err instanceof ApiError ? err.message : '删除插件失败');
    },
  });

  const uploadMutation = useMutation({
    mutationFn: ({ file, overwrite }: { file: File; overwrite: boolean }) => {
      const form = new FormData();
      form.append('file', file);
      form.append('overwrite', overwrite ? 'true' : 'false');
      return apiRequest<PluginUploadResponse>('/api/admin/plugins/upload', {
        method: 'POST',
        body: form,
      });
    },
    onSuccess: (res) => {
      setUploadOpen(false);
      setUploadFile(null);
      setUploadError(null);
      setRescanReport({
        added: res.added,
        updated: res.updated,
        removed: res.removed,
        unchanged: res.unchanged,
        synced_configs: res.synced_configs,
      });
      queryClient.invalidateQueries({ queryKey: ['plugins'] });
      toast.success(
        `已上传并重载 ${res.filename}（新增 ${res.added.length} / 更新 ${res.updated.length}，同步 ${res.synced_configs} 项配置）`,
      );
    },
    onError: (err) => {
      const msg = err instanceof ApiError ? err.message : '上传或重载插件失败，已回滚原状态';
      setUploadError(msg);
      toast.error(msg);
    },
  });

  const handleDownloadPlugin = async (cfg: PluginConfigItem) => {
    if (!cfg.source_filename || downloadingName === cfg.plugin_name) return;
    setDownloadingName(cfg.plugin_name);
    try {
      const savedName = await apiDownloadFile(
        `/api/admin/plugins/${encodeURIComponent(cfg.plugin_name)}/download`,
        cfg.source_filename,
      );
      toast.success(`已开始下载插件文件 ${savedName}`);
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : '下载插件文件失败');
    } finally {
      setDownloadingName(null);
    }
  };

  const openUploadModal = () => {
    setUploadFile(null);
    setUploadOverwrite(true);
    setUploadError(null);
    setUploadDragging(false);
    setUploadOpen(true);
  };

  const handleDropFile = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setUploadDragging(false);
    const dropped = e.dataTransfer.files?.[0];
    if (dropped) {
      setUploadFile(dropped);
      setUploadError(null);
    }
  };

  const items = pluginsQuery.data?.items ?? [];
  const summary = pluginsQuery.data?.summary;
  const availableAliases = pluginsQuery.data?.available_model_aliases ?? [];
  const selectedPlugin = items.find((p) => p.id === selectedId) ?? null;

  const samePluginConfigCount = deleteTarget
    ? items.filter((p) => p.plugin_name === deleteTarget.plugin_name).length
    : 0;

  const openDeleteModal = (cfg: PluginConfigItem) => {
    setDeleteTarget(cfg);
    setDeleteDiskFile(Boolean(cfg.source_filename));
  };

  return (
    <div className="space-y-5">
      {/* Top Inventory Summary + Rescan */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
        <SummaryStat label="配置记录总数" value={summary?.total_configs ?? 0} />
        <SummaryStat label="已启用配置" value={summary?.active_configs ?? 0} />
        <SummaryStat label="已加载插件" value={summary?.loaded_plugins ?? 0} />
        <SummaryStat label="ZIP 压缩包插件" value={summary?.zip_plugins ?? 0} />
        <SummaryStat label="独立 PY 插件" value={summary?.py_plugins ?? 0} />
      </div>

      {rescanReport ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-4 py-3 text-xs">
          <div className="flex flex-wrap items-center gap-2 text-emerald-700 dark:text-emerald-300">
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            <span className="font-medium">增量重扫结果：</span>
            <span>新增 {rescanReport.added.length}</span>
            <span>更新 {rescanReport.updated.length}</span>
            <span>移除 {rescanReport.removed.length}</span>
            <span>未变 {rescanReport.unchanged.length}</span>
            <span>同步配置 {rescanReport.synced_configs}</span>
          </div>
          <Button variant="ghost" size="sm" onClick={() => setRescanReport(null)}>
            关闭
          </Button>
        </div>
      ) : null}

      {/* Filter & Actions */}
      <Card>
        <CardContent className="flex flex-wrap items-center justify-between gap-3 pt-4">
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative w-60">
              <Search className="pointer-events-none absolute left-2.5 top-2 h-4 w-4 text-muted-foreground" />
              <Input
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="搜索插件名 / 展示名"
                className="h-8 pl-8 text-xs"
              />
            </div>
            <Input
              value={appIdFilter}
              onChange={(e) => setAppIdFilter(e.target.value)}
              placeholder="筛选 AppID"
              className="h-8 w-32 text-xs font-mono-num"
            />
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" onClick={openUploadModal}>
              <Upload className="h-3.5 w-3.5" />
              上传插件
            </Button>
            <Button
              size="sm"
              variant="outline"
              onClick={() => rescanMutation.mutate()}
              disabled={rescanMutation.isPending}
            >
              {rescanMutation.isPending ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <FolderSync className="h-3.5 w-3.5" />
              )}
              重新扫描插件目录
            </Button>
          </div>
        </CardContent>
      </Card>

      {/* Plugin Cards */}
      {items.length === 0 ? (
        <EmptyState
          title="未找到匹配的插件配置"
          description="将 .zip 插件包或 .py 脚本放入 plugins/ 目录后点击「重新扫描插件目录」"
        />
      ) : (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {items.map((cfg) => {
            const boundSlots = cfg.llm_bindings.filter(
              (b) => b.is_active && b.model_alias.trim() !== '',
            ).length;
            const totalSlots = cfg.llm_bindings.length;
            return (
              <Card
                key={cfg.id}
                className="flex flex-col justify-between transition-colors hover:border-primary/40"
              >
                <CardContent className="p-5">
                  <div className="flex items-start justify-between gap-3">
                    <div className="flex min-w-0 items-center gap-3">
                      <PluginIcon
                        pluginName={cfg.plugin_name}
                        hasIcon={cfg.has_icon}
                        iconEtag={cfg.icon_etag}
                        size={40}
                      />
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5">
                          <h3 className="truncate text-sm font-semibold">{cfg.display_name}</h3>
                          <Badge variant="outline" className="font-mono-num">
                            v{cfg.version}
                          </Badge>
                        </div>
                        <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
                          <span className="font-mono-num">{cfg.plugin_name}</span>
                          <span>·</span>
                          <span className="font-mono-num">AppID {cfg.app_id}</span>
                        </div>
                      </div>
                    </div>
                    <Switch
                      checked={cfg.is_active}
                      onCheckedChange={(checked) =>
                        quickToggleMutation.mutate({ id: cfg.id, is_active: checked })
                      }
                    />
                  </div>

                  <p className="mt-3 line-clamp-2 min-h-[32px] text-xs text-muted-foreground">
                    {cfg.description || '无插件说明'}
                  </p>

                  <div className="mt-3 flex flex-wrap items-center gap-1.5">
                    <ActiveBadge active={cfg.is_active} />
                    {cfg.package_format ? (
                      <Badge variant={cfg.package_format === 'zip' ? 'purple' : 'info'}>
                        {cfg.package_format.toUpperCase()}
                      </Badge>
                    ) : null}
                    {!cfg.loaded ? (
                      <Badge variant="destructive">未加载</Badge>
                    ) : null}
                    <Badge variant="secondary">
                      {summarizePluginContextLabel(cfg)}
                    </Badge>
                    <Badge variant={boundSlots === totalSlots && totalSlots > 0 ? 'success' : 'warning'}>
                      槽位 {boundSlots}/{totalSlots} 已激活
                    </Badge>
                  </div>

                  <div className="mt-4 flex items-center justify-between gap-2 border-t border-border pt-3">
                    <span className="truncate text-[11px] text-muted-foreground font-mono-num">
                      最大输入 {cfg.max_input_chars} 字符 · 上限 {cfg.max_llm_calls_per_request} 次 LLM
                    </span>
                    <div className="flex shrink-0 items-center gap-1.5">
                      <Button size="sm" variant="outline" onClick={() => setSelectedId(cfg.id)}>
                        <Sliders className="h-3.5 w-3.5" />
                        配置槽位
                      </Button>
                      {cfg.source_filename ? (
                        <Button
                          size="icon"
                          variant="ghost"
                          title={`下载插件文件 (${cfg.source_filename})`}
                          disabled={downloadingName === cfg.plugin_name}
                          onClick={() => void handleDownloadPlugin(cfg)}
                        >
                          {downloadingName === cfg.plugin_name ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : (
                            <Download className="h-3.5 w-3.5" />
                          )}
                        </Button>
                      ) : null}
                      <Button
                        size="icon"
                        variant="ghost"
                        title="删除或卸载插件"
                        className="text-destructive hover:text-destructive"
                        onClick={() => openDeleteModal(cfg)}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  </div>
                </CardContent>
              </Card>
            );
          })}
        </div>
      )}

      {/* Plugin Detail & Slot Drawer */}
      <Dialog open={selectedPlugin !== null} onOpenChange={(open) => !open && setSelectedId(null)}>
        <DialogContent mode="drawer" className="max-w-3xl">
          {selectedPlugin ? (
            <PluginDetailDrawerBody
              plugin={selectedPlugin}
              availableAliases={availableAliases}
              downloading={downloadingName === selectedPlugin.plugin_name}
              onDownload={() => void handleDownloadPlugin(selectedPlugin)}
              onSaved={() => queryClient.invalidateQueries({ queryKey: ['plugins'] })}
            />
          ) : null}
        </DialogContent>
      </Dialog>

      {/* Delete / Uninstall Plugin Modal */}
      <Dialog
        open={deleteTarget !== null}
        onOpenChange={(open) => !open && setDeleteTarget(null)}
      >
        <DialogContent mode="modal">
          {deleteTarget ? (
            <>
              <DialogHeader>
                <DialogTitle className="flex items-center gap-2">
                  <Trash2 className="h-4 w-4 text-destructive" />
                  删除插件：{deleteTarget.display_name}
                </DialogTitle>
                <DialogDescription className="font-mono-num">
                  {deleteTarget.plugin_name} · AppID {deleteTarget.app_id}
                  {deleteTarget.source_filename ? ` · plugins/${deleteTarget.source_filename}` : ''}
                </DialogDescription>
              </DialogHeader>
              <DialogBody className="space-y-3 text-xs">
                {deleteTarget.source_filename ? (
                  <>
                    <div className="flex items-center justify-between gap-3 rounded-lg border border-border px-3.5 py-3">
                      <div className="space-y-0.5">
                        <p className="font-medium text-foreground">
                          同时卸载磁盘插件文件（plugins/{deleteTarget.source_filename}）
                        </p>
                        <p className="text-[11px] text-muted-foreground">
                          删除文件并触发注册表重载，同时清理该插件关联的全部数据库配置与槽位绑定
                        </p>
                      </div>
                      <Switch checked={deleteDiskFile} onCheckedChange={setDeleteDiskFile} />
                    </div>

                    {deleteDiskFile && samePluginConfigCount > 1 ? (
                      <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-amber-700 dark:text-amber-300">
                        当前插件共关联 {samePluginConfigCount} 条 AppID 配置记录；卸载磁盘文件将同时删除全部关联配置。
                      </div>
                    ) : null}

                    {!deleteDiskFile ? (
                      <div className="rounded-lg border border-border bg-muted/40 px-3 py-2 text-muted-foreground">
                        仅删除当前 AppID 的数据库配置记录；磁盘文件保留在 plugins/ 目录，下次重启或重扫目录时将重新同步。
                      </div>
                    ) : (
                      <div className="rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-destructive">
                        此操作将永久删除磁盘上的 plugins/{deleteTarget.source_filename} 文件且无法撤回。
                      </div>
                    )}
                  </>
                ) : (
                  <div className="rounded-lg border border-border bg-muted/40 px-3 py-2 text-muted-foreground">
                    该插件未关联磁盘文件，确认后仅删除当前数据库配置记录与槽位绑定。
                  </div>
                )}
              </DialogBody>
              <DialogFooter>
                <Button variant="outline" onClick={() => setDeleteTarget(null)}>
                  取消
                </Button>
                <Button
                  variant="destructive"
                  disabled={deleteMutation.isPending}
                  onClick={() =>
                    deleteMutation.mutate({
                      id: deleteTarget.id,
                      deleteFile: Boolean(deleteTarget.source_filename) && deleteDiskFile,
                    })
                  }
                >
                  {deleteMutation.isPending ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : null}
                  {Boolean(deleteTarget.source_filename) && deleteDiskFile
                    ? '确认卸载并删除文件'
                    : '确认删除配置'}
                </Button>
              </DialogFooter>
            </>
          ) : null}
        </DialogContent>
      </Dialog>

      {/* Upload Plugin Modal */}
      <Dialog open={uploadOpen} onOpenChange={(open) => !uploadMutation.isPending && setUploadOpen(open)}>
        <DialogContent mode="modal">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <Upload className="h-4 w-4 text-primary" />
              上传插件包或脚本
            </DialogTitle>
            <DialogDescription>
              支持上传 .zip 压缩包或 .py 单文件插件（最大 20 MB），上传后自动热重载并同步配置；若校验失败将自动回滚磁盘文件。
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="space-y-4 text-xs">
            <input
              ref={fileInputRef}
              type="file"
              accept=".zip,.py"
              className="hidden"
              onChange={(e) => {
                const picked = e.target.files?.[0] ?? null;
                setUploadFile(picked);
                setUploadError(null);
                e.target.value = '';
              }}
            />

            <div
              onDragOver={(e) => {
                e.preventDefault();
                setUploadDragging(true);
              }}
              onDragLeave={() => setUploadDragging(false)}
              onDrop={handleDropFile}
              onClick={() => fileInputRef.current?.click()}
              className={cn(
                'flex cursor-pointer flex-col items-center justify-center gap-2 rounded-xl border-2 border-dashed px-4 py-8 text-center transition-colors',
                uploadDragging
                  ? 'border-primary bg-primary/5'
                  : 'border-border hover:border-primary/50 hover:bg-muted/30',
              )}
            >
              <FileArchive className="h-7 w-7 text-muted-foreground" />
              <div className="space-y-1">
                <p className="text-sm font-medium text-foreground">
                  点击选择插件文件，或将 .zip / .py 文件拖拽至此
                </p>
                <p className="text-[11px] text-muted-foreground">
                  文件名不能以 . 或 _ 开头；ZIP 包需在根目录包含 main.py
                </p>
              </div>
            </div>

            {uploadFile ? (
              <div className="flex items-center justify-between gap-3 rounded-lg border border-border bg-muted/30 px-3.5 py-2.5">
                <div className="min-w-0">
                  <p className="truncate font-medium text-foreground font-mono-num">
                    {uploadFile.name}
                  </p>
                  <p className="text-[11px] text-muted-foreground font-mono-num">
                    {formatByteSize(uploadFile.size)}
                  </p>
                </div>
                <Button
                  size="icon"
                  variant="ghost"
                  title="移除已选文件"
                  onClick={() => {
                    setUploadFile(null);
                    setUploadError(null);
                  }}
                >
                  <X className="h-3.5 w-3.5" />
                </Button>
              </div>
            ) : null}

            <div className="flex items-center justify-between gap-3 rounded-lg border border-border px-3.5 py-3">
              <div className="space-y-0.5">
                <p className="font-medium text-foreground">覆盖同名插件文件</p>
                <p className="text-[11px] text-muted-foreground">
                  启用时允许覆盖 plugins/ 目录下同名文件并执行热更新；关闭时遇到重名文件返回冲突提示
                </p>
              </div>
              <Switch checked={uploadOverwrite} onCheckedChange={setUploadOverwrite} />
            </div>

            {uploadError ? (
              <div className="flex items-start gap-2 rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-destructive">
                <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <span className="break-all">{uploadError}</span>
              </div>
            ) : null}
          </DialogBody>
          <DialogFooter>
            <Button
              variant="outline"
              disabled={uploadMutation.isPending}
              onClick={() => setUploadOpen(false)}
            >
              取消
            </Button>
            <Button
              disabled={!uploadFile || uploadMutation.isPending}
              onClick={() => {
                if (uploadFile) {
                  setUploadError(null);
                  uploadMutation.mutate({ file: uploadFile, overwrite: uploadOverwrite });
                }
              }}
            >
              {uploadMutation.isPending ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Upload className="h-4 w-4" />
              )}
              上传并热加载
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function formatByteSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function summarizePluginContextLabel(cfg: PluginConfigItem): string {
  const hasEncrypted = cfg.llm_bindings.some((b) => b.context_mode === 'encrypted_client');
  const hasServer = cfg.llm_bindings.some((b) => b.context_mode === 'server_session');
  if (hasEncrypted && hasServer) return '混合上下文';
  if (hasEncrypted) return '加密回传';
  if (hasServer) return '服务端会话';
  return '无状态';
}

function resolveSlotContextBadge(
  binding: PluginBindingItem,
): { label: string; variant: 'secondary' | 'outline'; title: string } {
  if (binding.context_mode === 'encrypted_client') {
    const title =
      binding.max_context_bytes !== null
        ? `单次密文体积上限 ${formatByteSize(binding.max_context_bytes)}（不按轮数裁剪，历史由插件管理）`
        : '使用全局默认单次密文体积上限（不按轮数裁剪，历史由插件管理）';
    return {
      label: `上下文：加密回传${binding.anti_rollback ? ' · 防回滚' : ''}`,
      variant: 'secondary',
      title,
    };
  }
  if (binding.context_mode === 'server_session') {
    const extras: string[] = [];
    if (binding.max_context_bytes !== null) {
      extras.push(`体积上限 ${formatByteSize(binding.max_context_bytes)}`);
    }
    if (binding.max_history_turns !== null) {
      extras.push(`槽位滑窗 ${binding.max_history_turns} 轮`);
    }
    return {
      label: '上下文：服务端会话',
      variant: 'secondary',
      title: extras.length > 0 ? extras.join('，') : '由槽位清单声明的网关 Redis 服务端会话',
    };
  }
  return {
    label: '上下文：无状态',
    variant: 'outline',
    title: '单轮无状态调用，不保存多轮对话历史',
  };
}

function resolveSlotThinkingBadge(
  binding: PluginBindingItem,
  pluginSettings: Record<string, unknown> | null,
): { label: string; variant: 'secondary' | 'outline' } {
  const settings = pluginSettings ?? {};
  const mergedExtra: Record<string, unknown> = {};
  const globalExtra = settings.extra_body;
  if (globalExtra && typeof globalExtra === 'object' && !Array.isArray(globalExtra)) {
    Object.assign(mergedExtra, globalExtra as Record<string, unknown>);
  }
  const slotExtra = settings[`${binding.slot_name}_extra_body`];
  if (slotExtra && typeof slotExtra === 'object' && !Array.isArray(slotExtra)) {
    Object.assign(mergedExtra, slotExtra as Record<string, unknown>);
  }

  if (typeof mergedExtra.enable_thinking === 'boolean') {
    return mergedExtra.enable_thinking
      ? { label: '思考：开启', variant: 'secondary' }
      : { label: '思考：关闭', variant: 'outline' };
  }
  const thinkingObj = mergedExtra.thinking;
  if (thinkingObj && typeof thinkingObj === 'object' && !Array.isArray(thinkingObj)) {
    const tType = (thinkingObj as Record<string, unknown>).type;
    if (tType === 'disabled') return { label: '思考：关闭', variant: 'outline' };
    if (tType === 'enabled') return { label: '思考：开启', variant: 'secondary' };
  }
  if (typeof settings.disable_thinking === 'boolean') {
    return settings.disable_thinking
      ? { label: '思考：关闭', variant: 'outline' }
      : { label: '思考：开启', variant: 'secondary' };
  }
  const effort = binding.default_reasoning_effort;
  if (effort === 'none') {
    return { label: '思考：关闭', variant: 'outline' };
  }
  if (effort && effort !== 'auto') {
    return { label: `思考：开启 (${effort})`, variant: 'secondary' };
  }
  return { label: '思考：模型默认', variant: 'outline' };
}

function SummaryStat({ label, value }: { label: string; value: number }) {
  return (
    <Card>
      <CardContent className="p-3.5">
        <div className="text-[11px] text-muted-foreground">{label}</div>
        <div className="mt-1 text-lg font-semibold font-mono-num">{value}</div>
      </CardContent>
    </Card>
  );
}

function PluginDetailDrawerBody({
  plugin,
  availableAliases,
  downloading,
  onDownload,
  onSaved,
}: {
  plugin: PluginConfigItem;
  availableAliases: string[];
  downloading: boolean;
  onDownload: () => void;
  onSaved: () => void;
}) {
  return (
    <>
      <DialogHeader>
        <div className="flex items-start justify-between gap-3 pr-8">
          <div className="flex min-w-0 items-center gap-3">
            <PluginIcon
              pluginName={plugin.plugin_name}
              hasIcon={plugin.has_icon}
              iconEtag={plugin.icon_etag}
              size={36}
            />
            <div className="min-w-0">
              <DialogTitle className="flex items-center gap-2">
                <span className="truncate">{plugin.display_name}</span>
                <Badge variant="outline" className="font-mono-num">
                  AppID {plugin.app_id}
                </Badge>
              </DialogTitle>
              <DialogDescription className="font-mono-num">
                {plugin.plugin_name} · v{plugin.version}
                {plugin.author ? ` · ${plugin.author}` : ''}
                {plugin.file_hash ? ` · sha256:${plugin.file_hash.slice(0, 12)}` : ''}
              </DialogDescription>
            </div>
          </div>
          {plugin.source_filename ? (
            <Button
              size="sm"
              variant="outline"
              className="shrink-0"
              disabled={downloading}
              onClick={onDownload}
            >
              {downloading ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Download className="h-3.5 w-3.5" />
              )}
              下载 {plugin.source_filename}
            </Button>
          ) : null}
        </div>
      </DialogHeader>

      <DialogBody>
        <Tabs defaultValue="slots">
          <TabsList className="w-full justify-start">
            <TabsTrigger value="slots">
              LLM 槽位绑定与风控 ({plugin.llm_bindings.length})
            </TabsTrigger>
            <TabsTrigger value="policy">基础与会话策略</TabsTrigger>
          </TabsList>

          <TabsContent value="slots" className="space-y-4">
            {plugin.llm_bindings.length === 0 ? (
              <EmptyState title="该插件未声明 LLM 槽位" />
            ) : (
              plugin.llm_bindings.map((binding) => (
                <SlotBindingEditorCard
                  key={binding.id}
                  pluginConfigId={plugin.id}
                  pluginSettings={plugin.plugin_settings}
                  binding={binding}
                  availableAliases={availableAliases}
                  onSaved={onSaved}
                />
              ))
            )}
          </TabsContent>

          <TabsContent value="policy">
            <PluginPolicyEditor plugin={plugin} onSaved={onSaved} />
          </TabsContent>
        </Tabs>
      </DialogBody>
    </>
  );
}

function PluginPolicyEditor({
  plugin,
  onSaved,
}: {
  plugin: PluginConfigItem;
  onSaved: () => void;
}) {
  const [isActive, setIsActive] = useState(plugin.is_active);
  const [maxInputChars, setMaxInputChars] = useState(String(plugin.max_input_chars));
  const [maxCalls, setMaxCalls] = useState(String(plugin.max_llm_calls_per_request));
  const [maxHistoryTurns, setMaxHistoryTurns] = useState(String(plugin.max_history_turns));
  const [maxTotalTurns, setMaxTotalTurns] = useState(String(plugin.max_total_turns));
  const [idleTtl, setIdleTtl] = useState(String(plugin.session_idle_ttl_seconds));
  const [maxLifetime, setMaxLifetime] = useState(String(plugin.session_max_lifetime_seconds));
  const [maxConcurrent, setMaxConcurrent] = useState(String(plugin.max_concurrent_sessions));
  const [settingsText, setSettingsText] = useState(() =>
    stringifyJsonPretty(plugin.plugin_settings),
  );

  useEffect(() => {
    setIsActive(plugin.is_active);
    setMaxInputChars(String(plugin.max_input_chars));
    setMaxCalls(String(plugin.max_llm_calls_per_request));
    setMaxHistoryTurns(String(plugin.max_history_turns));
    setMaxTotalTurns(String(plugin.max_total_turns));
    setIdleTtl(String(plugin.session_idle_ttl_seconds));
    setMaxLifetime(String(plugin.session_max_lifetime_seconds));
    setMaxConcurrent(String(plugin.max_concurrent_sessions));
    setSettingsText(stringifyJsonPretty(plugin.plugin_settings));
  }, [plugin]);

  const jsonCheck = useMemo(() => parseJsonObjectField(settingsText), [settingsText]);
  const serverSessionSlots = useMemo(
    () => plugin.llm_bindings.filter((b) => b.context_mode === 'server_session'),
    [plugin.llm_bindings],
  );

  const saveMutation = useMutation({
    mutationFn: () => {
      if (!jsonCheck.ok) throw new Error(jsonCheck.error);
      const payload: PluginConfigUpdatePayload = {
        is_active: isActive,
        max_input_chars: Number(maxInputChars),
        max_llm_calls_per_request: Number(maxCalls),
        max_history_turns: Number(maxHistoryTurns),
        max_total_turns: Number(maxTotalTurns),
        session_idle_ttl_seconds: Number(idleTtl),
        session_max_lifetime_seconds: Number(maxLifetime),
        max_concurrent_sessions: Number(maxConcurrent),
        plugin_settings: jsonCheck.value,
      };
      return apiRequest<PluginConfigItem>(`/api/admin/plugins/${plugin.id}`, {
        method: 'PATCH',
        body: payload,
      });
    },
    onSuccess: () => {
      toast.success('插件基础与会话策略已保存');
      onSaved();
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : '保存策略失败');
    },
  });

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    saveMutation.mutate();
  };

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      <div className="flex items-center justify-between rounded-lg border border-border px-4 py-3">
        <div>
          <p className="text-xs font-medium">启用插件（AppID {plugin.app_id}）</p>
          <p className="text-[11px] text-muted-foreground">
            未启用时玩家调用 /api/game/{plugin.plugin_name} 将返回 403
          </p>
        </div>
        <Switch checked={isActive} onCheckedChange={setIsActive} />
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <div className="space-y-1.5">
          <Label>默认最大输入字符数</Label>
          <Input
            type="number"
            min={1}
            value={maxInputChars}
            onChange={(e) => setMaxInputChars(e.target.value)}
          />
        </div>
        <div className="space-y-1.5">
          <Label>单次请求 LLM 调用上限</Label>
          <Input
            type="number"
            min={1}
            value={maxCalls}
            onChange={(e) => setMaxCalls(e.target.value)}
          />
        </div>
      </div>

      {serverSessionSlots.length > 0 ? (
        <div className="rounded-lg border border-border bg-muted/30 p-4 space-y-3">
          <div className="space-y-0.5">
            <div className="text-xs font-semibold">网关托管上下文生命周期限制（5 项）</div>
            <p className="text-[11px] text-muted-foreground">
              仅作用于清单声明为 server_session 的槽位（
              {serverSessionSlots.map((s) => s.slot_name).join('、')}
              ）；无状态与加密回传槽位不受以下限制
            </p>
          </div>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
            <div className="space-y-1">
              <Label>滑动窗口轮数 (max_history_turns)</Label>
              <Input
                type="number"
                min={1}
                value={maxHistoryTurns}
                onChange={(e) => setMaxHistoryTurns(e.target.value)}
              />
            </div>
            <div className="space-y-1">
              <Label>会话总轮数上限 (max_total_turns)</Label>
              <Input
                type="number"
                min={1}
                value={maxTotalTurns}
                onChange={(e) => setMaxTotalTurns(e.target.value)}
              />
            </div>
            <div className="space-y-1">
              <Label>最大并发会话数</Label>
              <Input
                type="number"
                min={1}
                value={maxConcurrent}
                onChange={(e) => setMaxConcurrent(e.target.value)}
              />
            </div>
            <div className="space-y-1">
              <Label>空闲过期秒数 (idle_ttl)</Label>
              <Input
                type="number"
                min={60}
                value={idleTtl}
                onChange={(e) => setIdleTtl(e.target.value)}
              />
            </div>
            <div className="space-y-1">
              <Label>绝对最长寿命秒数 (max_lifetime)</Label>
              <Input
                type="number"
                min={60}
                value={maxLifetime}
                onChange={(e) => setMaxLifetime(e.target.value)}
              />
            </div>
          </div>
        </div>
      ) : (
        <div className="rounded-lg border border-border bg-muted/20 px-3.5 py-2.5 text-xs text-muted-foreground">
          上下文模式由各 LLM 槽位清单声明；当前插件无 server_session 槽位，无需配置服务端会话生命周期限制。
        </div>
      )}

      <div className="space-y-1.5">
        <div className="flex items-center justify-between">
          <Label>插件自定义配置 (plugin_settings JSON)</Label>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            disabled={!jsonCheck.ok}
            onClick={() => {
              if (jsonCheck.ok) {
                setSettingsText(stringifyJsonPretty(jsonCheck.value));
              }
            }}
          >
            <Code2 className="h-3.5 w-3.5" />
            格式化
          </Button>
        </div>
        <Textarea
          rows={6}
          value={settingsText}
          onChange={(e) => setSettingsText(e.target.value)}
          placeholder='留空或输入 JSON 对象，例如 {"persona": "blacksmith"}'
          className="font-mono-num text-xs"
        />
        {!jsonCheck.ok ? (
          <p className="flex items-center gap-1 text-xs text-destructive">
            <AlertCircle className="h-3.5 w-3.5" />
            {jsonCheck.error}
          </p>
        ) : null}
      </div>

      <div className="flex justify-end">
        <Button type="submit" disabled={saveMutation.isPending || !jsonCheck.ok}>
          {saveMutation.isPending ? (
            <Loader2 className="h-4 w-4 animate-spin" />
          ) : (
            <Save className="h-4 w-4" />
          )}
          保存基础与会话策略
        </Button>
      </div>
    </form>
  );
}

function SlotBindingEditorCard({
  pluginConfigId,
  pluginSettings,
  binding,
  availableAliases,
  onSaved,
}: {
  pluginConfigId: number;
  pluginSettings: Record<string, unknown> | null;
  binding: PluginBindingItem;
  availableAliases: string[];
  onSaved: () => void;
}) {
  const [modelAlias, setModelAlias] = useState(binding.model_alias);
  const [temperature, setTemperature] = useState(String(binding.temperature));
  const [maxTokens, setMaxTokens] = useState(String(binding.max_tokens));
  const [rpmLimit, setRpmLimit] = useState(binding.rpm_limit !== null ? String(binding.rpm_limit) : '');
  const [tpmLimit, setTpmLimit] = useState(binding.tpm_limit !== null ? String(binding.tpm_limit) : '');
  const [maxInputChars, setMaxInputChars] = useState(
    binding.max_input_chars !== null ? String(binding.max_input_chars) : '',
  );
  const [isActive, setIsActive] = useState(binding.is_active);
  const [riskText, setRiskText] = useState(() => stringifyJsonPretty(binding.risk_config));
  const [schemaText, setSchemaText] = useState(() => stringifyJsonPretty(binding.response_schema));
  const [showSchema, setShowSchema] = useState(() => Boolean(binding.response_schema));

  useEffect(() => {
    setModelAlias(binding.model_alias);
    setTemperature(String(binding.temperature));
    setMaxTokens(String(binding.max_tokens));
    setRpmLimit(binding.rpm_limit !== null ? String(binding.rpm_limit) : '');
    setTpmLimit(binding.tpm_limit !== null ? String(binding.tpm_limit) : '');
    setMaxInputChars(binding.max_input_chars !== null ? String(binding.max_input_chars) : '');
    setIsActive(binding.is_active);
    setRiskText(stringifyJsonPretty(binding.risk_config));
    setSchemaText(stringifyJsonPretty(binding.response_schema));
  }, [binding]);

  const riskCheck = useMemo(() => parseJsonObjectField(riskText), [riskText]);
  const schemaCheck = useMemo(() => parseJsonObjectField(schemaText), [schemaText]);

  const riskObj = riskCheck.ok ? (riskCheck.value ?? {}) : {};

  const updateRiskQuickNumber = (key: string, raw: string) => {
    const base = riskCheck.ok && riskCheck.value ? { ...riskCheck.value } : {};
    const trimmed = raw.trim();
    if (!trimmed) {
      delete base[key];
    } else {
      const n = Number(trimmed);
      if (!Number.isNaN(n)) {
        base[key] = n;
      }
    }
    setRiskText(Object.keys(base).length > 0 ? JSON.stringify(base, null, 2) : '');
  };

  const saveMutation = useMutation({
    mutationFn: () => {
      if (!riskCheck.ok) throw new Error(`risk_config: ${riskCheck.error}`);
      if (!schemaCheck.ok) throw new Error(`response_schema: ${schemaCheck.error}`);
      const payload: PluginBindingUpdatePayload = {
        model_alias: modelAlias.trim(),
        temperature: Number(temperature),
        max_tokens: Number(maxTokens),
        rpm_limit: rpmLimit.trim() ? Number(rpmLimit.trim()) : null,
        tpm_limit: tpmLimit.trim() ? Number(tpmLimit.trim()) : null,
        max_input_chars: maxInputChars.trim() ? Number(maxInputChars.trim()) : null,
        risk_config: riskCheck.value,
        response_schema: schemaCheck.value,
        is_active: isActive,
      };
      return apiRequest<PluginBindingItem>(
        `/api/admin/plugins/${pluginConfigId}/bindings/${binding.id}`,
        { method: 'PATCH', body: payload },
      );
    },
    onSuccess: () => {
      toast.success(`槽位「${binding.slot_name}」绑定配置已保存`);
      onSaved();
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : '保存槽位失败');
    },
  });

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    saveMutation.mutate();
  };

  const datalistId = `alias-options-${binding.id}`;
  const contextBadge = resolveSlotContextBadge(binding);
  const thinkingBadge = resolveSlotThinkingBadge(binding, pluginSettings);

  return (
    <Card>
      <CardContent className="p-4">
        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="flex flex-wrap items-start justify-between gap-2 border-b border-border pb-3">
            <div className="space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-mono-num text-sm font-semibold">{binding.slot_name}</span>
                <ModalityBadges
                  supportsStream={binding.supports_stream}
                  supportsImage={binding.supports_image}
                  supportsAudio={binding.supports_audio}
                />
                <Badge variant={contextBadge.variant} title={contextBadge.title}>
                  {contextBadge.label}
                </Badge>
                <Badge variant={thinkingBadge.variant}>{thinkingBadge.label}</Badge>
                {!binding.declared_in_manifest ? (
                  <Badge variant="warning">旧清单遗留槽位</Badge>
                ) : null}
              </div>
              {binding.slot_description ? (
                <p className="text-xs text-muted-foreground">{binding.slot_description}</p>
              ) : null}
            </div>
            <div className="flex items-center gap-2">
              <Label className="text-xs">启用槽位</Label>
              <Switch checked={isActive} onCheckedChange={setIsActive} />
            </div>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div className="space-y-1">
              <Label>绑定模型别名 (model_alias)</Label>
              <Input
                list={datalistId}
                value={modelAlias}
                onChange={(e) => setModelAlias(e.target.value)}
                placeholder="选择或输入 model_alias"
                className="font-mono-num text-xs"
              />
              <datalist id={datalistId}>
                {availableAliases.map((alias) => (
                  <option key={alias} value={alias} />
                ))}
              </datalist>
            </div>
            <div className="space-y-1">
              <Label>温度 (temperature)</Label>
              <Input
                type="number"
                step="0.05"
                min={0}
                value={temperature}
                onChange={(e) => setTemperature(e.target.value)}
                className="font-mono-num text-xs"
              />
            </div>
            <div className="space-y-1">
              <Label>单次最大输出 (max_tokens)</Label>
              <Input
                type="number"
                min={1}
                value={maxTokens}
                onChange={(e) => setMaxTokens(e.target.value)}
                className="font-mono-num text-xs"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div className="space-y-1">
              <Label>槽位 RPM 上限（留空继承全局）</Label>
              <Input
                type="number"
                min={1}
                value={rpmLimit}
                onChange={(e) => setRpmLimit(e.target.value)}
                placeholder="继承全局"
                className="font-mono-num text-xs"
              />
            </div>
            <div className="space-y-1">
              <Label>槽位 TPM 上限（留空继承全局）</Label>
              <Input
                type="number"
                min={1}
                value={tpmLimit}
                onChange={(e) => setTpmLimit(e.target.value)}
                placeholder="继承全局"
                className="font-mono-num text-xs"
              />
            </div>
            <div className="space-y-1">
              <Label>槽位最大输入字符（留空继承插件）</Label>
              <Input
                type="number"
                min={1}
                value={maxInputChars}
                onChange={(e) => setMaxInputChars(e.target.value)}
                placeholder="继承插件默认值"
                className="font-mono-num text-xs"
              />
            </div>
          </div>

          {/* Quick Multimodal Tightening Shortcuts synced into risk_config */}
          {binding.supports_image || binding.supports_audio ? (
            <div className="rounded-lg border border-border bg-muted/30 p-3 space-y-2">
              <div className="text-[11px] font-medium text-muted-foreground">
                多模态收紧快捷项（同步写入下方 risk_config）
              </div>
              <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
                {binding.supports_image ? (
                  <>
                    <div className="space-y-1">
                      <Label className="text-[11px]">max_images</Label>
                      <Input
                        type="number"
                        min={1}
                        value={riskObj.max_images !== undefined ? String(riskObj.max_images) : ''}
                        onChange={(e) => updateRiskQuickNumber('max_images', e.target.value)}
                        placeholder="全局默认"
                        className="h-8 text-xs font-mono-num"
                      />
                    </div>
                    <div className="space-y-1">
                      <Label className="text-[11px]">max_image_bytes</Label>
                      <Input
                        type="number"
                        min={1024}
                        value={
                          riskObj.max_image_bytes !== undefined
                            ? String(riskObj.max_image_bytes)
                            : ''
                        }
                        onChange={(e) => updateRiskQuickNumber('max_image_bytes', e.target.value)}
                        placeholder="全局默认"
                        className="h-8 text-xs font-mono-num"
                      />
                    </div>
                  </>
                ) : null}
                {binding.supports_audio ? (
                  <>
                    <div className="space-y-1">
                      <Label className="text-[11px]">max_audios</Label>
                      <Input
                        type="number"
                        min={1}
                        value={riskObj.max_audios !== undefined ? String(riskObj.max_audios) : ''}
                        onChange={(e) => updateRiskQuickNumber('max_audios', e.target.value)}
                        placeholder="全局默认"
                        className="h-8 text-xs font-mono-num"
                      />
                    </div>
                    <div className="space-y-1">
                      <Label className="text-[11px]">max_audio_bytes</Label>
                      <Input
                        type="number"
                        min={1024}
                        value={
                          riskObj.max_audio_bytes !== undefined
                            ? String(riskObj.max_audio_bytes)
                            : ''
                        }
                        onChange={(e) => updateRiskQuickNumber('max_audio_bytes', e.target.value)}
                        placeholder="全局默认"
                        className="h-8 text-xs font-mono-num"
                      />
                    </div>
                  </>
                ) : null}
              </div>
            </div>
          ) : null}

          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <Label>槽位风控与透传配置 (risk_config JSON)</Label>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                disabled={!riskCheck.ok}
                onClick={() => riskCheck.ok && setRiskText(stringifyJsonPretty(riskCheck.value))}
              >
                <Code2 className="h-3.5 w-3.5" />
                格式化
              </Button>
            </div>
            <Textarea
              rows={4}
              value={riskText}
              onChange={(e) => setRiskText(e.target.value)}
              placeholder='透传给插件 ctx.slot_configs[slot].risk_config，例如 {"block_words": []}'
              className="font-mono-num text-xs"
            />
            {!riskCheck.ok ? (
              <p className="text-xs text-destructive">{riskCheck.error}</p>
            ) : null}
          </div>

          <div className="space-y-1.5">
            <button
              type="button"
              onClick={() => setShowSchema((v) => !v)}
              className={cn(
                'text-xs font-medium text-primary hover:underline cursor-pointer',
              )}
            >
              {showSchema ? '收起 response_schema (JSON Schema)' : '展开可选 response_schema 配置'}
            </button>
            {showSchema ? (
              <>
                <Textarea
                  rows={4}
                  value={schemaText}
                  onChange={(e) => setSchemaText(e.target.value)}
                  placeholder="留空不强制结构化输出，或输入 JSON Schema 对象"
                  className="font-mono-num text-xs"
                />
                {!schemaCheck.ok ? (
                  <p className="text-xs text-destructive">{schemaCheck.error}</p>
                ) : null}
              </>
            ) : null}
          </div>

          <div className="flex justify-end">
            <Button
              type="submit"
              size="sm"
              disabled={saveMutation.isPending || !riskCheck.ok || !schemaCheck.ok}
            >
              {saveMutation.isPending ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Save className="h-3.5 w-3.5" />
              )}
              保存槽位配置
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}
