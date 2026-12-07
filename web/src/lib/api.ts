import type { ApiErrorEnvelope } from '@/types/api';

const TOKEN_STORAGE_KEY = 'steam-ai-gateway:admin_token';

type UnauthorizedListener = () => void;
const unauthorizedListeners = new Set<UnauthorizedListener>();

export function getAdminToken(): string | null {
  try {
    return sessionStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setAdminToken(token: string | null): void {
  try {
    if (token) {
      sessionStorage.setItem(TOKEN_STORAGE_KEY, token);
    } else {
      sessionStorage.removeItem(TOKEN_STORAGE_KEY);
    }
  } catch {
    // ignore storage errors
  }
}

export function onUnauthorized(listener: UnauthorizedListener): () => void {
  unauthorizedListeners.add(listener);
  return () => {
    unauthorizedListeners.delete(listener);
  };
}

function notifyUnauthorized(): void {
  setAdminToken(null);
  for (const listener of unauthorizedListeners) {
    listener();
  }
}

export class ApiError extends Error {
  status: number;
  code: string;
  requestId?: string;

  constructor(status: number, code: string, message: string, requestId?: string) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.requestId = requestId;
  }
}

export function buildQueryString(params: Record<string, unknown>): string {
  const sp = new URLSearchParams();
  for (const [key, val] of Object.entries(params)) {
    if (val === undefined || val === null || val === '') continue;
    sp.set(key, String(val));
  }
  const str = sp.toString();
  return str ? `?${str}` : '';
}

interface RequestOptions {
  method?: 'GET' | 'POST' | 'PATCH' | 'PUT' | 'DELETE';
  body?: unknown;
  auth?: boolean;
  signal?: AbortSignal;
}

function buildAuthHeaders(
  includeAuth: boolean,
  extra: Record<string, string> = {},
): Record<string, string> {
  const headers: Record<string, string> = { ...extra };
  if (includeAuth) {
    const token = getAdminToken();
    if (token) {
      headers['Authorization'] = `Bearer ${token}`;
    }
  }
  return headers;
}

async function parseResponseError(resp: Response, fallbackPrefix: string): Promise<ApiError> {
  let code = `HTTP_${resp.status}`;
  let message = `${fallbackPrefix} (${resp.status})`;
  let requestId: string | undefined;
  try {
    const data = (await resp.json()) as ApiErrorEnvelope;
    if (data.error) {
      code = data.error.code ?? code;
      message = data.error.message ?? message;
      requestId = data.error.request_id;
    }
  } catch {
    // ignore non-json error body
  }
  return new ApiError(resp.status, code, message, requestId);
}

export async function apiRequest<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = 'GET', body, auth = true, signal } = options;
  const isFormData = typeof FormData !== 'undefined' && body instanceof FormData;
  const baseHeaders: Record<string, string> = { Accept: 'application/json' };
  if (body !== undefined && !isFormData) {
    baseHeaders['Content-Type'] = 'application/json';
  }
  const headers = buildAuthHeaders(auth, baseHeaders);

  const resp = await fetch(path, {
    method,
    headers,
    body: body !== undefined ? (isFormData ? body : JSON.stringify(body)) : undefined,
    signal,
  });

  if (resp.status === 401 && auth) {
    notifyUnauthorized();
  }

  if (!resp.ok) {
    throw await parseResponseError(resp, '请求失败');
  }

  if (resp.status === 204) {
    return undefined as T;
  }

  return (await resp.json()) as T;
}

function parseContentDispositionFilename(headerValue: string | null): string | null {
  if (!headerValue) return null;
  const utf8Match = /filename\*\s*=\s*UTF-8''([^;]+)/i.exec(headerValue);
  if (utf8Match?.[1]) {
    try {
      return decodeURIComponent(utf8Match[1].trim());
    } catch {
      // fallback to basic filename attribute
    }
  }
  const basicMatch = /filename\s*=\s*"([^"]+)"/i.exec(headerValue);
  if (basicMatch?.[1]) {
    return basicMatch[1].trim();
  }
  return null;
}

export async function apiDownloadFile(path: string, fallbackFilename: string): Promise<string> {
  const resp = await fetch(path, { headers: buildAuthHeaders(true) });
  if (resp.status === 401) {
    notifyUnauthorized();
  }
  if (!resp.ok) {
    throw await parseResponseError(resp, '下载失败');
  }

  const blob = await resp.blob();
  const filename =
    parseContentDispositionFilename(resp.headers.get('Content-Disposition')) || fallbackFilename;
  const objectUrl = URL.createObjectURL(blob);
  try {
    const anchor = document.createElement('a');
    anchor.href = objectUrl;
    anchor.download = filename;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
  } finally {
    window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
  }
  return filename;
}

export async function apiFetchBlob(path: string, signal?: AbortSignal): Promise<Blob | null> {
  const resp = await fetch(path, { headers: buildAuthHeaders(true), signal });
  if (resp.status === 401) {
    notifyUnauthorized();
    return null;
  }
  if (!resp.ok) {
    return null;
  }
  return await resp.blob();
}
