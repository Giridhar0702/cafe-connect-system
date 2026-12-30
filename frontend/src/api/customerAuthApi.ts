/**
 * Centralized fetch-based API client for customer OTP authentication and profile management.
 *
 * Security & architecture guarantees:
 * - Reuses `VITE_API_BASE_URL` via `getApiBaseUrl()` from `adminApi.ts`.
 * - Sends HttpOnly `customer_session` cookies automatically via `credentials: 'include'`.
 * - Attaches `X-CSRF-Protection: 1` automatically on state-changing requests.
 * - Never reads, stores, or logs raw session tokens, OTP codes, or provider credentials.
 * - Uses a separate unauthorized callback from `adminApi.ts` so customer and admin
 *   authentication remain completely independent.
 */

import {
  CSRF_HEADER_NAME,
  CSRF_HEADER_VALUE,
  getApiBaseUrl,
} from './adminApi.ts';

export type OtpDeliveryChannel = 'sms' | 'whatsapp' | null;
export type OtpDeliveryStatus = 'queued' | 'delivered' | 'failed' | null;

export interface SendCustomerOtpResponse {
  message: string;
  challenge_id: string;
  expires_at: string;
  resend_after_seconds: number;
}

export interface CustomerOtpStatusResponse {
  challenge_id: string;
  delivery_channel: OtpDeliveryChannel;
  delivery_status: OtpDeliveryStatus;
  delivered_at: string | null;
  expires_at: string;
}

export interface CustomerSummary {
  id: string;
  mobile_number: string;
  full_name: string | null;
}

export interface VerifyCustomerOtpResponse {
  message: string;
  profile_completed: boolean;
  customer: CustomerSummary;
}

export interface CustomerProfileDetail {
  id: string;
  mobile_number: string;
  full_name: string | null;
  phone_verified: boolean;
  phone_verified_at: string | null;
  profile_completed: boolean;
}

export interface CustomerMeResponse {
  customer: CustomerProfileDetail;
}

export interface CustomerProfileResponse {
  message: string;
  profile_completed: boolean;
  customer: CustomerSummary;
}

export interface CustomerApiErrorOptions {
  retryAfterSeconds?: number | null;
  isNetworkError?: boolean;
}

export class CustomerApiError extends Error {
  readonly status: number;
  readonly detail: string;
  readonly retryAfterSeconds: number | null;
  readonly isNetworkError: boolean;

  constructor(
    status: number,
    detail: string,
    options: CustomerApiErrorOptions = {}
  ) {
    super(detail);
    this.name = 'CustomerApiError';
    this.status = status;
    this.detail = detail;
    this.retryAfterSeconds = options.retryAfterSeconds ?? null;
    this.isNetworkError = options.isNetworkError ?? false;
  }

  get isServiceUnavailable(): boolean {
    return this.isNetworkError || this.status === 503;
  }
}

const WRITE_HTTP_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

type CustomerUnauthorizedHandler = () => void;

let customerUnauthorizedHandler: CustomerUnauthorizedHandler | null = null;

/**
 * Register a callback invoked when a protected customer API call receives HTTP 401.
 * Completely independent from administrator session handling in `adminApi.ts`.
 */
export function registerCustomerUnauthorizedHandler(
  handler: CustomerUnauthorizedHandler | null
): void {
  customerUnauthorizedHandler = handler;
}

export interface CustomerRequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
  body?: unknown;
  headers?: Record<string, string>;
  signal?: AbortSignal;
  /**
   * Whether to attach `X-CSRF-Protection: 1`.
   * Defaults to true for state-changing HTTP methods.
   */
  includeCsrfHeader?: boolean;
  /**
   * Whether HTTP 401 should trigger the registered customer unauthorized handler.
   * Keep false for login/OTP endpoints where 401 means invalid OTP rather than session expiry.
   */
  notifyUnauthorized?: boolean;
}

async function parseErrorDetail(response: Response): Promise<string> {
  try {
    const contentType = response.headers.get('content-type') || '';
    if (contentType.includes('application/json')) {
      const data: unknown = await response.json();
      if (typeof data === 'object' && data !== null && 'detail' in data) {
        const detail = (data as { detail: unknown }).detail;
        if (typeof detail === 'string' && detail.trim().length > 0) {
          return detail;
        }
        if (Array.isArray(detail) && detail.length > 0) {
          const first = detail[0];
          if (
            typeof first === 'object' &&
            first !== null &&
            'msg' in first &&
            typeof (first as { msg: unknown }).msg === 'string'
          ) {
            return (first as { msg: string }).msg.replace(
              /^Value error,\s*/i,
              ''
            );
          }
        }
      }
    }
  } catch {
    // Fall back to HTTP status text when body is missing or malformed.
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
 * Centralized fetch wrapper for customer authentication and profile API requests.
 */
export async function customerRequest<T>(
  path: string,
  options: CustomerRequestOptions = {}
): Promise<T> {
  const method = options.method ?? 'GET';
  const normalizedPath = path.startsWith('/') ? path : `/${path}`;
  const url = `${getApiBaseUrl()}${normalizedPath}`;

  const shouldIncludeCsrf =
    options.includeCsrfHeader ?? WRITE_HTTP_METHODS.has(method);
  const shouldNotifyUnauthorized = options.notifyUnauthorized ?? false;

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
    throw new CustomerApiError(
      0,
      'Unable to reach the authentication server. Please check your connection and try again.',
      { isNetworkError: true }
    );
  }

  if (!response.ok) {
    const detail = await parseErrorDetail(response);
    const retryAfterSeconds = parseRetryAfter(response);

    if (response.status === 401 && shouldNotifyUnauthorized) {
      customerUnauthorizedHandler?.();
    }

    throw new CustomerApiError(response.status, detail, {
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

/** Request an OTP for a valid 10-digit Indian mobile number. */
export function sendCustomerOtp(
  mobileNumber: string
): Promise<SendCustomerOtpResponse> {
  return customerRequest<SendCustomerOtpResponse>(
    '/api/v1/customer/auth/send-otp',
    {
      method: 'POST',
      body: { mobile_number: mobileNumber },
      includeCsrfHeader: true,
      notifyUnauthorized: false,
    }
  );
}

/** Check optional delivery status for an internal OTP challenge UUID. */
export function getCustomerOtpStatus(
  challengeId: string,
  signal?: AbortSignal
): Promise<CustomerOtpStatusResponse> {
  return customerRequest<CustomerOtpStatusResponse>(
    `/api/v1/customer/auth/otp-status/${encodeURIComponent(challengeId)}`,
    {
      method: 'GET',
      signal,
      notifyUnauthorized: false,
    }
  );
}

/**
 * Verify a 6-digit numeric OTP string against an internal challenge UUID.
 * `notifyUnauthorized` is intentionally false because HTTP 401 here indicates
 * an incorrect/expired OTP code rather than an expired application session.
 */
export function verifyCustomerOtp(
  challengeId: string,
  code: string
): Promise<VerifyCustomerOtpResponse> {
  return customerRequest<VerifyCustomerOtpResponse>(
    '/api/v1/customer/auth/verify-otp',
    {
      method: 'POST',
      body: { challenge_id: challengeId, code },
      includeCsrfHeader: true,
      notifyUnauthorized: false,
    }
  );
}

/** Complete an onboarding customer's profile with their full name only. */
export function completeCustomerProfile(
  fullName: string
): Promise<CustomerProfileResponse> {
  return customerRequest<CustomerProfileResponse>(
    '/api/v1/customer/auth/complete-profile',
    {
      method: 'POST',
      body: { full_name: fullName },
      includeCsrfHeader: true,
      notifyUnauthorized: true,
    }
  );
}

/** Verify the active customer_session cookie and retrieve safe customer details. */
export function getCustomerSession(
  signal?: AbortSignal
): Promise<CustomerMeResponse> {
  return customerRequest<CustomerMeResponse>('/api/v1/customer/auth/me', {
    method: 'GET',
    signal,
    notifyUnauthorized: false,
  });
}

/** Update the authenticated completed customer's full name only. */
export function updateCustomerProfile(
  fullName: string
): Promise<CustomerProfileResponse> {
  return customerRequest<CustomerProfileResponse>('/api/v1/customer/profile', {
    method: 'PATCH',
    body: { full_name: fullName },
    includeCsrfHeader: true,
    notifyUnauthorized: true,
  });
}

/** Revoke the current customer_session cookie in the backend database. */
export function logoutCustomer(): Promise<void> {
  return customerRequest<void>('/api/v1/customer/auth/logout', {
    method: 'POST',
    includeCsrfHeader: true,
    notifyUnauthorized: false,
  });
}
