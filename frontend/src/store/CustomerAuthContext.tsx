import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  CustomerApiError,
  completeCustomerProfile,
  getCustomerSession,
  logoutCustomer,
  registerCustomerUnauthorizedHandler,
  sendCustomerOtp,
  updateCustomerProfile,
  verifyCustomerOtp,
  type CustomerProfileDetail,
  type CustomerProfileResponse,
  type SendCustomerOtpResponse,
  type VerifyCustomerOtpResponse,
} from '../api/customerAuthApi.ts';
import {
  CustomerAuthContext,
  type CustomerAuthStatus,
  type CustomerSessionCheckResult,
  type PendingOtpChallenge,
} from './customerAuthStore.ts';

function formatServiceUnavailableMessage(err: unknown): string {
  if (err instanceof CustomerApiError && err.isNetworkError) {
    return 'Unable to reach the authentication server. Please verify that the backend is running and try again.';
  }
  return 'Authentication service is temporarily unavailable. Please try again.';
}

export const CustomerAuthProvider: React.FC<{ children: React.ReactNode }> = ({
  children,
}) => {
  const [status, setStatus] = useState<CustomerAuthStatus>('checking');
  const [customer, setCustomer] = useState<CustomerProfileDetail | null>(null);
  const [serviceError, setServiceError] = useState<string | null>(null);
  const [pendingChallenge, setPendingChallenge] =
    useState<PendingOtpChallenge | null>(null);

  // Monotonic generation counter and abort controller prevent stale `/me` responses
  // from overwriting newer authentication state transitions.
  const authGenerationRef = useRef<number>(0);
  const activeCheckControllerRef = useRef<AbortController | null>(null);

  const abortActiveCheck = useCallback(() => {
    if (activeCheckControllerRef.current) {
      activeCheckControllerRef.current.abort();
      activeCheckControllerRef.current = null;
    }
  }, []);

  const applySessionDetail = useCallback((detail: CustomerProfileDetail) => {
    setCustomer(detail);
    setServiceError(null);
    setStatus(
      detail.profile_completed ? 'authenticated' : 'profile_incomplete'
    );
  }, []);

  const clearPendingChallenge = useCallback(() => {
    setPendingChallenge(null);
  }, []);

  const invalidateSession = useCallback(() => {
    abortActiveCheck();
    authGenerationRef.current += 1;
    setCustomer(null);
    setPendingChallenge(null);
    setServiceError(null);
    setStatus('unauthenticated');
  }, [abortActiveCheck]);

  const checkSession = useCallback(
    async (options?: { silent?: boolean }) => {
      const silent = options?.silent ?? false;

      abortActiveCheck();
      const controller = new AbortController();
      activeCheckControllerRef.current = controller;
      const requestGeneration = authGenerationRef.current;

      if (!silent) {
        setStatus('checking');
        setServiceError(null);
      }

      try {
        const data = await getCustomerSession(controller.signal);
        if (requestGeneration !== authGenerationRef.current) {
          return;
        }
        applySessionDetail(data.customer);
      } catch (err) {
        if (
          (err instanceof DOMException && err.name === 'AbortError') ||
          requestGeneration !== authGenerationRef.current
        ) {
          return;
        }

        if (err instanceof CustomerApiError && err.status === 401) {
          setCustomer(null);
          setServiceError(null);
          setStatus('unauthenticated');
          return;
        }

        if (silent) {
          // Do not treat temporary backend/network failures as logout during background checks.
          return;
        }

        setCustomer(null);
        setServiceError(formatServiceUnavailableMessage(err));
        setStatus('unavailable');
      } finally {
        if (activeCheckControllerRef.current === controller) {
          activeCheckControllerRef.current = null;
        }
      }
    },
    [abortActiveCheck, applySessionDetail]
  );

  // Register customer-only global 401 handler for protected customer API calls.
  useEffect(() => {
    registerCustomerUnauthorizedHandler(invalidateSession);
    return () => {
      registerCustomerUnauthorizedHandler(null);
    };
  }, [invalidateSession]);

  // Restore customer session from HttpOnly cookie on initial mount / page refresh.
  useEffect(() => {
    void checkSession({ silent: false });
    return () => {
      abortActiveCheck();
    };
  }, [abortActiveCheck, checkSession]);

  // Silently revalidate active sessions when returning focus to the browser tab.
  useEffect(() => {
    if (status !== 'authenticated' && status !== 'profile_incomplete') {
      return;
    }

    const handleFocus = () => {
      void checkSession({ silent: true });
    };

    window.addEventListener('focus', handleFocus);
    return () => {
      window.removeEventListener('focus', handleFocus);
    };
  }, [checkSession, status]);

  const sendOtp = useCallback(
    async (mobileNumber: string): Promise<SendCustomerOtpResponse> => {
      const response = await sendCustomerOtp(mobileNumber);
      setPendingChallenge({
        challengeId: response.challenge_id,
        mobileNumber,
        expiresAt: response.expires_at,
        resendAfterSeconds: response.resend_after_seconds,
      });
      return response;
    },
    []
  );

  const verifyOtp = useCallback(
    async (
      challengeId: string,
      code: string
    ): Promise<VerifyCustomerOtpResponse> => {
      const response = await verifyCustomerOtp(challengeId, code);

      abortActiveCheck();
      authGenerationRef.current += 1;

      setPendingChallenge(null);
      setServiceError(null);
      setCustomer({
        id: response.customer.id,
        mobile_number: response.customer.mobile_number,
        full_name: response.customer.full_name,
        phone_verified: true,
        phone_verified_at: null,
        profile_completed: response.profile_completed,
      });
      setStatus(
        response.profile_completed ? 'authenticated' : 'profile_incomplete'
      );

      // Silently fetch `/me` to populate `phone_verified_at` without blocking navigation.
      void checkSession({ silent: true });
      return response;
    },
    [abortActiveCheck, checkSession]
  );

  const completeProfile = useCallback(
    async (fullName: string): Promise<CustomerProfileResponse> => {
      const response = await completeCustomerProfile(fullName);

      abortActiveCheck();
      authGenerationRef.current += 1;

      setServiceError(null);
      setCustomer((prev) => ({
        id: response.customer.id,
        mobile_number: response.customer.mobile_number,
        full_name: response.customer.full_name,
        phone_verified: true,
        phone_verified_at: prev?.phone_verified_at ?? null,
        profile_completed: response.profile_completed,
      }));
      setStatus(
        response.profile_completed ? 'authenticated' : 'profile_incomplete'
      );

      // Silently refresh session metadata after cookie rotation.
      void checkSession({ silent: true });
      return response;
    },
    [abortActiveCheck, checkSession]
  );

  const updateProfile = useCallback(
    async (fullName: string): Promise<CustomerProfileResponse> => {
      const response = await updateCustomerProfile(fullName);

      abortActiveCheck();
      authGenerationRef.current += 1;

      setCustomer((prev) =>
        prev
          ? {
              ...prev,
              full_name: response.customer.full_name,
              profile_completed: response.profile_completed,
            }
          : {
              id: response.customer.id,
              mobile_number: response.customer.mobile_number,
              full_name: response.customer.full_name,
              phone_verified: true,
              phone_verified_at: null,
              profile_completed: response.profile_completed,
            }
      );

      return response;
    },
    [abortActiveCheck]
  );

  const logout = useCallback(async (): Promise<void> => {
    // Only clear customer identity after the backend confirms revocation (HTTP 204).
    await logoutCustomer();

    abortActiveCheck();
    authGenerationRef.current += 1;
    setCustomer(null);
    setPendingChallenge(null);
    setServiceError(null);
    setStatus('unauthenticated');
  }, [abortActiveCheck]);

  const refreshSession = useCallback(
    async (options?: { silent?: boolean }): Promise<void> => {
      await checkSession(options);
    },
    [checkSession]
  );

  /**
   * Explicitly verify the active `customer_session` cookie against
   * `GET /api/v1/customer/auth/me` and return the resolved outcome without
   * falsely logging out on temporary network or 503 failures.
   */
  const verifySession = useCallback(async (): Promise<CustomerSessionCheckResult> => {
    abortActiveCheck();
    const controller = new AbortController();
    activeCheckControllerRef.current = controller;
    const requestGeneration = authGenerationRef.current;

    try {
      const data = await getCustomerSession(controller.signal);
      if (requestGeneration !== authGenerationRef.current) {
        return {
          status: data.customer.profile_completed
            ? 'authenticated'
            : 'profile_incomplete',
          customer: data.customer,
          error: null,
        };
      }
      applySessionDetail(data.customer);
      return {
        status: data.customer.profile_completed
          ? 'authenticated'
          : 'profile_incomplete',
        customer: data.customer,
        error: null,
      };
    } catch (err) {
      if (err instanceof CustomerApiError && err.status === 401) {
        if (requestGeneration === authGenerationRef.current) {
          setCustomer(null);
          setServiceError(null);
          setStatus('unauthenticated');
        }
        return {
          status: 'unauthenticated',
          customer: null,
          error: null,
        };
      }

      const message = formatServiceUnavailableMessage(err);
      if (requestGeneration === authGenerationRef.current) {
        setStatus((prev) => {
          if (prev === 'checking') {
            setCustomer(null);
            setServiceError(message);
            return 'unavailable';
          }
          return prev;
        });
      }
      return {
        status: 'unavailable',
        customer: null,
        error: message,
      };
    } finally {
      if (activeCheckControllerRef.current === controller) {
        activeCheckControllerRef.current = null;
      }
    }
  }, [abortActiveCheck, applySessionDetail]);

  return (
    <CustomerAuthContext.Provider
      value={{
        status,
        customer,
        serviceError,
        pendingChallenge,
        isAuthenticated: status === 'authenticated' && customer !== null,
        isProfileIncomplete:
          status === 'profile_incomplete' && customer !== null,
        sendOtp,
        verifyOtp,
        completeProfile,
        updateProfile,
        refreshSession,
        verifySession,
        logout,
        clearPendingChallenge,
        invalidateSession,
      }}
    >
      {children}
    </CustomerAuthContext.Provider>
  );
};
