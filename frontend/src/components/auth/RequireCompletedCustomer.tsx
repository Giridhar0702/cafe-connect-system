import React from 'react';
import { Navigate, useLocation } from 'react-router-dom';
import { AlertCircle, RefreshCw } from 'lucide-react';
import { useCustomerAuth } from '../../store/customerAuthStore.ts';
import {
  buildCustomerAuthPath,
  resolveSafeReturnTo,
} from '../../utils/customerAuthNavigation.ts';

export interface RequireCompletedCustomerProps {
  children: React.ReactNode;
  /** Optional explicit allowlisted destination preserved across login/onboarding. */
  returnTo?: string;
}

/**
 * Route guard protecting customer-only pages that require a verified,
 * completed customer profile (such as `/checkout`).
 *
 * - Never renders protected children before session verification succeeds.
 * - Preserves cart state untouched across redirects and unavailable errors.
 */
const RequireCompletedCustomer: React.FC<RequireCompletedCustomerProps> = ({
  children,
  returnTo,
}) => {
  const location = useLocation();
  const { status, customer, serviceError, refreshSession } = useCustomerAuth();

  const safeReturnTo = resolveSafeReturnTo(returnTo ?? location.pathname);

  if (status === 'checking') {
    return (
      <div className="min-h-screen bg-gray-50 py-12 pb-24 md:pb-12">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8">
          <div className="bg-white rounded-3xl shadow-sm p-8 border border-gray-100 min-h-[420px] flex items-center justify-center">
            <p className="text-sm font-medium text-gray-500">
              Checking your session...
            </p>
          </div>
        </div>
      </div>
    );
  }

  if (status === 'unavailable') {
    return (
      <div className="min-h-screen bg-gray-50 py-12 pb-24 md:pb-12">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8">
          <div className="bg-white rounded-3xl shadow-sm p-8 border border-gray-100 min-h-[420px] flex flex-col items-center justify-center text-center">
            <div
              role="alert"
              className="mb-6 max-w-md p-4 bg-red-50 border border-red-200 text-red-700 rounded-xl flex items-start text-sm text-left"
            >
              <AlertCircle className="w-5 h-5 mr-2.5 shrink-0 text-red-600 mt-0.5" />
              <span className="font-medium">
                {serviceError ??
                  'Authentication service is temporarily unavailable. Please try again.'}
              </span>
            </div>
            <button
              type="button"
              onClick={() => {
                void refreshSession({ silent: false });
              }}
              className="inline-flex items-center justify-center px-6 py-3 bg-primary-600 text-white rounded-xl font-bold hover:bg-primary-700 transition shadow-md"
            >
              <RefreshCw className="w-4 h-4 mr-2" />
              Retry
            </button>
          </div>
        </div>
      </div>
    );
  }

  if (status === 'profile_incomplete') {
    return (
      <Navigate
        to={buildCustomerAuthPath('/profile/complete-profile', safeReturnTo)}
        replace
      />
    );
  }

  if (status !== 'authenticated' || !customer || !customer.profile_completed) {
    return (
      <Navigate
        to={buildCustomerAuthPath('/profile/login', safeReturnTo)}
        replace
      />
    );
  }

  return <>{children}</>;
};

export default RequireCompletedCustomer;
