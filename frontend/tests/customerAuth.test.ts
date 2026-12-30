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
  CustomerAuthError,
  SERVICE_UNAVAILABLE_MESSAGE,
  resolveCustomerAuthService,
  type CustomerProfile,
} from '../src/api/customerAuthApi.ts';
import {
  DEMO_CUSTOMER_OTP,
  createMockCustomerAuthService,
} from '../src/mocks/customerAuthMock.ts';
import {
  extractValidIndianMobileDigits,
  formatIndianMobileWithCode,
  getCustomerNameValidationError,
  getMobileValidationError,
  isValidIndianMobile,
  isValidOtpCode,
  sanitizeMobileInputDigits,
  sanitizeOtpDigits,
  tryNormalizeIndianMobile,
} from '../src/utils/customerAuthValidation.ts';
import type {
  CustomerAuthContextValue,
  CustomerAuthStage,
} from '../src/store/customerAuthStore.ts';

// Observable in-memory Web Storage stub for StoreProvider SSR and PII non-persistence verification.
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
  overrides: Partial<CustomerAuthContextValue> & { authStage: CustomerAuthStage }
): CustomerAuthContextValue {
  const noopAsync = async () => {
    throw new Error('Not invoked in static render test');
  };
  const customer = overrides.customer ?? null;

  return {
    authStage: overrides.authStage,
    isAuthenticated:
      overrides.authStage === 'authenticated' && customer !== null,
    customer,
    pendingMobile: overrides.pendingMobile ?? '',
    isBusy: overrides.isBusy ?? false,
    beginLogin: overrides.beginLogin ?? (() => {}),
    setPendingMobile: overrides.setPendingMobile ?? (() => {}),
    changeMobileNumber: overrides.changeMobileNumber ?? (() => {}),
    requestOtp: overrides.requestOtp ?? noopAsync,
    resendOtp: overrides.resendOtp ?? noopAsync,
    verifyOtp: overrides.verifyOtp ?? noopAsync,
    completeProfile: overrides.completeProfile ?? noopAsync,
    updateCustomerName: overrides.updateCustomerName ?? noopAsync,
    logout: overrides.logout ?? (async () => {}),
  };
}

describe('Customer Auth Validation Utilities', () => {
  it('3. accepts valid 10-digit Indian mobile numbers and rejects invalid ones', () => {
    assert.equal(isValidIndianMobile('9876543210'), true);
    assert.equal(isValidIndianMobile('6384021234'), true);
    assert.equal(isValidIndianMobile('+91 87654 32109'), true);
    assert.equal(tryNormalizeIndianMobile(' 98765-43210 '), '+919876543210');

    // Invalid lengths, non-numeric, or starting with 0-5
    assert.equal(isValidIndianMobile(''), false);
    assert.equal(isValidIndianMobile('98765'), false);
    assert.equal(isValidIndianMobile('1234567890'), false);
    assert.equal(isValidIndianMobile('0987654321'), false);
    assert.equal(isValidIndianMobile('5555555555'), false);
    assert.equal(isValidIndianMobile('98765abcde'), false);
    assert.equal(extractValidIndianMobileDigits('987654321099'), null);

    assert.notEqual(getMobileValidationError('12345'), null);
    assert.notEqual(getMobileValidationError('1234567890'), null);
    assert.equal(getMobileValidationError('9876543210'), null);
  });

  it('sanitizes mobile paste, numeric OTP paste, and rejects whitespace-only names', () => {
    assert.equal(sanitizeMobileInputDigits('+91 98765 43210'), '9876543210');
    assert.equal(sanitizeOtpDigits(' 12-34a5678 '), '123456');
    assert.equal(isValidOtpCode('123456'), true);
    assert.equal(isValidOtpCode('12345a'), false);
    assert.equal(isValidOtpCode('12345'), false);

    assert.notEqual(getCustomerNameValidationError(''), null);
    assert.notEqual(getCustomerNameValidationError('    \t\n  '), null);
    assert.equal(getCustomerNameValidationError('Karthik Raja'), null);
    assert.equal(formatIndianMobileWithCode('9876543210'), '+91 98765 43210');
  });
});

describe('Development Mock Customer Auth Service & Production Lockout', () => {
  beforeEach(() => {
    fakeLocalStorage.clear();
    fakeSessionStorage.clear();
  });

  it('3-11. completes first-time signup, logout, returning customer skip, and second new number flow strictly in memory', async () => {
    const authService = createMockCustomerAuthService({
      simulatedDelayMs: 0,
      isAllowed: () => true,
    });

    // 3. Invalid mobile rejected
    await assert.rejects(
      () => authService.requestOtp('1234567890'),
      (err: unknown) =>
        err instanceof CustomerAuthError && err.code === 'INVALID_MOBILE'
    );

    // 4. Send OTP for new customer #1
    const otpReq1 = await authService.requestOtp('9876543210');
    assert.equal(otpReq1.mobileNumber, '9876543210');
    assert.equal(otpReq1.normalizedMobile, '+919876543210');

    // 5. Incorrect OTP rejected without consuming pending OTP request
    await assert.rejects(
      () => authService.verifyOtp('9876543210', '000000'),
      (err: unknown) =>
        err instanceof CustomerAuthError && err.code === 'INVALID_OTP'
    );
    await assert.rejects(
      () => authService.verifyOtp('9876543210', '12ab56'),
      (err: unknown) =>
        err instanceof CustomerAuthError && err.code === 'INVALID_OTP'
    );

    // Direct profile completion before OTP verification is blocked
    await assert.rejects(
      () => authService.completeProfile('forged-token', 'Anitha'),
      (err: unknown) =>
        err instanceof CustomerAuthError && err.code === 'VERIFICATION_REQUIRED'
    );

    // 6. Correct demo OTP succeeds for new customer -> requires profile completion
    const verifyNew = await authService.verifyOtp(
      '9876543210',
      DEMO_CUSTOMER_OTP
    );
    assert.equal(verifyNew.status, 'profile_completion_required');
    if (verifyNew.status !== 'profile_completion_required') {
      assert.fail('Expected profile_completion_required');
    }

    // Whitespace-only name rejected without consuming verification token
    await assert.rejects(
      () => authService.completeProfile(verifyNew.verificationToken, '   '),
      (err: unknown) =>
        err instanceof CustomerAuthError && err.code === 'INVALID_NAME'
    );

    // 7 & 8. Valid name saves temporary demo profile
    const createdProfile = await authService.completeProfile(
      verifyNew.verificationToken,
      '  Meenakshi   Sundaram  '
    );
    assert.equal(createdProfile.fullName, 'Meenakshi Sundaram');
    assert.equal(createdProfile.mobileNumber, '9876543210');
    assert.equal(createdProfile.normalizedMobile, '+919876543210');

    // Edit profile updates full name while keeping mobile number read-only
    const updatedProfile = await authService.updateProfileName(
      '+919876543210',
      'Meenakshi S'
    );
    assert.equal(updatedProfile.fullName, 'Meenakshi S');
    assert.equal(updatedProfile.mobileNumber, '9876543210');

    // 9 & 10. Logout & log back in with same number (formatted differently) skips name collection
    await authService.logout();
    await authService.requestOtp('+91 98765-43210');
    const verifyReturning = await authService.verifyOtp(
      '+91 98765-43210',
      DEMO_CUSTOMER_OTP
    );
    assert.equal(verifyReturning.status, 'authenticated');
    if (verifyReturning.status === 'authenticated') {
      assert.equal(verifyReturning.customer.fullName, 'Meenakshi S');
      assert.equal(verifyReturning.customer.mobileNumber, '9876543210');
    }

    // 11. Logging in with a DIFFERENT new number requires name collection
    await authService.requestOtp('9123456780');
    const verifySecondNew = await authService.verifyOtp(
      '9123456780',
      DEMO_CUSTOMER_OTP
    );
    assert.equal(verifySecondNew.status, 'profile_completion_required');

    // Zero customer PII written to localStorage or sessionStorage
    assert.equal(fakeLocalStorage.writes.length, 0);
    assert.equal(fakeSessionStorage.writes.length, 0);
  });

  it('strictly blocks demo OTP and mock auth in production mode and excludes demo OTP from production dist bundle', async () => {
    const prodApi = resolveCustomerAuthService(false);
    await assert.rejects(
      () => prodApi.requestOtp('9876543210'),
      (err: unknown) =>
        err instanceof CustomerAuthError &&
        err.code === 'SERVICE_UNAVAILABLE' &&
        err.status === 503 &&
        err.message === SERVICE_UNAVAILABLE_MESSAGE
    );
    await assert.rejects(
      () => prodApi.verifyOtp('9876543210', '123456'),
      (err: unknown) =>
        err instanceof CustomerAuthError && err.code === 'SERVICE_UNAVAILABLE'
    );

    const lockedMock = createMockCustomerAuthService({
      simulatedDelayMs: 0,
      isAllowed: () => false,
    });
    await assert.rejects(
      () => lockedMock.requestOtp('9876543210'),
      (err: unknown) =>
        err instanceof CustomerAuthError && err.code === 'SERVICE_UNAVAILABLE'
    );

    // Inspect compiled production bundle in dist/assets/*.js to confirm dev demo OTP hint/secret is stripped
    const distAssetsDir = path.join(frontendRoot, 'dist', 'assets');
    if (fs.existsSync(distAssetsDir)) {
      const jsFiles = fs
        .readdirSync(distAssetsDir)
        .filter((f) => f.endsWith('.js'));
      assert.ok(jsFiles.length > 0, 'Expected production JS bundle in dist/assets');
      for (const jsFile of jsFiles) {
        const bundleText = fs.readFileSync(
          path.join(distAssetsDir, jsFile),
          'utf8'
        );
        assert.doesNotMatch(bundleText, /Development demo OTP/);
        assert.doesNotMatch(bundleText, /demo-vtok-/);
        assert.doesNotMatch(bundleText, /123456/);
      }
    }
  });
});

describe('Customer Auth Pages, Route Guards, and Admin Auth Isolation UI Rendering', () => {
  let vite: ViteDevServer;
  let StoreProviderComp: React.ComponentType<{ children: React.ReactNode }>;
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

    const storeMod = await vite.ssrLoadModule('/src/store/StoreContext.tsx');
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

    StoreProviderComp = storeMod.StoreProvider;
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
        StoreProviderComp,
        null,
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
      )
    );
  }

  it('1. Guest /profile displays ONLY the Login button without hardcoded data or auto-redirect', () => {
    const html = renderCustomerRoutes(
      '/profile',
      buildContextValue({ authStage: 'unauthenticated' })
    );

    assert.match(html, /Login<\/button>/);
    assert.doesNotMatch(html, /Giridhar/);
    assert.doesNotMatch(html, /9876543210/);
    assert.doesNotMatch(html, /Personal Information/);
    assert.doesNotMatch(html, /Order History/);
    assert.doesNotMatch(html, /Send OTP/);
  });

  it('2 & 4. /profile/login renders +91 mobile entry initially and reveals OTP section after Send OTP', () => {
    const mobileStepHtml = renderCustomerRoutes(
      '/profile/login',
      buildContextValue({ authStage: 'entering_mobile', pendingMobile: '' })
    );

    assert.match(mobileStepHtml, />Login<\/h1>/);
    assert.match(mobileStepHtml, /\+91/);
    assert.match(mobileStepHtml, /Send OTP/);
    assert.doesNotMatch(mobileStepHtml, /Verify OTP/);
    assert.doesNotMatch(mobileStepHtml, /password/i);
    assert.doesNotMatch(mobileStepHtml, /email/i);

    const otpStepHtml = renderCustomerRoutes(
      '/profile/login',
      buildContextValue({
        authStage: 'otp_requested',
        pendingMobile: '9876543210',
      })
    );

    assert.match(otpStepHtml, /\+91 98765 43210/);
    assert.match(otpStepHtml, />Change<\/button>/);
    assert.match(otpStepHtml, /OTP digit 1 of 6/);
    assert.match(otpStepHtml, /OTP digit 6 of 6/);
    assert.match(otpStepHtml, /Verify OTP/);
    assert.match(otpStepHtml, /Resend OTP/);
  });

  it('6 & 7. /profile/complete-profile blocks direct unverified access and renders read-only mobile when verified', () => {
    // Direct unverified access renders <Navigate to="/profile/login" replace /> (empty SSR output, zero form fields)
    for (const unverifiedStage of [
      'unauthenticated',
      'entering_mobile',
      'otp_requested',
    ] as const) {
      const guardedHtml = renderCustomerRoutes(
        '/profile/complete-profile',
        buildContextValue({
          authStage: unverifiedStage,
          pendingMobile: '9876543210',
        })
      );
      assert.equal(guardedHtml, '');
      assert.doesNotMatch(guardedHtml, /Complete Your Profile/);
    }

    // After OTP verification for new number, renders Full Name + read-only verified mobile + Continue
    const completeHtml = renderCustomerRoutes(
      '/profile/complete-profile',
      buildContextValue({
        authStage: 'profile_completion_required',
        pendingMobile: '9123456789',
      })
    );
    assert.match(completeHtml, /Complete Your Profile/);
    assert.match(completeHtml, /Full Name/);
    assert.match(completeHtml, /\+91 91234 56789/);
    assert.match(completeHtml, /readOnly=""/i);
    assert.match(completeHtml, />Continue<\/button>/);
    assert.doesNotMatch(completeHtml, /password/i);
    assert.doesNotMatch(completeHtml, /email/i);
  });

  it('8 & 9. Authenticated /profile displays customer name, read-only mobile, Logout, hides hardcoded orders, and logout restores guest view', () => {
    const demoCustomer: CustomerProfile = {
      mobileNumber: '9876543210',
      normalizedMobile: '+919876543210',
      fullName: 'Senthil Nathan',
      createdAt: new Date().toISOString(),
    };

    const authHtml = renderCustomerRoutes(
      '/profile',
      buildContextValue({
        authStage: 'authenticated',
        customer: demoCustomer,
      })
    );

    assert.match(authHtml, /Senthil Nathan/);
    assert.match(authHtml, /\+91 98765 43210/);
    assert.match(authHtml, /Personal Information/);
    assert.match(authHtml, /Order History/);
    assert.match(authHtml, /Edit Profile/);
    assert.match(authHtml, /Logout/);
    assert.doesNotMatch(authHtml, /Giridhar/);
    assert.doesNotMatch(authHtml, /ORD-1025/);
    assert.doesNotMatch(authHtml, /ORD-1020/);

    // After logout (unauthenticated stage), guest profile view is restored
    const loggedOutHtml = renderCustomerRoutes(
      '/profile',
      buildContextValue({ authStage: 'unauthenticated' })
    );
    assert.match(loggedOutHtml, /Login<\/button>/);
    assert.doesNotMatch(loggedOutHtml, /Senthil Nathan/);
  });

  it('12. Existing AdminAuthProvider and AdminLogin render independently without customer auth interference', () => {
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
