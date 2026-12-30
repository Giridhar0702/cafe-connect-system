import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { after, before, beforeEach, describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { createServer, type ViteDevServer } from 'vite';

import {
  CustomerApiError,
  completeCustomerProfile,
  getCustomerOtpStatus,
  getCustomerSession,
  logoutCustomer,
  registerCustomerUnauthorizedHandler,
  sendCustomerOtp,
  updateCustomerProfile,
  verifyCustomerOtp,
  type CustomerProfileDetail,
} from '../src/api/customerAuthApi.ts';
import type {
  CustomerAuthContextValue,
  CustomerAuthStatus,
} from '../src/store/customerAuthStore.ts';
import {
  formatIndianMobileWithCode,
  getCustomerNameValidationError,
  getMobileValidationError,
  isValidIndianMobile,
  isValidOtpCode,
  normalizeCustomerName,
  sanitizeMobileInputDigits,
  sanitizeOtpDigits,
} from '../src/utils/customerAuthValidation.ts';

class MemoryWebStorage implements Storage {
  private readonly store = new Map<string, string>();
  readonly writes: Array<{ key: string; value: string }> = [];

  get length(): number {
    return this.store.size;
  }

  clear(): void {
    this.store.clear();
    this.writes.length = 0;
  }

  getItem(key: string): string | null {
    return this.store.get(key) ?? null;
  }

  key(index: number): string | null {
    return Array.from(this.store.keys())[index] ?? null;
  }

  removeItem(key: string): void {
    this.store.delete(key);
  }

  setItem(key: string, value: string): void {
    this.writes.push({ key, value });
    this.store.set(key, String(value));
  }
}

const fakeLocalStorage = new MemoryWebStorage();
const fakeSessionStorage = new MemoryWebStorage();

Object.defineProperty(globalThis, 'localStorage', {
  value: fakeLocalStorage,
  configurable: true,
});
Object.defineProperty(globalThis, 'sessionStorage', {
  value: fakeSessionStorage,
  configurable: true,
});

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const frontendRoot = path.resolve(__dirname, '..');

function buildContextValue(
  overrides: Partial<CustomerAuthContextValue> & {
    status: CustomerAuthStatus;
  }
): CustomerAuthContextValue {
  const noopAsync = async () => {
    throw new Error('Not invoked in static render test');
  };
  const customer = overrides.customer ?? null;

  return {
    status: overrides.status,
    customer,
    serviceError: overrides.serviceError ?? null,
    pendingChallenge: overrides.pendingChallenge ?? null,
    isAuthenticated: overrides.status === 'authenticated' && customer !== null,
    isProfileIncomplete:
      overrides.status === 'profile_incomplete' && customer !== null,
    sendOtp: overrides.sendOtp ?? noopAsync,
    verifyOtp: overrides.verifyOtp ?? noopAsync,
    completeProfile: overrides.completeProfile ?? noopAsync,
    updateProfile: overrides.updateProfile ?? noopAsync,
    refreshSession: overrides.refreshSession ?? (async () => {}),
    verifySession:
      overrides.verifySession ??
      (async () => ({
        status: overrides.status,
        customer,
        error: overrides.serviceError ?? null,
      })),
    logout: overrides.logout ?? (async () => {}),
    clearPendingChallenge: overrides.clearPendingChallenge ?? (() => {}),
    invalidateSession: overrides.invalidateSession ?? (() => {}),
  };
}

interface RecordedCall {
  url: string;
  init: RequestInit;
}

function createFetchMock(
  handler: (url: string, init: RequestInit) => Response | Promise<Response>
): { calls: RecordedCall[]; restore: () => void } {
  const calls: RecordedCall[] = [];
  const originalFetch = globalThis.fetch;

  globalThis.fetch = async (
    input: RequestInfo | URL,
    init?: RequestInit
  ): Promise<Response> => {
    const url =
      typeof input === 'string'
        ? input
        : input instanceof URL
          ? input.toString()
          : input.url;
    const resolvedInit = init ?? {};
    calls.push({ url, init: resolvedInit });
    return handler(url, resolvedInit);
  };

  return {
    calls,
    restore: () => {
      globalThis.fetch = originalFetch;
    },
  };
}

describe('Customer Auth Validation Utilities', () => {
  it('validates 10-digit Indian mobile numbers and OTP digits accurately', () => {
    assert.equal(isValidIndianMobile('9876543210'), true);
    assert.equal(isValidIndianMobile('6384021234'), true);
    assert.equal(isValidIndianMobile('+91 87654 32109'), true);
    assert.equal(isValidIndianMobile('1234567890'), false);
    assert.equal(isValidIndianMobile('5999999999'), false);
    assert.equal(isValidIndianMobile('98765'), false);
    assert.notEqual(getMobileValidationError('1234567890'), null);
    assert.equal(getMobileValidationError('9876543210'), null);

    assert.equal(sanitizeMobileInputDigits('+91 98765 43210'), '9876543210');
    assert.equal(sanitizeOtpDigits('01-23a45678'), '012345');
    assert.equal(isValidOtpCode('012345'), true);
    assert.equal(isValidOtpCode('01234a'), false);
    assert.equal(formatIndianMobileWithCode('9876543210'), '+91 98765 43210');
  });

  it('trims names while preserving valid Unicode and rejects empty, overlong, or control chars', () => {
    assert.equal(normalizeCustomerName('  கார்த்திக் ராஜா  '), 'கார்த்திக் ராஜா');
    assert.equal(getCustomerNameValidationError('  கார்த்திக் ராஜா  '), null);
    assert.equal(getCustomerNameValidationError('José García'), null);
    assert.notEqual(getCustomerNameValidationError(''), null);
    assert.notEqual(getCustomerNameValidationError('   \t\n '), null);
    assert.notEqual(getCustomerNameValidationError('A'.repeat(101)), null);
    assert.notEqual(getCustomerNameValidationError('Bad\x00Name'), null);
  });
});

describe('Customer Auth Real API Client (mocked fetch)', () => {
  beforeEach(() => {
    fakeLocalStorage.clear();
    fakeSessionStorage.clear();
    registerCustomerUnauthorizedHandler(null);
  });

  it('calls all 7 backend endpoints with credentials: include, CSRF header, and exact payloads', async () => {
    const challengeId = '11111111-1111-1111-1111-111111111111';
    const customerId = '22222222-2222-2222-2222-222222222222';
    const mock = createFetchMock((url) => {
      if (url.endsWith('/api/v1/customer/auth/send-otp')) {
        return new Response(
          JSON.stringify({
            message: 'OTP requested successfully',
            challenge_id: challengeId,
            expires_at: '2026-12-30T16:00:00Z',
            resend_after_seconds: 60,
          }),
          { status: 200, headers: { 'content-type': 'application/json' } }
        );
      }
      if (url.endsWith(`/api/v1/customer/auth/otp-status/${challengeId}`)) {
        return new Response(
          JSON.stringify({
            challenge_id: challengeId,
            delivery_channel: 'whatsapp',
            delivery_status: 'delivered',
            delivered_at: '2026-12-30T15:55:04Z',
            expires_at: '2026-12-30T16:00:00Z',
          }),
          { status: 200, headers: { 'content-type': 'application/json' } }
        );
      }
      if (url.endsWith('/api/v1/customer/auth/verify-otp')) {
        return new Response(
          JSON.stringify({
            message: 'Mobile number verified',
            profile_completed: false,
            customer: {
              id: customerId,
              mobile_number: '+919876543210',
              full_name: null,
            },
          }),
          { status: 200, headers: { 'content-type': 'application/json' } }
        );
      }
      if (url.endsWith('/api/v1/customer/auth/complete-profile')) {
        return new Response(
          JSON.stringify({
            message: 'Profile completed successfully',
            profile_completed: true,
            customer: {
              id: customerId,
              mobile_number: '+919876543210',
              full_name: 'Karthik Raja',
            },
          }),
          { status: 200, headers: { 'content-type': 'application/json' } }
        );
      }
      if (url.endsWith('/api/v1/customer/auth/me')) {
        return new Response(
          JSON.stringify({
            customer: {
              id: customerId,
              mobile_number: '+919876543210',
              full_name: 'Karthik Raja',
              phone_verified: true,
              phone_verified_at: '2026-12-30T15:55:10Z',
              profile_completed: true,
            },
          }),
          { status: 200, headers: { 'content-type': 'application/json' } }
        );
      }
      if (url.endsWith('/api/v1/customer/profile')) {
        return new Response(
          JSON.stringify({
            message: 'Profile updated successfully',
            profile_completed: true,
            customer: {
              id: customerId,
              mobile_number: '+919876543210',
              full_name: 'Karthik R',
            },
          }),
          { status: 200, headers: { 'content-type': 'application/json' } }
        );
      }
      if (url.endsWith('/api/v1/customer/auth/logout')) {
        return new Response(null, { status: 204 });
      }
      throw new Error(`Unexpected URL: ${url}`);
    });

    try {
      const sent = await sendCustomerOtp('9876543210');
      assert.equal(sent.challenge_id, challengeId);
      assert.equal(sent.resend_after_seconds, 60);

      const delivery = await getCustomerOtpStatus(challengeId);
      assert.equal(delivery.delivery_channel, 'whatsapp');
      assert.equal(delivery.delivery_status, 'delivered');

      const verified = await verifyCustomerOtp(challengeId, '012345');
      assert.equal(verified.profile_completed, false);
      assert.equal(verified.customer.full_name, null);

      const completed = await completeCustomerProfile('Karthik Raja');
      assert.equal(completed.profile_completed, true);
      assert.equal(completed.customer.full_name, 'Karthik Raja');

      const session = await getCustomerSession();
      assert.equal(session.customer.profile_completed, true);
      assert.equal(session.customer.phone_verified, true);

      const updated = await updateCustomerProfile('Karthik R');
      assert.equal(updated.customer.full_name, 'Karthik R');

      await logoutCustomer();

      assert.equal(mock.calls.length, 7);
      for (const call of mock.calls) {
        assert.equal(call.init.credentials, 'include');
        const headers = call.init.headers as Record<string, string>;
        if (call.init.method === 'POST' || call.init.method === 'PATCH') {
          assert.equal(headers['X-CSRF-Protection'], '1');
        }
      }

      // Leading zero preserved as string in verify-otp body
      const verifyBody = JSON.parse(String(mock.calls[2].init.body));
      assert.deepEqual(verifyBody, {
        challenge_id: challengeId,
        code: '012345',
      });

      // Only full_name sent on complete-profile and PATCH profile
      assert.deepEqual(JSON.parse(String(mock.calls[3].init.body)), {
        full_name: 'Karthik Raja',
      });
      assert.deepEqual(JSON.parse(String(mock.calls[5].init.body)), {
        full_name: 'Karthik R',
      });

      // Zero storage writes
      assert.equal(fakeLocalStorage.writes.length, 0);
      assert.equal(fakeSessionStorage.writes.length, 0);
    } finally {
      mock.restore();
    }
  });

  it('does NOT trigger global unauthorized handler on verify-otp 401, but DOES on protected endpoints', async () => {
    let unauthorizedCalls = 0;
    registerCustomerUnauthorizedHandler(() => {
      unauthorizedCalls += 1;
    });

    const mock = createFetchMock(
      () =>
        new Response(JSON.stringify({ detail: 'Invalid or expired OTP code.' }), {
          status: 401,
          headers: { 'content-type': 'application/json' },
        })
    );

    try {
      await assert.rejects(
        () => verifyCustomerOtp('11111111-1111-1111-1111-111111111111', '000000'),
        (err: unknown) => err instanceof CustomerApiError && err.status === 401
      );
      assert.equal(unauthorizedCalls, 0);

      await assert.rejects(
        () => updateCustomerProfile('Name'),
        (err: unknown) => err instanceof CustomerApiError && err.status === 401
      );
      assert.equal(unauthorizedCalls, 1);

      await assert.rejects(
        () => completeCustomerProfile('Name'),
        (err: unknown) => err instanceof CustomerApiError && err.status === 401
      );
      assert.equal(unauthorizedCalls, 2);
    } finally {
      mock.restore();
    }
  });

  it('parses Retry-After on 429 and maps network errors / 503 cleanly', async () => {
    const mock429 = createFetchMock(
      () =>
        new Response(
          JSON.stringify({ detail: 'Please wait before requesting another OTP.' }),
          {
            status: 429,
            headers: {
              'content-type': 'application/json',
              'retry-after': '42',
            },
          }
        )
    );
    try {
      await assert.rejects(
        () => sendCustomerOtp('9876543210'),
        (err: unknown) =>
          err instanceof CustomerApiError &&
          err.status === 429 &&
          err.retryAfterSeconds === 42
      );
    } finally {
      mock429.restore();
    }

    const mockNetErr = createFetchMock(() => {
      throw new TypeError('Failed to fetch');
    });
    try {
      await assert.rejects(
        () => getCustomerSession(),
        (err: unknown) =>
          err instanceof CustomerApiError &&
          err.isNetworkError === true &&
          err.isServiceUnavailable === true
      );
    } finally {
      mockNetErr.restore();
    }
  });
});

describe('Customer Auth Pages, Route Guards, Mock Removal & Admin Isolation', () => {
  let vite: ViteDevServer;
  let CustomerAuthCtx: React.Context<CustomerAuthContextValue | undefined>;
  let ProfileComp: React.ComponentType;
  let CustomerLoginComp: React.ComponentType;
  let CompleteProfileComp: React.ComponentType;
  let AdminAuthProviderComp: React.ComponentType<{ children: React.ReactNode }>;
  let AdminLoginComp: React.ComponentType;

  before(async () => {
    vite = await createServer({
      root: frontendRoot,
      server: { middlewareMode: true },
      appType: 'custom',
      logLevel: 'silent',
    });

    const custStoreMod = await vite.ssrLoadModule(
      '/src/store/customerAuthStore.ts'
    );
    const profileMod = await vite.ssrLoadModule(
      '/src/pages/Profile/ProfilePage.tsx'
    );
    const loginMod = await vite.ssrLoadModule(
      '/src/pages/Profile/CustomerLoginPage.tsx'
    );
    const completeMod = await vite.ssrLoadModule(
      '/src/pages/Profile/CompleteProfilePage.tsx'
    );
    const adminAuthMod = await vite.ssrLoadModule(
      '/src/store/AdminAuthContext.tsx'
    );
    const adminLoginMod = await vite.ssrLoadModule(
      '/src/pages/Admin/AdminLogin.tsx'
    );

    CustomerAuthCtx = custStoreMod.CustomerAuthContext;
    ProfileComp = profileMod.default;
    CustomerLoginComp = loginMod.default;
    CompleteProfileComp = completeMod.default;
    AdminAuthProviderComp = adminAuthMod.AdminAuthProvider;
    AdminLoginComp = adminLoginMod.default;
  });

  after(async () => {
    await vite?.close();
  });

  function renderCustomerRoutes(
    initialPath: string,
    authValue: CustomerAuthContextValue
  ): string {
    return renderToStaticMarkup(
      React.createElement(
        CustomerAuthCtx.Provider,
        { value: authValue },
        React.createElement(
          MemoryRouter,
          { initialEntries: [initialPath] },
          React.createElement(
            Routes,
            null,
            React.createElement(Route, {
              path: '/profile',
              element: React.createElement(ProfileComp),
            }),
            React.createElement(Route, {
              path: '/profile/login',
              element: React.createElement(CustomerLoginComp),
            }),
            React.createElement(Route, {
              path: '/profile/complete-profile',
              element: React.createElement(CompleteProfileComp),
            })
          )
        )
      )
    );
  }

  it('renders checking, unavailable (with Retry), unauthenticated (Login only), and authenticated states on /profile', () => {
    const checkingHtml = renderCustomerRoutes(
      '/profile',
      buildContextValue({ status: 'checking' })
    );
    assert.match(checkingHtml, /Checking your session/);
    assert.doesNotMatch(checkingHtml, />Login<\/button>/);

    const unavailableHtml = renderCustomerRoutes(
      '/profile',
      buildContextValue({
        status: 'unavailable',
        serviceError: 'Backend unreachable',
      })
    );
    assert.match(unavailableHtml, /Backend unreachable/);
    assert.match(unavailableHtml, /Retry/);
    assert.doesNotMatch(unavailableHtml, /Giridhar/);

    const guestHtml = renderCustomerRoutes(
      '/profile',
      buildContextValue({ status: 'unauthenticated' })
    );
    assert.match(guestHtml, /Login<\/button>/);
    assert.doesNotMatch(guestHtml, /Giridhar/);
    assert.doesNotMatch(guestHtml, /Personal Information/);
    assert.doesNotMatch(guestHtml, /Order History/);

    const customer: CustomerProfileDetail = {
      id: '22222222-2222-2222-2222-222222222222',
      mobile_number: '+919876543210',
      full_name: 'Senthil Nathan',
      phone_verified: true,
      phone_verified_at: '2026-12-30T15:00:00Z',
      profile_completed: true,
    };
    const authHtml = renderCustomerRoutes(
      '/profile',
      buildContextValue({ status: 'authenticated', customer })
    );
    assert.match(authHtml, /Senthil Nathan/);
    assert.match(authHtml, /\+91 98765 43210/);
    assert.match(authHtml, /Verified/);
    assert.match(authHtml, /Edit Profile/);
    assert.match(authHtml, /Logout/);
    assert.doesNotMatch(authHtml, /Giridhar/);
    assert.doesNotMatch(authHtml, /ORD-1025/);
  });

  it('renders /profile/login mobile step and OTP step without any demo OTP label', () => {
    const mobileHtml = renderCustomerRoutes(
      '/profile/login',
      buildContextValue({ status: 'unauthenticated', pendingChallenge: null })
    );
    assert.match(mobileHtml, />Login<\/h1>/);
    assert.match(mobileHtml, /\+91/);
    assert.match(mobileHtml, /Send OTP/);
    assert.doesNotMatch(mobileHtml, /demo OTP/i);

    const otpHtml = renderCustomerRoutes(
      '/profile/login',
      buildContextValue({
        status: 'unauthenticated',
        pendingChallenge: {
          challengeId: '11111111-1111-1111-1111-111111111111',
          mobileNumber: '9876543210',
          expiresAt: '2026-12-30T16:00:00Z',
          resendAfterSeconds: 60,
        },
      })
    );
    assert.match(otpHtml, /\+91 98765 43210/);
    assert.match(otpHtml, />Change<\/button>/);
    assert.match(otpHtml, /OTP digit 1 of 6/);
    assert.match(otpHtml, /Verify OTP/);
    assert.match(otpHtml, /Resend OTP/);
    assert.doesNotMatch(otpHtml, /demo OTP/i);
    assert.doesNotMatch(otpHtml, /123456/);
  });

  it('guards /profile/complete-profile and restores verified mobile on refresh', () => {
    // Blocked when unauthenticated
    const unauthHtml = renderCustomerRoutes(
      '/profile/complete-profile',
      buildContextValue({ status: 'unauthenticated' })
    );
    assert.equal(unauthHtml, '');

    // Shows loading state while refreshing session
    const checkingHtml = renderCustomerRoutes(
      '/profile/complete-profile',
      buildContextValue({ status: 'checking' })
    );
    assert.match(checkingHtml, /Checking your session/);

    // Renders form with read-only verified mobile when profile_incomplete
    const incompleteHtml = renderCustomerRoutes(
      '/profile/complete-profile',
      buildContextValue({
        status: 'profile_incomplete',
        customer: {
          id: '22222222-2222-2222-2222-222222222222',
          mobile_number: '+919123456789',
          full_name: null,
          phone_verified: true,
          phone_verified_at: '2026-12-30T15:00:00Z',
          profile_completed: false,
        },
      })
    );
    assert.match(incompleteHtml, /Complete Your Profile/);
    assert.match(incompleteHtml, /\+91 91234 56789/);
    assert.match(incompleteHtml, /readOnly=""/i);
    assert.match(incompleteHtml, />Continue<\/button>/);
  });

  it('confirms mock auth files are removed and admin auth renders independently', () => {
    assert.equal(
      fs.existsSync(
        path.join(frontendRoot, 'src', 'mocks', 'customerAuthMock.ts')
      ),
      false
    );
    assert.equal(
      fs.existsSync(
        path.join(frontendRoot, 'src', 'api', 'customerAuthTypes.ts')
      ),
      false
    );

    const adminHtml = renderToStaticMarkup(
      React.createElement(
        AdminAuthProviderComp,
        null,
        React.createElement(
          MemoryRouter,
          { initialEntries: ['/admin/login'] },
          React.createElement(
            Routes,
            null,
            React.createElement(Route, {
              path: '/admin/login',
              element: React.createElement(AdminLoginComp),
            })
          )
        )
      )
    );
    assert.match(adminHtml, /Verifying administrator session/);
  });
});
