/**
 * 统一 API 客户端：
 * - 始终 credentials: 'include'（HttpOnly 会话 cookie）；
 * - 写请求自动携带 X-CSRF-Token（内存中的 exchange 结果，或读取 ecom_csrf cookie 兜底）；
 * - 解包 {"ok":true,"data":...} / {"ok":false,"error":...}；
 * - 401 通知上层显示可操作的重新登录提示。
 */

export const CSRF_HEADER = "X-CSRF-Token";
export const CSRF_COOKIE = "ecom_csrf";

export class ApiError extends Error {
  readonly code: string;
  readonly status: number;
  readonly details: unknown;

  constructor(code: string, message: string, status: number, details?: unknown) {
    super(message);
    this.name = "ApiError";
    this.code = code;
    this.status = status;
    this.details = details;
  }
}

let csrfToken: string | null = null;
let unauthorizedListener: (() => void) | null = null;

export function setCsrfToken(token: string | null): void {
  csrfToken = token;
}

function readCookie(name: string): string | null {
  if (typeof document === "undefined") return null;
  const match = document.cookie.match(new RegExp(`(?:^|;\\s*)${name}=([^;]*)`));
  return match ? decodeURIComponent(match[1]) : null;
}

export function getCsrfToken(): string | null {
  return csrfToken ?? readCookie(CSRF_COOKIE);
}

/** 注册 401 回调（AuthProvider 用于切换到「需要授权」状态）。返回取消注册函数。 */
export function onUnauthorized(listener: () => void): () => void {
  unauthorizedListener = listener;
  return () => {
    if (unauthorizedListener === listener) unauthorizedListener = null;
  };
}

interface RequestOptions extends Omit<RequestInit, "body" | "headers"> {
  json?: unknown;
  formData?: FormData;
  headers?: Record<string, string>;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

export async function apiRequest<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { json, formData, headers, ...rest } = options;
  const method = (rest.method ?? (json !== undefined || formData ? "POST" : "GET")).toUpperCase();
  const requestHeaders = new Headers(headers);
  if (json !== undefined) requestHeaders.set("Content-Type", "application/json");
  if (!requestHeaders.has("Accept")) requestHeaders.set("Accept", "application/json");
  const isRead = method === "GET" || method === "HEAD" || method === "OPTIONS";
  if (!isRead) {
    const token = getCsrfToken();
    if (token) requestHeaders.set(CSRF_HEADER, token);
  }
  const body: BodyInit | undefined = json !== undefined ? JSON.stringify(json) : formData ?? undefined;

  let response: Response;
  try {
    response = await fetch(path, {
      ...rest,
      method,
      headers: requestHeaders,
      body,
      credentials: "include",
    });
  } catch (error) {
    throw new ApiError(
      "NETWORK_ERROR",
      `无法连接本地服务，请确认后端已启动（${error instanceof Error ? error.message : String(error)}）`,
      0,
    );
  }

  let payload: unknown = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }

  const envelope = isRecord(payload) ? payload : null;
  const ok = envelope?.ok === true;
  if (!response.ok || !ok) {
    const rawError = envelope && isRecord(envelope.error) ? envelope.error : null;
    const code = typeof rawError?.code === "string" ? rawError.code : `HTTP_${response.status}`;
    const message =
      typeof rawError?.message === "string" ? rawError.message : `请求失败（HTTP ${response.status}）`;
    if (response.status === 401) unauthorizedListener?.();
    throw new ApiError(code, message, response.status, rawError?.details);
  }
  return (envelope as { data: T }).data;
}

/** 把任意异常转成适合展示的中文文案。 */
export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error) return error.message;
  return String(error);
}
