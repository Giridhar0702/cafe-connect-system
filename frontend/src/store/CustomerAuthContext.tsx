import React, { useCallback, useRef, useState } from 'react';
import {
  CustomerAuthError,
  customerAuthApi,
  type CustomerAuthService,
  type CustomerProfile,
  type RequestOtpResult,
  type VerifyOtpResult,
} from '../api/customerAuthApi.ts';
import { sanitizeMobileInputDigits } from '../utils/customerAuthValidation.ts';
import {
  CustomerAuthContext,
  type CustomerAuthStage,
} from './customerAuthStore.ts';

export interface CustomerAuthProviderProps {
  children: React.ReactNode;
  /** Optional service injection for isolated automated tests. */
  service?: CustomerAuthService;
}

export const CustomerAuthProvider: React.FC<CustomerAuthProviderProps> = ({
  children,
  service = customerAuthApi,
}) => {
  const [authStage, setAuthStage] =
    useState<CustomerAuthStage>('unauthenticated');
  const [customer, setCustomer] = useState<CustomerProfile | null>(null);
  const [pendingMobile, setPendingMobileState] = useState<string>('');
  const [verificationToken, setVerificationToken] = useState<string | null>(
    null
  );
  const [isBusy, setIsBusy] = useState<boolean>(false);

  // Synchronous lock to prevent duplicate submissions within the same render tick.
  const inFlightRef = useRef<boolean>(false);

  const setPendingMobile = useCallback((mobileDigits: string) => {
    setPendingMobileState(sanitizeMobileInputDigits(mobileDigits));
  }, []);

  const beginLogin = useCallback(() => {
    setAuthStage((prev) =>
      prev === 'authenticated' ? 'authenticated' : 'entering_mobile'
    );
    setVerificationToken(null);
  }, []);

  const changeMobileNumber = useCallback(() => {
    if (inFlightRef.current) return;
    setVerificationToken(null);
    setAuthStage((prev) =>
      prev === 'authenticated' ? 'authenticated' : 'entering_mobile'
    );
  }, []);

  const requestOtp = useCallback(
    async (mobileInput: string): Promise<RequestOtpResult> => {
      if (inFlightRef.current) {
        throw new CustomerAuthError(
          'INVALID_MOBILE',
          'A request is already in progress. Please wait.'
        );
      }

      inFlightRef.current = true;
      setIsBusy(true);

      try {
        const result = await service.requestOtp(mobileInput);
        setPendingMobileState(result.mobileNumber);
        setVerificationToken(null);
        setAuthStage('otp_requested');
        return result;
      } finally {
        inFlightRef.current = false;
        setIsBusy(false);
      }
    },
    [service]
  );

  const resendOtp = useCallback(async (): Promise<RequestOtpResult> => {
    if (!pendingMobile) {
      throw new CustomerAuthError(
        'OTP_NOT_REQUESTED',
        'Please enter your mobile number first.'
      );
    }
    return requestOtp(pendingMobile);
  }, [pendingMobile, requestOtp]);

  const verifyOtp = useCallback(
    async (otpInput: string): Promise<VerifyOtpResult> => {
      if (inFlightRef.current) {
        throw new CustomerAuthError(
          'INVALID_OTP',
          'Verification is already in progress. Please wait.'
        );
      }

      if (!pendingMobile) {
        throw new CustomerAuthError(
          'OTP_NOT_REQUESTED',
          'Please request an OTP first.'
        );
      }

      inFlightRef.current = true;
      setIsBusy(true);
      setAuthStage('verifying_otp');

      try {
        const result = await service.verifyOtp(pendingMobile, otpInput);

        if (result.status === 'authenticated') {
          setCustomer(result.customer);
          setVerificationToken(null);
          setPendingMobileState('');
          setAuthStage('authenticated');
        } else {
          setPendingMobileState(result.mobileNumber);
          setVerificationToken(result.verificationToken);
          setAuthStage('profile_completion_required');
        }

        return result;
      } catch (err) {
        // Restore otp_requested stage while preserving pendingMobile so user can retry.
        setAuthStage('otp_requested');
        throw err;
      } finally {
        inFlightRef.current = false;
        setIsBusy(false);
      }
    },
    [pendingMobile, service]
  );

  const completeProfile = useCallback(
    async (fullNameInput: string): Promise<CustomerProfile> => {
      if (authStage !== 'profile_completion_required' || !verificationToken) {
        throw new CustomerAuthError(
          'VERIFICATION_REQUIRED',
          'Mobile OTP verification is required before completing your profile.',
          403
        );
      }

      if (inFlightRef.current) {
        throw new CustomerAuthError(
          'INVALID_NAME',
          'Profile submission is already in progress. Please wait.'
        );
      }

      inFlightRef.current = true;
      setIsBusy(true);

      try {
        const createdProfile = await service.completeProfile(
          verificationToken,
          fullNameInput
        );
        setCustomer(createdProfile);
        setVerificationToken(null);
        setPendingMobileState('');
        setAuthStage('authenticated');
        return createdProfile;
      } finally {
        inFlightRef.current = false;
        setIsBusy(false);
      }
    },
    [authStage, service, verificationToken]
  );

  const updateCustomerName = useCallback(
    async (fullNameInput: string): Promise<CustomerProfile> => {
      if (authStage !== 'authenticated' || !customer) {
        throw new CustomerAuthError(
          'UNAUTHORIZED',
          'Please log in to update your profile.',
          401
        );
      }

      if (inFlightRef.current) {
        throw new CustomerAuthError(
          'INVALID_NAME',
          'Profile update is already in progress. Please wait.'
        );
      }

      inFlightRef.current = true;
      setIsBusy(true);

      try {
        const updatedProfile = await service.updateProfileName(
          customer.normalizedMobile,
          fullNameInput
        );
        setCustomer(updatedProfile);
        return updatedProfile;
      } finally {
        inFlightRef.current = false;
        setIsBusy(false);
      }
    },
    [authStage, customer, service]
  );

  const logout = useCallback(async (): Promise<void> => {
    inFlightRef.current = true;
    setIsBusy(true);

    try {
      await service.logout();
    } catch {
      // Even if a service error occurs in non-dev mode, clear local customer state safely.
    } finally {
      setCustomer(null);
      setPendingMobileState('');
      setVerificationToken(null);
      setAuthStage('unauthenticated');
      inFlightRef.current = false;
      setIsBusy(false);
    }
  }, [service]);

  return (
    <CustomerAuthContext.Provider
      value={{
        authStage,
        isAuthenticated: authStage === 'authenticated' && customer !== null,
        customer,
        pendingMobile,
        isBusy,
        beginLogin,
        setPendingMobile,
        changeMobileNumber,
        requestOtp,
        resendOtp,
        verifyOtp,
        completeProfile,
        updateCustomerName,
        logout,
      }}
    >
      {children}
    </CustomerAuthContext.Provider>
  );
};
