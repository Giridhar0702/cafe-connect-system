/**
 * Customer authentication domain types, error model, and service seam.
 *
 * Architecture note:
 * - In development and automated test environments ONLY, `customerAuthApi`
 *   delegates to the isolated in-memory mock service (`src/mocks/customerAuthMock.ts`).
 * - In production builds (`import.meta.env.PROD === true`), mock authentication
 *   is strictly disabled (never used as a fallback) and `customerAuthApi` returns
 *   a `SERVICE_UNAVAILABLE` error until the real FastAPI customer auth endpoints
 *   are connected here.
 */

export interface CustomerProfile {
  /** Canonical 10-digit Indian mobile number, e.g. "9876543210". */
  mobileNumber: string;
  /** Canonical normalized E.164 identifier, e.g. "+919876543210". */
  normalizedMobile: string;
  /** Customer's full name. */
  fullName: string;
  /** ISO-8601 creation timestamp (used to scope demo session activity). */
  createdAt: string;
}

export type CustomerAuthErrorCode =
  | 'INVALID_MOBILE'
  | 'INVALID_OTP'
  | 'OTP_NOT_REQUESTED'
  | 'VERIFICATION_REQUIRED'
  | 'INVALID_NAME'
  | 'UNAUTHORIZED'
  | 'SERVICE_UNAVAILABLE';

export class CustomerAuthError extends Error {
  readonly code: CustomerAuthErrorCode;
  readonly status: number;

  constructor(code: CustomerAuthErrorCode, message: string, status: number = 400) {
    super(message);
    this.name = 'CustomerAuthError';
    this.code = code;
    this.status = status;
  }
}

export interface RequestOtpResult {
  mobileNumber: string;
  normalizedMobile: string;
  expiresInSeconds: number;
}

export type VerifyOtpResult =
  | {
      status: 'authenticated';
      customer: CustomerProfile;
    }
  | {
      status: 'profile_completion_required';
      mobileNumber: string;
      normalizedMobile: string;
      verificationToken: string;
    };

export interface CustomerAuthService {
  requestOtp(mobileInput: string): Promise<RequestOtpResult>;
  verifyOtp(mobileInput: string, otpInput: string): Promise<VerifyOtpResult>;
  completeProfile(
    verificationToken: string,
    fullNameInput: string
  ): Promise<CustomerProfile>;
  updateProfileName(
    normalizedMobile: string,
    fullNameInput: string
  ): Promise<CustomerProfile>;
  logout(): Promise<void>;
}

export const SERVICE_UNAVAILABLE_MESSAGE =
  'Customer login is temporarily unavailable. Please try again later.';

/**
 * Determines whether the development/test mock authentication service is allowed.
 * Explicitly returns `false` in Vite production builds (`import.meta.env.PROD`).
 */
export function isMockCustomerAuthAllowed(): boolean {
  const metaEnv = (
    import.meta as ImportMeta & {
      env?: { PROD?: boolean; DEV?: boolean; MODE?: string };
    }
  ).env;

  if (metaEnv?.PROD === true) {
    return false;
  }

  if (metaEnv?.DEV === true || metaEnv?.MODE === 'test') {
    return true;
  }

  const globalProcess = (
    globalThis as { process?: { env?: Record<string, string | undefined> } }
  ).process;

  if (globalProcess?.env?.NODE_ENV === 'production') {
    return false;
  }

  return globalProcess?.env?.NODE_ENV === 'test';
}

function createUnavailableError(): CustomerAuthError {
  return new CustomerAuthError(
    'SERVICE_UNAVAILABLE',
    SERVICE_UNAVAILABLE_MESSAGE,
    503
  );
}

/**
 * Production placeholder service used until the real FastAPI customer auth
 * endpoints (e.g. POST /api/v1/customer/auth/otp/request, /verify, /complete-profile)
 * are implemented. Never falls back to mock authentication.
 */
export const unavailableCustomerAuthService: CustomerAuthService = {
  async requestOtp(): Promise<RequestOtpResult> {
    throw createUnavailableError();
  },
  async verifyOtp(): Promise<VerifyOtpResult> {
    throw createUnavailableError();
  },
  async completeProfile(): Promise<CustomerProfile> {
    throw createUnavailableError();
  },
  async updateProfileName(): Promise<CustomerProfile> {
    throw createUnavailableError();
  },
  async logout(): Promise<void> {
    // Clearing local in-memory UI state on logout is always safe.
  },
};
