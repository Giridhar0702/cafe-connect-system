/**
 * Development and automated-test ONLY mock customer authentication service.
 *
 * - Uses documented demonstration OTP `123456` exclusively in non-production environments.
 * - Stores demonstration customer profiles strictly in memory (never in localStorage,
 *   sessionStorage, cookies, or IndexedDB).
 * - Hard-guarded so production builds (`import.meta.env.PROD === true`) can never
 *   authenticate using the demonstration OTP.
 */

import {
  CustomerAuthError,
  SERVICE_UNAVAILABLE_MESSAGE,
  isMockCustomerAuthAllowed,
  type CustomerAuthService,
  type CustomerProfile,
  type RequestOtpResult,
  type VerifyOtpResult,
} from '../api/customerAuthTypes.ts';
import {
  extractValidIndianMobileDigits,
  getCustomerNameValidationError,
  getMobileValidationError,
  isValidOtpCode,
  normalizeCustomerName,
} from '../utils/customerAuthValidation.ts';

const IS_PROD_BUILD =
  (import.meta as ImportMeta & { env?: { PROD?: boolean } }).env?.PROD === true;

/**
 * Documented demonstration OTP for local development and automated tests ONLY.
 * Blanked out at build time in production bundles.
 */
export const DEMO_CUSTOMER_OTP = IS_PROD_BUILD ? '' : '123456';

interface PendingProfileVerification {
  mobileNumber: string;
  normalizedMobile: string;
}

export interface MockCustomerAuthServiceOptions {
  /** Artificial async delay in milliseconds (defaults to 250ms in browser dev, 0ms in Node tests). */
  simulatedDelayMs?: number;
  /** Environment gate override for automated testing of production lockout behavior. */
  isAllowed?: () => boolean;
}

export interface MockCustomerAuthController extends CustomerAuthService {
  /** Clears all in-memory demo profiles and pending OTP states (for automated tests). */
  resetAllMockState: () => void;
}

function getDefaultDelayMs(): number {
  const globalProcess = (
    globalThis as { process?: { env?: Record<string, string | undefined> } }
  ).process;
  if (globalProcess?.env?.NODE_ENV === 'test') {
    return 0;
  }
  return 250;
}

function waitDelay(ms: number): Promise<void> {
  if (ms <= 0) {
    return Promise.resolve();
  }
  return new Promise((resolve) => {
    setTimeout(resolve, ms);
  });
}

let tokenSequence = 0;
function generateInMemoryVerificationToken(): string {
  tokenSequence += 1;
  const randomSuffix = Math.random().toString(36).slice(2, 10);
  return `demo-vtok-${tokenSequence}-${randomSuffix}`;
}

export function createMockCustomerAuthService(
  options: MockCustomerAuthServiceOptions = {}
): MockCustomerAuthController {
  const delayMs = options.simulatedDelayMs ?? getDefaultDelayMs();
  const checkAllowed = options.isAllowed ?? isMockCustomerAuthAllowed;

  // Strictly in-memory stores — zero browser storage persistence.
  const profilesByNormalizedMobile = new Map<string, CustomerProfile>();
  const requestedOtpMobiles = new Set<string>();
  const pendingVerifications = new Map<string, PendingProfileVerification>();

  function assertDevelopmentOrTestOnly(): void {
    if (IS_PROD_BUILD || !checkAllowed()) {
      throw new CustomerAuthError(
        'SERVICE_UNAVAILABLE',
        SERVICE_UNAVAILABLE_MESSAGE,
        503
      );
    }
  }

  return {
    async requestOtp(mobileInput: string): Promise<RequestOtpResult> {
      assertDevelopmentOrTestOnly();
      await waitDelay(delayMs);

      const digits = extractValidIndianMobileDigits(mobileInput);
      if (!digits) {
        const reason =
          getMobileValidationError(mobileInput) ??
          'Please enter a valid 10-digit Indian mobile number.';
        throw new CustomerAuthError('INVALID_MOBILE', reason, 400);
      }

      const normalizedMobile = `+91${digits}`;
      requestedOtpMobiles.add(normalizedMobile);

      return {
        mobileNumber: digits,
        normalizedMobile,
        expiresInSeconds: 300,
      };
    },

    async verifyOtp(
      mobileInput: string,
      otpInput: string
    ): Promise<VerifyOtpResult> {
      assertDevelopmentOrTestOnly();
      await waitDelay(delayMs);

      const digits = extractValidIndianMobileDigits(mobileInput);
      if (!digits) {
        throw new CustomerAuthError(
          'INVALID_MOBILE',
          'Please enter a valid 10-digit Indian mobile number.',
          400
        );
      }

      const normalizedMobile = `+91${digits}`;
      if (!requestedOtpMobiles.has(normalizedMobile)) {
        throw new CustomerAuthError(
          'OTP_NOT_REQUESTED',
          'Please request an OTP first before verifying.',
          400
        );
      }

      const trimmedOtp = otpInput.trim();
      if (!isValidOtpCode(trimmedOtp)) {
        throw new CustomerAuthError(
          'INVALID_OTP',
          'Please enter a valid 6-digit numeric OTP.',
          400
        );
      }

      if (!DEMO_CUSTOMER_OTP || trimmedOtp !== DEMO_CUSTOMER_OTP) {
        throw new CustomerAuthError(
          'INVALID_OTP',
          'Invalid OTP. Please check the 6-digit code and try again.',
          401
        );
      }

      // OTP verified: consume pending OTP request for this mobile number.
      requestedOtpMobiles.delete(normalizedMobile);

      const existingProfile = profilesByNormalizedMobile.get(normalizedMobile);
      if (existingProfile) {
        return {
          status: 'authenticated',
          customer: { ...existingProfile },
        };
      }

      // Invalidate any stale verification tokens for the same number before issuing a fresh one.
      for (const [token, record] of pendingVerifications.entries()) {
        if (record.normalizedMobile === normalizedMobile) {
          pendingVerifications.delete(token);
        }
      }

      const verificationToken = generateInMemoryVerificationToken();
      pendingVerifications.set(verificationToken, {
        mobileNumber: digits,
        normalizedMobile,
      });

      return {
        status: 'profile_completion_required',
        mobileNumber: digits,
        normalizedMobile,
        verificationToken,
      };
    },

    async completeProfile(
      verificationToken: string,
      fullNameInput: string
    ): Promise<CustomerProfile> {
      assertDevelopmentOrTestOnly();
      await waitDelay(delayMs);

      const verifiedRecord = pendingVerifications.get(verificationToken);
      if (!verifiedRecord) {
        throw new CustomerAuthError(
          'VERIFICATION_REQUIRED',
          'Mobile OTP verification is required before completing your profile.',
          403
        );
      }

      const nameError = getCustomerNameValidationError(fullNameInput);
      if (nameError) {
        throw new CustomerAuthError('INVALID_NAME', nameError, 400);
      }

      const profile: CustomerProfile = {
        mobileNumber: verifiedRecord.mobileNumber,
        normalizedMobile: verifiedRecord.normalizedMobile,
        fullName: normalizeCustomerName(fullNameInput),
        createdAt: new Date().toISOString(),
      };

      profilesByNormalizedMobile.set(verifiedRecord.normalizedMobile, profile);
      pendingVerifications.delete(verificationToken);

      return { ...profile };
    },

    async updateProfileName(
      normalizedMobile: string,
      fullNameInput: string
    ): Promise<CustomerProfile> {
      assertDevelopmentOrTestOnly();
      await waitDelay(delayMs);

      const existing = profilesByNormalizedMobile.get(normalizedMobile);
      if (!existing) {
        throw new CustomerAuthError(
          'UNAUTHORIZED',
          'Customer profile not found. Please log in again.',
          401
        );
      }

      const nameError = getCustomerNameValidationError(fullNameInput);
      if (nameError) {
        throw new CustomerAuthError('INVALID_NAME', nameError, 400);
      }

      // Mobile number remains immutable/read-only; only fullName is updated.
      const updated: CustomerProfile = {
        ...existing,
        fullName: normalizeCustomerName(fullNameInput),
      };

      profilesByNormalizedMobile.set(normalizedMobile, updated);
      return { ...updated };
    },

    async logout(): Promise<void> {
      assertDevelopmentOrTestOnly();
      // Keep `profilesByNormalizedMobile` in memory so returning customer flow
      // can be tested after logging out during the same browser session.
    },

    resetAllMockState(): void {
      profilesByNormalizedMobile.clear();
      requestedOtpMobiles.clear();
      pendingVerifications.clear();
    },
  };
}

export const mockCustomerAuthService = createMockCustomerAuthService();
