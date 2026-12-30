export interface AdminUser {
  id: string;
  username: string;
}

export interface AdminLoginResponse {
  message: string;
  admin: AdminUser;
}

export interface AdminMeResponse {
  admin: AdminUser;
}

export interface AdminApiErrorOptions {
  retryAfterSeconds?: number | null;
  isNetworkError?: boolean;
}

export class AdminApiError extends Error {
  readonly status: number;
  readonly detail: string;
  readonly retryAfterSeconds: number | null;
  readonly isNetworkError: boolean;

  constructor(
    status: number,
    detail: string,
    options: AdminApiErrorOptions = {}
  ) {
    super(detail);
    this.name = 'AdminApiError';
    this.status = status;
    this.detail = detail;
    this.retryAfterSeconds = options.retryAfterSeconds ?? null;
    this.isNetworkError = options.isNetworkError ?? false;
  }

  get isServiceUnavailable(): boolean {
    return this.isNetworkError || this.status === 503;
  }
}

export const CSRF_HEADER_NAME = 'X-CSRF-Protection';
export const CSRF_HEADER_VALUE = '1';

const WRITE_HTTP_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

type UnauthorizedHandler = () => void;

let unauthorizedHandler: UnauthorizedHandler | null = null;

/**
 * Register a callback invoked whenever a protected admin API call receives HTTP 401.
 * Used by AdminAuthContext so expired or revoked sessions immediately invalidate UI state.
 */
export function registerUnauthorizedHandler(
  handler: UnauthorizedHandler | null
): void {
  unauthorizedHandler = handler;
}

export function getApiBaseUrl(): string {
  const configured = import.meta.env?.VITE_API_BASE_URL?.trim();
  if (configured) {
    return configured.replace(/\/+$/, '');
  }
  if (import.meta.env?.DEV ?? true) {
    return 'http://localhost:8000';
  }
  throw new Error(
    'VITE_API_BASE_URL is not configured. Set it in the frontend environment.'
  );
}

export interface AdminRequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
  body?: unknown;
  headers?: Record<string, string>;
  signal?: AbortSignal;
  /**
   * Whether to include `X-CSRF-Protection: 1`.
   * Defaults to true for state-changing methods (POST, PUT, PATCH, DELETE).
   */
  includeCsrfHeader?: boolean;
  /**
   * Whether a 401 response should trigger the registered unauthorized handler.
   * Defaults to true for protected administrative API calls.
   */
  notifyUnauthorized?: boolean;
}

async function parseErrorDetail(response: Response): Promise<string> {
  try {
    const contentType = response.headers.get('content-type') || '';
    if (contentType.includes('application/json')) {
      const data: unknown = await response.json();
      if (
        typeof data === 'object' &&
        data !== null &&
        'detail' in data &&
        typeof (data as { detail: unknown }).detail === 'string'
      ) {
        return (data as { detail: string }).detail;
      }
    }
  } catch {
    // Ignore JSON parsing failures and fall back to status-based messages.
  }

  return response.statusText || 'Request failed';
}

function parseRetryAfter(response: Response): number | null {
  const header = response.headers.get('retry-after');
  if (!header) return null;
  const parsed = Number.parseInt(header, 10);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : null;
}

/**
 * Centralized fetch wrapper for all administrator API requests.
 *
 * - Always sends HttpOnly session cookies via `credentials: 'include'`.
 * - Automatically attaches `X-CSRF-Protection: 1` on write requests.
 * - Invalidates frontend admin auth state automatically on protected HTTP 401 responses.
 */
export async function adminRequest<T>(
  path: string,
  options: AdminRequestOptions = {}
): Promise<T> {
  const method = options.method ?? 'GET';
  const normalizedPath = path.startsWith('/') ? path : `/${path}`;
  const url = `${getApiBaseUrl()}${normalizedPath}`;

  const shouldIncludeCsrf =
    options.includeCsrfHeader ?? WRITE_HTTP_METHODS.has(method);
  const shouldNotifyUnauthorized = options.notifyUnauthorized ?? true;

  const headers: Record<string, string> = {
    Accept: 'application/json',
    ...options.headers,
  };

  if (shouldIncludeCsrf) {
    headers[CSRF_HEADER_NAME] = CSRF_HEADER_VALUE;
  }

  let body: string | undefined;
  if (options.body !== undefined) {
    headers['Content-Type'] = 'application/json';
    body = JSON.stringify(options.body);
  }

  let response: Response;
  try {
    response = await fetch(url, {
      method,
      headers,
      body,
      credentials: 'include',
      signal: options.signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      throw err;
    }
    throw new AdminApiError(
      0,
      'Unable to reach the server. Please check your connection and try again.',
      { isNetworkError: true }
    );
  }

  if (!response.ok) {
    const detail = await parseErrorDetail(response);
    const retryAfterSeconds = parseRetryAfter(response);

    if (response.status === 401 && shouldNotifyUnauthorized) {
      unauthorizedHandler?.();
    }

    throw new AdminApiError(response.status, detail, {
      retryAfterSeconds,
      isNetworkError: false,
    });
  }

  if (response.status === 204) {
    return undefined as T;
  }

  const contentType = response.headers.get('content-type') || '';
  if (!contentType.includes('application/json')) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

export function loginAdmin(
  username: string,
  password: string
): Promise<AdminLoginResponse> {
  return adminRequest<AdminLoginResponse>('/api/v1/admin/auth/login', {
    method: 'POST',
    body: { username, password },
    includeCsrfHeader: false,
    notifyUnauthorized: false,
  });
}

export function verifyAdminSession(
  signal?: AbortSignal
): Promise<AdminMeResponse> {
  return adminRequest<AdminMeResponse>('/api/v1/admin/auth/me', {
    method: 'GET',
    signal,
    notifyUnauthorized: false,
  });
}

export interface AdminCategory {
  id: string;
  name: string;
  display_order: number;
  food_count: number;
  created_at: string;
  updated_at: string;
}

export interface AdminCategoryListResponse {
  categories: AdminCategory[];
  total: number;
}

export function logoutAdmin(): Promise<void> {
  return adminRequest<void>('/api/v1/admin/auth/logout', {
    method: 'POST',
    includeCsrfHeader: true,
    notifyUnauthorized: false,
  });
}

export function getAdminCategories(
  signal?: AbortSignal
): Promise<AdminCategoryListResponse> {
  return adminRequest<AdminCategoryListResponse>('/api/v1/admin/categories', {
    method: 'GET',
    signal,
  });
}

export function createAdminCategory(name: string): Promise<AdminCategory> {
  return adminRequest<AdminCategory>('/api/v1/admin/categories', {
    method: 'POST',
    body: { name },
  });
}

export function updateAdminCategory(
  categoryId: string,
  name: string
): Promise<AdminCategory> {
  return adminRequest<AdminCategory>(
    `/api/v1/admin/categories/${encodeURIComponent(categoryId)}`,
    {
      method: 'PATCH',
      body: { name },
    }
  );
}

export function deleteAdminCategory(categoryId: string): Promise<void> {
  return adminRequest<void>(
    `/api/v1/admin/categories/${encodeURIComponent(categoryId)}`,
    {
      method: 'DELETE',
    }
  );
}

export function reorderAdminCategories(
  categoryIds: string[]
): Promise<AdminCategoryListResponse> {
  return adminRequest<AdminCategoryListResponse>(
    '/api/v1/admin/categories/reorder',
    {
      method: 'PATCH',
      body: { category_ids: categoryIds },
    }
  );
}

export type FoodTypeApi = 'veg' | 'non_veg' | 'egg';

export interface AdminFoodItem {
  id: string;
  name: string;
  category_id: string | null;
  category_name: string;
  food_type: FoodTypeApi;
  price: string;
  description: string | null;
  image_url: string | null;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface AdminFoodItemListResponse {
  items: AdminFoodItem[];
  total: number;
}

export interface CreateFoodItemPayload {
  name: string;
  category_id: string;
  food_type: FoodTypeApi;
  price: string;
  description: string | null;
  image_url: string | null;
  is_active?: boolean;
}

export interface UpdateFoodItemPayload {
  name?: string;
  category_id?: string;
  food_type?: FoodTypeApi;
  price?: string;
  description?: string | null;
  image_url?: string | null;
  is_active?: boolean;
}

export function getAdminFoodItems(
  signal?: AbortSignal
): Promise<AdminFoodItemListResponse> {
  return adminRequest<AdminFoodItemListResponse>('/api/v1/admin/food-items', {
    method: 'GET',
    signal,
  });
}

export function getAdminFoodItem(
  foodItemId: string,
  signal?: AbortSignal
): Promise<AdminFoodItem> {
  return adminRequest<AdminFoodItem>(
    `/api/v1/admin/food-items/${encodeURIComponent(foodItemId)}`,
    {
      method: 'GET',
      signal,
    }
  );
}

export function createAdminFoodItem(
  payload: CreateFoodItemPayload
): Promise<AdminFoodItem> {
  return adminRequest<AdminFoodItem>('/api/v1/admin/food-items', {
    method: 'POST',
    body: payload,
  });
}

export function updateAdminFoodItem(
  foodItemId: string,
  payload: UpdateFoodItemPayload
): Promise<AdminFoodItem> {
  return adminRequest<AdminFoodItem>(
    `/api/v1/admin/food-items/${encodeURIComponent(foodItemId)}`,
    {
      method: 'PATCH',
      body: payload,
    }
  );
}

export function updateAdminFoodItemAvailability(
  foodItemId: string,
  isActive: boolean
): Promise<AdminFoodItem> {
  return adminRequest<AdminFoodItem>(
    `/api/v1/admin/food-items/${encodeURIComponent(foodItemId)}/availability`,
    {
      method: 'PATCH',
      body: { is_active: isActive },
    }
  );
}

export function deleteAdminFoodItem(foodItemId: string): Promise<void> {
  return adminRequest<void>(
    `/api/v1/admin/food-items/${encodeURIComponent(foodItemId)}`,
    {
      method: 'DELETE',
    }
  );
}
