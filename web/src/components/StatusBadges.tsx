import { AudioLines, Image as ImageIcon, Radio } from 'lucide-react';

import { Badge } from '@/components/ui/badge';

export function StatusBadge({ status }: { status: string }) {
  if (status === 'success') {
    return <Badge variant="success">success</Badge>;
  }
  if (status === 'client_cancelled') {
    return <Badge variant="warning">client_cancelled</Badge>;
  }
  if (status === 'upstream_error' || status === 'error') {
    return <Badge variant="destructive">{status}</Badge>;
  }
  return <Badge variant="secondary">{status}</Badge>;
}

export function ProtocolBadge({ protocol }: { protocol: string }) {
  const normalized = protocol.toLowerCase();
  if (normalized === 'openai') {
    return <Badge variant="success">openai</Badge>;
  }
  if (normalized === 'anthropic') {
    return <Badge variant="warning">anthropic</Badge>;
  }
  if (normalized === 'gemini') {
    return <Badge variant="info">gemini</Badge>;
  }
  return <Badge variant="secondary">{protocol}</Badge>;
}

export function ActiveBadge({ active, activeLabel = '已启用', inactiveLabel = '已停用' }: {
  active: boolean;
  activeLabel?: string;
  inactiveLabel?: string;
}) {
  return (
    <Badge variant={active ? 'success' : 'secondary'}>
      {active ? activeLabel : inactiveLabel}
    </Badge>
  );
}

export function ModalityBadges({
  supportsStream,
  supportsImage,
  supportsAudio,
}: {
  supportsStream: boolean;
  supportsImage: boolean;
  supportsAudio: boolean;
}) {
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {supportsStream ? (
        <Badge variant="info">
          <Radio className="h-3 w-3" />
          Stream
        </Badge>
      ) : null}
      {supportsImage ? (
        <Badge variant="purple">
          <ImageIcon className="h-3 w-3" />
          Image
        </Badge>
      ) : null}
      {supportsAudio ? (
        <Badge variant="warning">
          <AudioLines className="h-3 w-3" />
          Audio
        </Badge>
      ) : null}
      {!supportsStream && !supportsImage && !supportsAudio ? (
        <Badge variant="secondary">Text</Badge>
      ) : null}
    </div>
  );
}
