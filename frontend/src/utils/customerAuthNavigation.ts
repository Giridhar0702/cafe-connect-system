/**
 * Allowlist-based navigation helpers for post-authentication customer redirects.
 * Prevents open redirects, external URLs, protocol-relative URLs, and navigation
 * into administrator or auth-loop routes.
 */

export const DEFAULT_CUSTOMER_POST_AUTH_PATH = '/profile';

export const ALLOWED_CUSTOMER_RETURN_TO_PATHS = new Set<string>([
  '/profile',
  '/checkout',
  '/cart',
]);

/**
 * Returns true ONLY if candidate matches an exact allowlisted internal customer route.
 */
export function isAllowedCustomerReturnTo(
  candidate: string | null | undefined
): candidate is string {
  if (typeof candidate !== 'string') {
    return false;
  }
  return ALLOWED_CUSTOMER_RETURN_TO_PATHS.has(candidate);
}

/**
 * Resolves a raw `returnTo` value to an allowlisted internal path, falling back
 * to `/profile` when missing, empty, or unsafe.
 */
export function resolveSafeReturnTo(
  raw: string | null | undefined
): string {
  if (isAllowedCustomerReturnTo(raw)) {
    return raw;
  }
  return DEFAULT_CUSTOMER_POST_AUTH_PATH;
}

/**
 * Builds a customer auth route path preserving a validated `returnTo` query
 * parameter when the destination differs from the default `/profile`.
 */
export function buildCustomerAuthPath(
  basePath: '/profile/login' | '/profile/complete-profile',
  returnTo?: string | null
): string {
  const safeDestination = resolveSafeReturnTo(returnTo);
  if (safeDestination === DEFAULT_CUSTOMER_POST_AUTH_PATH) {
    return basePath;
  }
  return `${basePath}?returnTo=${encodeURIComponent(safeDestination)}`;
}
