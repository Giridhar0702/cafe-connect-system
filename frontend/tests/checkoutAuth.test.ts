import assert from 'node:assert/strict';
import { after, before, beforeEach, describe, it } from 'node:test';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { createServer, type ViteDevServer } from 'vite';

import type { CustomerProfileDetail } from '../src/api/customerAuthApi.ts';
import type {
  CustomerAuthContextValue,
  CustomerAuthStatus,
} from '../src/store/customerAuthStore.ts';
import {
  DEFAULT_CUSTOMER_POST_AUTH_PATH,
  buildCustomerAuthPath,
  isAllowedCustomerReturnTo,
  resolveSafeReturnTo,
} from '../src/utils/customerAuthNavigation.ts';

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

const SAMPLE_UUID_ITEM = {
  id: '11111111-1111-4111-8111-111111111111',
  name: 'Mutton Seeraga Samba Briyani',
  description: 'Authentic seeraga samba mutton briyani.',
  price: 395,
  category: 'Briyanis',
  imageUrl: '',
  available: true,
  featured: true,
  foodType: 'NONVEG' as const,
  quantity: 2,
};

const VERIFIED_CUSTOMER: CustomerProfileDetail = {
  id: '22222222-2222-4222-8222-222222222222',
  mobile_number: '+919876543210',
  full_name: 'Anitha Krishnan',
  phone_verified: true,
  phone_verified_at: '2026-12-30T15:00:00Z',
  profile_completed: true,
};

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

describe('Safe returnTo Navigation Allowlist', () => {
  it('allows only supported internal customer routes and rejects unsafe destinations', () => {
    assert.equal(isAllowedCustomerReturnTo('/checkout'), true);
    assert.equal(isAllowedCustomerReturnTo('/profile'), true);
    assert.equal(isAllowedCustomerReturnTo('/cart'), true);
    assert.equal(resolveSafeReturnTo('/checkout'), '/checkout');
    assert.equal(
      buildCustomerAuthPath('/profile/login', '/checkout'),
      '/profile/login?returnTo=%2Fcheckout'
    );
    assert.equal(
      buildCustomerAuthPath('/profile/complete-profile', '/checkout'),
      '/profile/complete-profile?returnTo=%2Fcheckout'
    );
    assert.equal(
      buildCustomerAuthPath('/profile/login', '/profile'),
      '/profile/login'
    );

    const unsafeValues = [
      null,
      undefined,
      '',
      'https://evil.example/checkout',
      '//evil.example/checkout',
      'javascript:alert(1)',
      '/admin',
      '/admin/orders',
      '/profile/login',
      '/profile/complete-profile',
      '/checkout?evil=1',
      '/../admin',
    ];
    for (const unsafe of unsafeValues) {
      assert.equal(isAllowedCustomerReturnTo(unsafe), false);
      assert.equal(
        resolveSafeReturnTo(unsafe),
        DEFAULT_CUSTOMER_POST_AUTH_PATH
      );
      assert.equal(
        buildCustomerAuthPath('/profile/login', unsafe),
        '/profile/login'
      );
    }
  });
});

describe('Checkout Auth Guard, Cart Preservation, and Auto-Population', () => {
  let vite: ViteDevServer;
  let StoreProviderComp: React.ComponentType<{ children: React.ReactNode }>;
  let CustomerAuthCtx: React.Context<CustomerAuthContextValue | undefined>;
  let RequireCompletedCustomerComp: React.ComponentType<{
    children: React.ReactNode;
    returnTo?: string;
  }>;
  let CartComp: React.ComponentType;
  let CheckoutComp: React.ComponentType;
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
    const guardMod = await vite.ssrLoadModule(
      '/src/components/auth/RequireCompletedCustomer.tsx'
    );
    const cartMod = await vite.ssrLoadModule('/src/pages/Cart/CartPage.tsx');
    const checkoutMod = await vite.ssrLoadModule(
      '/src/pages/Checkout/CheckoutPage.tsx'
    );
    const adminAuthMod = await vite.ssrLoadModule(
      '/src/store/AdminAuthContext.tsx'
    );
    const adminLoginMod = await vite.ssrLoadModule(
      '/src/pages/Admin/AdminLogin.tsx'
    );

    StoreProviderComp = storeMod.StoreProvider;
    CustomerAuthCtx = custStoreMod.CustomerAuthContext;
    RequireCompletedCustomerComp = guardMod.default;
    CartComp = cartMod.default;
    CheckoutComp = checkoutMod.default;
    AdminAuthProviderComp = adminAuthMod.AdminAuthProvider;
    AdminLoginComp = adminLoginMod.default;
  });

  after(async () => {
    await vite?.close();
  });

  beforeEach(() => {
    fakeLocalStorage.clear();
    fakeSessionStorage.clear();
  });

  function renderAtPath(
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
                path: '/cart',
                element: React.createElement(CartComp),
              }),
              React.createElement(Route, {
                path: '/checkout',
                element: React.createElement(
                  RequireCompletedCustomerComp,
                  { returnTo: '/checkout' },
                  React.createElement(CheckoutComp)
                ),
              })
            )
          )
        )
      )
    );
  }

  it('blocks /checkout while checking, unavailable, unauthenticated, or incomplete without exposing PII', () => {
    fakeLocalStorage.setItem('cart', JSON.stringify([SAMPLE_UUID_ITEM]));

    // Checking: renders loading state, never checkout form or customer info
    const checkingHtml = renderAtPath(
      '/checkout',
      buildContextValue({ status: 'checking' })
    );
    assert.match(checkingHtml, /Checking your session/);
    assert.doesNotMatch(checkingHtml, /Anitha Krishnan/);
    assert.doesNotMatch(checkingHtml, /Delivery Location/);

    // Unavailable: renders retryable error, never redirects or clears cart
    const unavailableHtml = renderAtPath(
      '/checkout',
      buildContextValue({
        status: 'unavailable',
        serviceError: 'Auth server unreachable',
      })
    );
    assert.match(unavailableHtml, /Auth server unreachable/);
    assert.match(unavailableHtml, /Retry/);
    assert.doesNotMatch(unavailableHtml, /Delivery Location/);
    assert.equal(
      JSON.parse(fakeLocalStorage.getItem('cart') || '[]').length,
      1
    );

    // Unauthenticated & incomplete render <Navigate> redirect (empty SSR, zero checkout content)
    const unauthHtml = renderAtPath(
      '/checkout',
      buildContextValue({ status: 'unauthenticated' })
    );
    assert.equal(unauthHtml, '');

    const incompleteHtml = renderAtPath(
      '/checkout',
      buildContextValue({
        status: 'profile_incomplete',
        customer: {
          ...VERIFIED_CUSTOMER,
          full_name: null,
          profile_completed: false,
        },
      })
    );
    assert.equal(incompleteHtml, '');
  });

  it('auto-populates read-only verified full name and mobile number on /checkout when authenticated', () => {
    fakeLocalStorage.setItem('cart', JSON.stringify([SAMPLE_UUID_ITEM]));

    const html = renderAtPath(
      '/checkout',
      buildContextValue({
        status: 'authenticated',
        customer: VERIFIED_CUSTOMER,
      })
    );

    assert.match(html, /Checkout/);
    assert.match(html, /Personal Details/);
    assert.match(html, /Anitha Krishnan/);
    assert.match(html, /\+91 98765 43210/);
    assert.match(html, /id="checkout-full-name"[^>]*readOnly=""/i);
    assert.match(html, /id="checkout-phone-number"[^>]*readOnly=""/i);
    assert.match(html, /Mutton Seeraga Samba Briyani/);
    assert.match(html, /₹790/);
    // Zero customer PII persisted in cart localStorage
    const savedCartRaw = fakeLocalStorage.getItem('cart') || '';
    assert.doesNotMatch(savedCartRaw, /Anitha Krishnan/);
    assert.doesNotMatch(savedCartRaw, /9876543210/);
  });

  it('prevents rendering checkout content when cart is empty even if authenticated', () => {
    fakeLocalStorage.setItem('cart', JSON.stringify([]));
    const html = renderAtPath(
      '/checkout',
      buildContextValue({
        status: 'authenticated',
        customer: VERIFIED_CUSTOMER,
      })
    );
    assert.equal(html, '');
  });

  it('preserves saved cart items, quantities, and totals for guest /cart with Proceed to Checkout', () => {
    fakeLocalStorage.setItem('cart', JSON.stringify([SAMPLE_UUID_ITEM]));
    const cartHtml = renderAtPath(
      '/cart',
      buildContextValue({ status: 'unauthenticated' })
    );
    assert.match(cartHtml, /Mutton Seeraga Samba Briyani/);
    assert.match(cartHtml, /Proceed to Checkout/);
    assert.match(cartHtml, /₹790\.00/);
  });

  it('keeps administrator auth completely independent', () => {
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
