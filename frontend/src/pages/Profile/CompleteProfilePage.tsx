import React, { useRef, useState } from 'react';
import { Navigate, useNavigate, useSearchParams } from 'react-router-dom';
import { AlertCircle, CheckCircle2, RefreshCw, UserCheck } from 'lucide-react';
import { CustomerApiError } from '../../api/customerAuthApi.ts';
import { useCustomerAuth } from '../../store/customerAuthStore.ts';
import {
  buildCustomerAuthPath,
  resolveSafeReturnTo,
} from '../../utils/customerAuthNavigation.ts';
import {
  MAX_CUSTOMER_NAME_LENGTH,
  formatIndianMobileWithCode,
  getCustomerNameValidationError,
  normalizeCustomerName,
} from '../../utils/customerAuthValidation.ts';

function mapCompleteProfileErrorMessage(err: unknown): string {
  if (err instanceof CustomerApiError) {
    if (err.isNetworkError) {
      return 'Unable to reach the server. Please check your connection and try again.';
    }
    if (err.status === 401) {
      return 'Your verification session has expired. Please log in again.';
    }
    if (err.status === 503) {
      return 'Authentication service is temporarily unavailable. Please try again.';
    }
    return err.detail || 'Unable to save your profile right now. Please try again.';
  }
  return 'Unable to save your profile right now. Please try again.';
}

const CompleteProfilePage: React.FC = () => {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const returnTo = resolveSafeReturnTo(searchParams.get('returnTo'));
  const {
    status,
    customer,
    serviceError,
    completeProfile,
    refreshSession,
  } = useCustomerAuth();

  const [fullName, setFullName] = useState<string>('');
  const [nameTouched, setNameTouched] = useState<boolean>(false);
  const [errorMessage, setErrorMessage] = useState<string>('');
  const [isSubmitting, setIsSubmitting] = useState<boolean>(false);
  const submitLockRef = useRef<boolean>(false);

  // Wait for `/me` session check so refreshing during onboarding restores verified state.
  if (status === 'checking') {
    return (
      <div className="min-h-screen bg-gray-50 py-12 pb-24 md:pb-12">
        <div className="max-w-md mx-auto px-4 sm:px-6">
          <div className="bg-white rounded-3xl shadow-sm p-8 border border-gray-100 min-h-[280px] flex items-center justify-center">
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
        <div className="max-w-md mx-auto px-4 sm:px-6">
          <div className="bg-white rounded-3xl shadow-sm p-8 border border-gray-100 flex flex-col items-center justify-center text-center">
            <div
              role="alert"
              className="mb-6 p-3.5 bg-red-50 border border-red-200 text-red-700 rounded-xl flex items-start text-sm text-left"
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

  if (status === 'authenticated') {
    return <Navigate to={returnTo} replace />;
  }

  // Block direct access without a verified incomplete session.
  if (status !== 'profile_incomplete' || !customer) {
    return (
      <Navigate
        to={buildCustomerAuthPath('/profile/login', returnTo)}
        replace
      />
    );
  }

  const nameValidationError = getCustomerNameValidationError(fullName);
  const isWhitespaceOnly =
    fullName.length > 0 && fullName.trim().length === 0;
  const showInlineNameError =
    !errorMessage &&
    (isWhitespaceOnly || (nameTouched && nameValidationError !== null));

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (submitLockRef.current || isSubmitting) {
      return;
    }

    setNameTouched(true);
    if (nameValidationError !== null) {
      setErrorMessage(nameValidationError);
      return;
    }

    submitLockRef.current = true;
    setIsSubmitting(true);
    setErrorMessage('');

    try {
      await completeProfile(normalizeCustomerName(fullName));
      navigate(returnTo, { replace: true });
    } catch (err) {
      if (err instanceof CustomerApiError && err.status === 409) {
        await refreshSession({ silent: true });
        navigate(returnTo, { replace: true });
        return;
      }
      if (err instanceof CustomerApiError && err.status === 401) {
        navigate(buildCustomerAuthPath('/profile/login', returnTo), {
          replace: true,
        });
        return;
      }
      setErrorMessage(mapCompleteProfileErrorMessage(err));
    } finally {
      submitLockRef.current = false;
      setIsSubmitting(false);
    }
  };

  return (
    <div className="min-h-screen bg-gray-50 py-12 pb-24 md:pb-12">
      <div className="max-w-md mx-auto px-4 sm:px-6">
        <div className="bg-white rounded-3xl shadow-sm p-6 sm:p-8 border border-gray-100">
          <div className="flex flex-col items-center text-center mb-6">
            <div className="w-16 h-16 bg-primary-100 rounded-full flex items-center justify-center text-primary-600 mb-4">
              <UserCheck className="w-8 h-8" />
            </div>
            <h1 className="text-2xl sm:text-3xl font-extrabold text-gray-900">
              Complete Your Profile
            </h1>
            <p className="text-sm text-gray-500 mt-1.5">
              Enter your name to finish setting up your account
            </p>
          </div>

          {errorMessage && (
            <div
              role="alert"
              className="mb-5 p-3.5 bg-red-50 border border-red-200 text-red-700 rounded-xl flex items-start text-sm"
            >
              <AlertCircle className="w-5 h-5 mr-2.5 shrink-0 text-red-600 mt-0.5" />
              <span className="font-medium">{errorMessage}</span>
            </div>
          )}

          <form onSubmit={handleSubmit} noValidate className="space-y-5">
            <div>
              <label
                htmlFor="customer-full-name"
                className="block text-sm font-medium text-gray-700 mb-1.5"
              >
                Full Name
              </label>
              <input
                id="customer-full-name"
                name="fullName"
                type="text"
                autoComplete="name"
                maxLength={MAX_CUSTOMER_NAME_LENGTH}
                value={fullName}
                onChange={(e) => {
                  setFullName(e.target.value);
                  if (errorMessage) {
                    setErrorMessage('');
                  }
                }}
                onBlur={() => setNameTouched(true)}
                disabled={isSubmitting}
                placeholder="Enter your full name"
                aria-invalid={showInlineNameError ? 'true' : 'false'}
                className={`w-full p-3 border rounded-xl text-gray-900 placeholder-gray-400 focus:outline-none focus:ring-2 transition disabled:bg-gray-50 disabled:text-gray-500 ${
                  showInlineNameError
                    ? 'border-red-400 focus:ring-red-500 focus:border-red-500'
                    : 'border-gray-300 focus:ring-primary-500 focus:border-primary-500'
                }`}
              />
              {showInlineNameError && (
                <p className="mt-1.5 text-xs font-medium text-red-600">
                  {isWhitespaceOnly
                    ? 'Full name cannot be empty or whitespace only.'
                    : nameValidationError}
                </p>
              )}
            </div>

            <div>
              <div className="flex items-center justify-between mb-1.5">
                <label
                  htmlFor="verified-mobile-number"
                  className="block text-sm font-medium text-gray-700"
                >
                  Mobile Number
                </label>
                <span className="inline-flex items-center text-xs font-semibold text-green-700 bg-green-50 px-2 py-0.5 rounded-full border border-green-200">
                  <CheckCircle2 className="w-3.5 h-3.5 mr-1" />
                  Verified
                </span>
              </div>
              <input
                id="verified-mobile-number"
                name="verifiedMobile"
                type="tel"
                value={formatIndianMobileWithCode(customer.mobile_number)}
                readOnly
                aria-readonly="true"
                tabIndex={-1}
                className="w-full p-3 border border-gray-200 rounded-xl bg-gray-50 text-gray-500 font-medium cursor-not-allowed focus:outline-none"
              />
            </div>

            <button
              type="submit"
              disabled={nameValidationError !== null || isSubmitting}
              className="w-full py-3.5 px-6 bg-primary-600 text-white rounded-xl font-bold hover:bg-primary-700 transition shadow-md disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {isSubmitting ? 'Saving...' : 'Continue'}
            </button>
          </form>
        </div>
      </div>
    </div>
  );
};

export default CompleteProfilePage;
