import React, { useRef, useState } from 'react';
import { Navigate, useNavigate } from 'react-router-dom';
import { AlertCircle, CheckCircle2, UserCheck } from 'lucide-react';
import { CustomerAuthError } from '../../api/customerAuthApi.ts';
import { useCustomerAuth } from '../../store/customerAuthStore.ts';
import {
  MAX_CUSTOMER_NAME_LENGTH,
  formatIndianMobileWithCode,
  getCustomerNameValidationError,
} from '../../utils/customerAuthValidation.ts';

const CompleteProfilePage: React.FC = () => {
  const navigate = useNavigate();
  const {
    authStage,
    isAuthenticated,
    pendingMobile,
    isBusy,
    completeProfile,
  } = useCustomerAuth();

  const [fullName, setFullName] = useState<string>('');
  const [nameTouched, setNameTouched] = useState<boolean>(false);
  const [errorMessage, setErrorMessage] = useState<string>('');
  const [isSubmitting, setIsSubmitting] = useState<boolean>(false);
  const submitLockRef = useRef<boolean>(false);

  if (isAuthenticated) {
    return <Navigate to="/profile" replace />;
  }

  // Prevent direct access before simulated OTP verification succeeds.
  if (authStage !== 'profile_completion_required' || !pendingMobile) {
    return <Navigate to="/profile/login" replace />;
  }

  const nameValidationError = getCustomerNameValidationError(fullName);
  const isWhitespaceOnly =
    fullName.length > 0 && fullName.trim().length === 0;
  const showInlineNameError =
    !errorMessage &&
    (isWhitespaceOnly || (nameTouched && nameValidationError !== null));
  const isDisabled = isBusy || isSubmitting;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (submitLockRef.current || isDisabled) {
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
      await completeProfile(fullName);
      navigate('/profile', { replace: true });
    } catch (err) {
      if (err instanceof CustomerAuthError) {
        setErrorMessage(err.message);
      } else {
        setErrorMessage('Unable to save your profile right now. Please try again.');
      }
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
                disabled={isDisabled}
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
                value={formatIndianMobileWithCode(pendingMobile)}
                readOnly
                aria-readonly="true"
                tabIndex={-1}
                className="w-full p-3 border border-gray-200 rounded-xl bg-gray-50 text-gray-500 font-medium cursor-not-allowed focus:outline-none"
              />
            </div>

            <button
              type="submit"
              disabled={nameValidationError !== null || isDisabled}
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
