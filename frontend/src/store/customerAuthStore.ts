import { createContext, useContext } from 'react';
import type {
  CustomerProfile,
  RequestOtpResult,
  VerifyOtpResult,
} from '../api/customerAuthApi.ts';

export type CustomerAuthStage =
  | 'unauthenticated'
  | 'entering_mobile'
  | 'otp_requested'
  | 'verifying_otp'
  | 'profile_completion_required'
  | 'authenticated';

export interface CustomerAuthContextValue {
  authStage: CustomerAuthStage;
  isAuthenticated: boolean;
  customer: CustomerProfile | null;
  pendingMobile: string;
  isBusy: boolean;
  beginLogin: () => void;
  setPendingMobile: (mobileDigits: string) => void;
  changeMobileNumber: () => void;
  requestOtp: (mobileInput: string) => Promise<RequestOtpResult>;
  resendOtp: () => Promise<RequestOtpResult>;
  verifyOtp: (otpInput: string) => Promise<VerifyOtpResult>;
  completeProfile: (fullNameInput: string) => Promise<CustomerProfile>;
  updateCustomerName: (fullNameInput: string) => Promise<CustomerProfile>;
  logout: () => Promise<void>;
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
