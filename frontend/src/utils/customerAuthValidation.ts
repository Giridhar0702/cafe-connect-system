/**
 * Validation, sanitization, and normalization utilities for Indian mobile numbers,
 * 6-digit numeric OTP codes, and customer profile names.
 */

export const INDIAN_MOBILE_REGEX = /^[6-9]\d{9}$/;
export const OTP_CODE_REGEX = /^\d{6}$/;
export const MAX_CUSTOMER_NAME_LENGTH = 100;

/**
 * Extracts a clean 10-digit Indian mobile number from user or order input.
 * Accepts raw 10-digit numbers ("9876543210") as well as "+91" prefixed or
 * formatted strings ("+91 98765 43210", "+91-9876543210").
 * Returns null if the input is not a valid 10-digit Indian mobile number.
 */
export function extractValidIndianMobileDigits(input: string): string | null {
  const compact = input.trim().replace(/[\s-]+/g, '');
  const withoutPrefix = compact.startsWith('+91') ? compact.slice(3) : compact;

  if (!INDIAN_MOBILE_REGEX.test(withoutPrefix)) {
    return null;
  }

  return withoutPrefix;
}

/**
 * Normalizes a valid Indian mobile number to canonical E.164 format ("+919876543210").
 * Returns null when the input is invalid.
 */
export function tryNormalizeIndianMobile(input: string): string | null {
  const digits = extractValidIndianMobileDigits(input);
  return digits ? `+91${digits}` : null;
}

/**
 * Returns true if the input represents a valid 10-digit Indian mobile number
 * starting with 6, 7, 8, or 9.
 */
export function isValidIndianMobile(input: string): boolean {
  return extractValidIndianMobileDigits(input) !== null;
}

/**
 * Sanitizes raw text entered or pasted into the 10-digit mobile input box
 * (where "+91" is already displayed as a fixed prefix).
 */
export function sanitizeMobileInputDigits(raw: string): string {
  const trimmed = raw.trim();
  const withoutCountryPrefix = trimmed.startsWith('+91')
    ? trimmed.slice(3)
    : trimmed;
  return withoutCountryPrefix.replace(/\D/g, '').slice(0, 10);
}

/**
 * Validates the current mobile digits string and returns an error message,
 * or null when valid.
 */
export function getMobileValidationError(digits: string): string | null {
  const trimmed = digits.trim();
  if (trimmed.length === 0) {
    return 'Please enter your 10-digit mobile number.';
  }
  if (!/^\d+$/.test(trimmed)) {
    return 'Mobile number must contain digits only.';
  }
  if (trimmed.length < 10) {
    return 'Please enter a complete 10-digit mobile number.';
  }
  if (!INDIAN_MOBILE_REGEX.test(trimmed)) {
    return 'Please enter a valid 10-digit Indian mobile number starting with 6, 7, 8, or 9.';
  }
  return null;
}

/**
 * Sanitizes raw text or clipboard paste for a 6-digit numeric OTP.
 */
export function sanitizeOtpDigits(raw: string): string {
  return raw.replace(/\D/g, '').slice(0, 6);
}

/**
 * Returns true if the string is strictly a 6-digit numeric OTP.
 */
export function isValidOtpCode(otp: string): boolean {
  return OTP_CODE_REGEX.test(otp);
}

/**
 * Formats a 10-digit Indian mobile number for clean UI display ("+91 98765 43210").
 */
export function formatIndianMobileWithCode(mobileDigits: string): string {
  const clean = extractValidIndianMobileDigits(mobileDigits) ?? mobileDigits.replace(/\D/g, '').slice(0, 10);
  if (clean.length === 10) {
    return `+91 ${clean.slice(0, 5)} ${clean.slice(5)}`;
  }
  return clean ? `+91 ${clean}` : '+91';
}

/**
 * Normalizes whitespace in a customer's full name (trims ends and collapses consecutive spaces).
 */
export function normalizeCustomerName(raw: string): string {
  return raw.trim().replace(/\s+/g, ' ');
}

/**
 * Validates a customer's full name, rejecting empty or whitespace-only names.
 * Returns an error message when invalid, or null when valid.
 */
export function getCustomerNameValidationError(raw: string): string | null {
  const normalized = normalizeCustomerName(raw);
  if (normalized.length === 0) {
    return 'Please enter your full name.';
  }
  if (normalized.length > MAX_CUSTOMER_NAME_LENGTH) {
    return `Full name must be ${MAX_CUSTOMER_NAME_LENGTH} characters or fewer.`;
  }
  return null;
}
