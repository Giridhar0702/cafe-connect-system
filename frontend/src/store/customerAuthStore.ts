import { createContext, useContext } from 'react';
import type {
  CustomerProfileDetail,
  CustomerProfileResponse,
  SendCustomerOtpResponse,
  VerifyCustomerOtpResponse,
} from '../api/customerAuthApi.ts';

export type CustomerAuthStatus =
  | 'checking'
  | 'unauthenticated'
  | 'profile_incomplete'
  | 'authenticated'
  | 'unavailable';

export interface PendingOtpChallenge {
  challengeId: string;
  mobileNumber: string;
  expiresAt: string;
  resendAfterSeconds: number;
}

export interface CustomerSessionCheckResult {
  status: CustomerAuthStatus;
  customer: CustomerProfileDetail | null;
  error: string | null;
}

export interface CustomerAuthContextValue {
  status: CustomerAuthStatus;
  customer: CustomerProfileDetail | null;
  serviceError: string | null;
  pendingChallenge: PendingOtpChallenge | null;
  isAuthenticated: boolean;
  isProfileIncomplete: boolean;
  sendOtp: (mobileNumber: string) => Promise<SendCustomerOtpResponse>;
  verifyOtp: (
    challengeId: string,
    code: string
  ) => Promise<VerifyCustomerOtpResponse>;
  completeProfile: (fullName: string) => Promise<CustomerProfileResponse>;
  updateProfile: (fullName: string) => Promise<CustomerProfileResponse>;
  refreshSession: (options?: { silent?: boolean }) => Promise<void>;
  verifySession: () => Promise<CustomerSessionCheckResult>;
  logout: () => Promise<void>;
  clearPendingChallenge: () => void;
  invalidateSession: () => void;
}

export const CustomerAuthContext = createContext<
  CustomerAuthContextValue | undefined
>(undefined);

export function useCustomerAuth(): CustomerAuthContextValue {
  const context = useContext(CustomerAuthContext);
  if (!context) {
    throw new Error(
      'useCustomerAuth must be used within a CustomerAuthProvider'
    );
  }
  return context;
}
