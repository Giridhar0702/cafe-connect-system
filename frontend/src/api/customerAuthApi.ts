/**
 * Customer Authentication API seam.
 *
 * All UI pages and `CustomerAuthContext` interact exclusively with `customerAuthApi`
 * (conforming to `CustomerAuthService`).
 *
 * Environment routing:
 * - Development / automated tests: routes to `mockCustomerAuthService` (in-memory only).
 * - Production builds (`import.meta.env.PROD`): routes strictly to
 *   `unavailableCustomerAuthService` (no mock fallback, demo OTP cannot authenticate).
 *
 * Future FastAPI integration:
 * Replace `unavailableCustomerAuthService` with an HTTP implementation calling the
 * FastAPI customer auth endpoints (e.g., `/api/v1/customer/auth/otp/request`,
 * `/api/v1/customer/auth/otp/verify`, `/api/v1/customer/auth/complete-profile`,
 * `/api/v1/customer/profile`, `/api/v1/customer/auth/logout`) without changing
 * any page components or `CustomerAuthContext`.
 */

import {
  CustomerAuthError,
  SERVICE_UNAVAILABLE_MESSAGE,
  isMockCustomerAuthAllowed,
  unavailableCustomerAuthService,
  type CustomerAuthErrorCode,
  type CustomerAuthService,
  type CustomerProfile,
  type RequestOtpResult,
  type VerifyOtpResult,
} from './customerAuthTypes.ts';
import { mockCustomerAuthService } from '../mocks/customerAuthMock.ts';

export {
  CustomerAuthError,
  SERVICE_UNAVAILABLE_MESSAGE,
  isMockCustomerAuthAllowed,
  unavailableCustomerAuthService,
};

export type {
  CustomerAuthErrorCode,
  CustomerAuthService,
  CustomerProfile,
  RequestOtpResult,
  VerifyOtpResult,
};

const IS_PROD_BUILD =
  (import.meta as ImportMeta & { env?: { PROD?: boolean } }).env?.PROD === true;

export function resolveCustomerAuthService(
  allowMock: boolean = !IS_PROD_BUILD && isMockCustomerAuthAllowed()
): CustomerAuthService {
  if (!IS_PROD_BUILD && allowMock) {
    return mockCustomerAuthService;
  }
  return unavailableCustomerAuthService;
}

export const customerAuthApi: CustomerAuthService = resolveCustomerAuthService();
