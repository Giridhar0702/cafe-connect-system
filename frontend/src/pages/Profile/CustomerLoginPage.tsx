import React, { useRef, useState } from 'react';
import { Navigate, useNavigate } from 'react-router-dom';
import {
  AlertCircle,
  ArrowLeft,
  CheckCircle2,
  Phone,
  RefreshCw,
  ShieldCheck,
} from 'lucide-react';
import { CustomerAuthError } from '../../api/customerAuthApi.ts';
import { useCustomerAuth } from '../../store/customerAuthStore.ts';
import {
  formatIndianMobileWithCode,
  getMobileValidationError,
  isValidOtpCode,
  sanitizeMobileInputDigits,
  sanitizeOtpDigits,
} from '../../utils/customerAuthValidation.ts';

type EmptySixTuple = [string, string, string, string, string, string];

const INITIAL_OTP_DIGITS: EmptySixTuple = ['', '', '', '', '', ''];

const IS_DEV_MODE =
  (import.meta as ImportMeta & { env?: { DEV?: boolean; PROD?: boolean } }).env
    ?.DEV === true &&
  (import.meta as ImportMeta & { env?: { DEV?: boolean; PROD?: boolean } }).env
    ?.PROD !== true;

function extractErrorMessage(err: unknown, fallback: string): string {
  if (err instanceof CustomerAuthError) {
    return err.message;
  }
  if (err instanceof Error && err.message) {
    return err.message;
  }
  return fallback;
}

const CustomerLoginPage: React.FC = () => {
  const navigate = useNavigate();
  const {
    authStage,
    isAuthenticated,
    pendingMobile,
    isBusy,
    setPendingMobile,
    changeMobileNumber,
    requestOtp,
    resendOtp,
    verifyOtp,
  } = useCustomerAuth();

  const [mobileInput, setMobileInput] = useState<string>(pendingMobile);
  const [mobileTouched, setMobileTouched] = useState<boolean>(false);
  const [nonNumericHint, setNonNumericHint] = useState<boolean>(false);

  const [otpDigits, setOtpDigits] =
    useState<EmptySixTuple>(INITIAL_OTP_DIGITS);
  const [errorMessage, setErrorMessage] = useState<string>('');
  const [statusNotice, setStatusNotice] = useState<string>('');
  const [activeAction, setActiveAction] = useState<
    'send' | 'verify' | 'resend' | null
  >(null);

  const submitLockRef = useRef<boolean>(false);
  const mobileInputRef = useRef<HTMLInputElement | null>(null);
  const otpRefs = useRef<Array<HTMLInputElement | null>>([
    null,
    null,
    null,
    null,
    null,
    null,
  ]);

  if (isAuthenticated) {
    return <Navigate to="/profile" replace />;
  }

  const isOtpSectionVisible =
    authStage === 'otp_requested' || authStage === 'verifying_otp';

  const currentMobile = isOtpSectionVisible
    ? pendingMobile || mobileInput
    : mobileInput;

  const mobileValidationError = getMobileValidationError(currentMobile);
  const isMobileValid = mobileValidationError === null;
  const showInlineMobileError =
    !isOtpSectionVisible &&
    !errorMessage &&
    ((mobileTouched && currentMobile.length > 0 && mobileValidationError !== null) ||
      (currentMobile.length === 10 && mobileValidationError !== null));

  const otpCode = otpDigits.join('');
  const isOtpComplete = isValidOtpCode(otpCode);
  const isControlsDisabled = isBusy || activeAction !== null;

  const focusOtpBox = (index: number) => {
    const clamped = Math.max(0, Math.min(5, index));
    otpRefs.current[clamped]?.focus();
  };

  const handleMobileInputChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const raw = e.target.value;
    const strippedFormatting = raw.trim().replace(/^\+91/, '').replace(/[\s-]+/g, '');
    const hadInvalidChars = strippedFormatting.length > 0 && /\D/.test(strippedFormatting);
    setNonNumericHint(hadInvalidChars);

    const sanitized = sanitizeMobileInputDigits(raw);
    setMobileInput(sanitized);
    setPendingMobile(sanitized);
    if (errorMessage) {
      setErrorMessage('');
    }
  };

  const handleMobilePaste = (e: React.ClipboardEvent<HTMLInputElement>) => {
    e.preventDefault();
    const pasted = e.clipboardData.getData('text');
    const sanitized = sanitizeMobileInputDigits(pasted);
    setNonNumericHint(sanitized.length === 0 && pasted.trim().length > 0);
    setMobileInput(sanitized);
    setPendingMobile(sanitized);
    setMobileTouched(true);
    if (errorMessage) {
      setErrorMessage('');
    }
  };

  const handleSendOtp = async (e: React.FormEvent) => {
    e.preventDefault();
    if (submitLockRef.current || isControlsDisabled) {
      return;
    }

    setMobileTouched(true);
    setNonNumericHint(false);

    if (!isMobileValid) {
      setErrorMessage(
        mobileValidationError ??
          'Please enter a valid 10-digit Indian mobile number.'
      );
      return;
    }

    submitLockRef.current = true;
    setActiveAction('send');
    setErrorMessage('');
    setStatusNotice('');

    try {
      const result = await requestOtp(currentMobile);
      setMobileInput(result.mobileNumber);
      setOtpDigits(INITIAL_OTP_DIGITS);
      setStatusNotice(
        `OTP sent to ${formatIndianMobileWithCode(result.mobileNumber)}`
      );
      setTimeout(() => {
        focusOtpBox(0);
      }, 0);
    } catch (err) {
      setErrorMessage(
        extractErrorMessage(
          err,
          'Unable to send OTP right now. Please try again.'
        )
      );
    } finally {
      submitLockRef.current = false;
      setActiveAction(null);
    }
  };

  const handleChangeMobileNumber = () => {
    if (submitLockRef.current || isControlsDisabled) {
      return;
    }
    const preserved = pendingMobile || mobileInput;
    setMobileInput(preserved);
    setOtpDigits(INITIAL_OTP_DIGITS);
    setErrorMessage('');
    setStatusNotice('');
    changeMobileNumber();
    setTimeout(() => {
      mobileInputRef.current?.focus();
    }, 0);
  };

  const applyDigitsToOtp = (startIndex: number, rawDigits: string) => {
    const cleanDigits = sanitizeOtpDigits(rawDigits);
    if (cleanDigits.length === 0) {
      return;
    }

    // When pasting or autofilling a full 6-digit code into any box, fill all 6 slots cleanly.
    const targetStart = cleanDigits.length === 6 ? 0 : startIndex;
    const next = [...otpDigits] as EmptySixTuple;
    let lastFilled = targetStart;

    for (let i = 0; i < cleanDigits.length && targetStart + i < 6; i += 1) {
      next[targetStart + i] = cleanDigits[i];
      lastFilled = targetStart + i;
    }

    setOtpDigits(next);
    if (errorMessage) {
      setErrorMessage('');
    }

    const nextFocusIndex = lastFilled < 5 ? lastFilled + 1 : 5;
    focusOtpBox(cleanDigits.length > 1 ? lastFilled : nextFocusIndex);
  };

  const handleOtpDigitChange = (index: number, rawValue: string) => {
    const cleanDigits = rawValue.replace(/\D/g, '');
    if (cleanDigits.length === 0) {
      const next = [...otpDigits] as EmptySixTuple;
      next[index] = '';
      setOtpDigits(next);
      if (errorMessage) {
        setErrorMessage('');
      }
      return;
    }

    applyDigitsToOtp(index, cleanDigits);
  };

  const handleOtpKeyDown = (
    index: number,
    e: React.KeyboardEvent<HTMLInputElement>
  ) => {
    if (e.key === 'Backspace') {
      if (otpDigits[index]) {
        e.preventDefault();
        const next = [...otpDigits] as EmptySixTuple;
        next[index] = '';
        setOtpDigits(next);
      } else if (index > 0) {
        e.preventDefault();
        const next = [...otpDigits] as EmptySixTuple;
        next[index - 1] = '';
        setOtpDigits(next);
        focusOtpBox(index - 1);
      }
    } else if (e.key === 'ArrowLeft' && index > 0) {
      e.preventDefault();
      focusOtpBox(index - 1);
    } else if (e.key === 'ArrowRight' && index < 5) {
      e.preventDefault();
      focusOtpBox(index + 1);
    }
  };

  const handleOtpPaste = (
    index: number,
    e: React.ClipboardEvent<HTMLInputElement>
  ) => {
    e.preventDefault();
    const pasted = e.clipboardData.getData('text');
    const cleanDigits = sanitizeOtpDigits(pasted);
    if (cleanDigits.length === 0) {
      setErrorMessage('OTP must contain numeric digits (0–9) only.');
      return;
    }
    applyDigitsToOtp(index, cleanDigits);
  };

  const handleVerifyOtp = async (e: React.FormEvent) => {
    e.preventDefault();
    if (submitLockRef.current || isControlsDisabled) {
      return;
    }

    if (!isOtpComplete) {
      setErrorMessage('Please enter the complete 6-digit numeric OTP.');
      return;
    }

    submitLockRef.current = true;
    setActiveAction('verify');
    setErrorMessage('');
    setStatusNotice('');

    try {
      const result = await verifyOtp(otpCode);
      if (result.status === 'profile_completion_required') {
        navigate('/profile/complete-profile', { replace: true });
      } else {
        navigate('/profile', { replace: true });
      }
    } catch (err) {
      setErrorMessage(
        extractErrorMessage(
          err,
          'OTP verification failed. Please check the code and try again.'
        )
      );
    } finally {
      submitLockRef.current = false;
      setActiveAction(null);
    }
  };

  const handleResendOtp = async () => {
    if (submitLockRef.current || isControlsDisabled) {
      return;
    }

    submitLockRef.current = true;
    setActiveAction('resend');
    setErrorMessage('');
    setStatusNotice('');

    try {
      const result = await resendOtp();
      setOtpDigits(INITIAL_OTP_DIGITS);
      setStatusNotice(
        `A new OTP has been sent to ${formatIndianMobileWithCode(
          result.mobileNumber
        )}`
      );
      setTimeout(() => {
        focusOtpBox(0);
      }, 0);
    } catch (err) {
      setErrorMessage(
        extractErrorMessage(
          err,
          'Unable to resend OTP right now. Please try again.'
        )
      );
    } finally {
      submitLockRef.current = false;
      setActiveAction(null);
    }
  };

  return (
    <div className="min-h-screen bg-gray-50 py-12 pb-24 md:pb-12">
      <div className="max-w-md mx-auto px-4 sm:px-6">
        <button
          type="button"
          onClick={() => navigate('/profile')}
          className="inline-flex items-center text-sm font-medium text-gray-600 hover:text-primary-600 mb-6 transition-colors"
        >
          <ArrowLeft className="w-4 h-4 mr-1.5" />
          Back to Profile
        </button>

        <div className="bg-white rounded-3xl shadow-sm p-6 sm:p-8 border border-gray-100">
          <div className="flex flex-col items-center text-center mb-6">
            <div className="w-16 h-16 bg-primary-100 rounded-full flex items-center justify-center text-primary-600 mb-4">
              {isOtpSectionVisible ? (
                <ShieldCheck className="w-8 h-8" />
              ) : (
                <Phone className="w-7 h-7" />
              )}
            </div>
            <h1 className="text-2xl sm:text-3xl font-extrabold text-gray-900">
              Login
            </h1>
            <p className="text-sm text-gray-500 mt-1.5">
              {isOtpSectionVisible
                ? 'Enter the 6-digit OTP to verify your mobile number'
                : 'Sign in with your mobile number to continue'}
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

          {statusNotice && !errorMessage && (
            <div
              role="status"
              className="mb-5 p-3.5 bg-green-50 border border-green-200 text-green-700 rounded-xl flex items-start text-sm"
            >
              <CheckCircle2 className="w-5 h-5 mr-2.5 shrink-0 text-green-600 mt-0.5" />
              <span className="font-medium">{statusNotice}</span>
            </div>
          )}

          {!isOtpSectionVisible ? (
            <form onSubmit={handleSendOtp} noValidate className="space-y-5">
              <div>
                <label
                  htmlFor="customer-mobile-input"
                  className="block text-sm font-medium text-gray-700 mb-1.5"
                >
                  Mobile Number
                </label>
                <div
                  className={`flex items-stretch rounded-xl border bg-white overflow-hidden transition ${
                    showInlineMobileError
                      ? 'border-red-400 focus-within:ring-2 focus-within:ring-red-500 focus-within:border-red-500'
                      : 'border-gray-300 focus-within:ring-2 focus-within:ring-primary-500 focus-within:border-primary-500'
                  }`}
                >
                  <span
                    aria-label="Country code +91"
                    className="inline-flex items-center px-3.5 sm:px-4 bg-gray-50 text-gray-700 font-bold border-r border-gray-200 select-none text-sm sm:text-base"
                  >
                    +91
                  </span>
                  <input
                    ref={mobileInputRef}
                    id="customer-mobile-input"
                    name="mobile"
                    type="tel"
                    inputMode="numeric"
                    autoComplete="tel-national"
                    maxLength={10}
                    value={currentMobile}
                    onChange={handleMobileInputChange}
                    onPaste={handleMobilePaste}
                    onBlur={() => setMobileTouched(true)}
                    disabled={isControlsDisabled}
                    placeholder="Enter 10-digit mobile number"
                    aria-invalid={showInlineMobileError ? 'true' : 'false'}
                    className="w-full p-3 text-gray-900 placeholder-gray-400 focus:outline-none disabled:bg-gray-50 disabled:text-gray-500 text-base tracking-wide"
                  />
                </div>

                {nonNumericHint && (
                  <p className="mt-1.5 text-xs font-medium text-amber-700">
                    Only numeric digits (0–9) are accepted.
                  </p>
                )}

                {showInlineMobileError && (
                  <p className="mt-1.5 text-xs font-medium text-red-600">
                    {mobileValidationError}
                  </p>
                )}
              </div>

              <button
                type="submit"
                disabled={!isMobileValid || isControlsDisabled}
                className="w-full py-3.5 px-6 bg-primary-600 text-white rounded-xl font-bold hover:bg-primary-700 transition shadow-md disabled:opacity-50 disabled:cursor-not-allowed"
              >
                {activeAction === 'send' ? 'Sending OTP...' : 'Send OTP'}
              </button>
            </form>
          ) : (
            <form onSubmit={handleVerifyOtp} noValidate className="space-y-6">
              {/* Preserved mobile number summary + Change option */}
              <div className="flex items-center justify-between p-3.5 bg-gray-50 border border-gray-200 rounded-xl">
                <div>
                  <p className="text-xs text-gray-500 font-medium">
                    Mobile Number
                  </p>
                  <p className="text-sm sm:text-base font-bold text-gray-900">
                    {formatIndianMobileWithCode(currentMobile)}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={handleChangeMobileNumber}
                  disabled={isControlsDisabled}
                  className="text-sm font-semibold text-primary-600 hover:text-primary-700 px-3 py-1.5 rounded-lg hover:bg-primary-50 transition disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  Change
                </button>
              </div>

              {/* 6-digit numeric OTP input */}
              <div>
                <label
                  htmlFor="otp-digit-0"
                  className="block text-sm font-medium text-gray-700 mb-2"
                >
                  Enter 6-digit OTP
                </label>
                <div className="grid grid-cols-6 gap-2 sm:gap-2.5">
                  {otpDigits.map((digit, index) => (
                    <input
                      key={index}
                      ref={(el) => {
                        otpRefs.current[index] = el;
                      }}
                      id={`otp-digit-${index}`}
                      type="text"
                      inputMode="numeric"
                      pattern="[0-9]*"
                      autoComplete={index === 0 ? 'one-time-code' : 'off'}
                      maxLength={6}
                      aria-label={`OTP digit ${index + 1} of 6`}
                      value={digit}
                      onChange={(e) =>
                        handleOtpDigitChange(index, e.target.value)
                      }
                      onKeyDown={(e) => handleOtpKeyDown(index, e)}
                      onPaste={(e) => handleOtpPaste(index, e)}
                      disabled={isControlsDisabled}
                      className="w-full h-12 sm:h-13 text-center text-lg sm:text-xl font-bold text-gray-900 border border-gray-300 rounded-xl focus:outline-none focus:ring-2 focus:ring-primary-500 focus:border-primary-500 disabled:bg-gray-50 disabled:text-gray-400 transition"
                    />
                  ))}
                </div>

                {IS_DEV_MODE && (
                  <p className="mt-2.5 text-xs text-gray-500 text-center">
                    Development demo OTP: <span className="font-bold text-gray-700">123456</span>
                  </p>
                )}
              </div>

              <button
                type="submit"
                disabled={!isOtpComplete || isControlsDisabled}
                className="w-full py-3.5 px-6 bg-primary-600 text-white rounded-xl font-bold hover:bg-primary-700 transition shadow-md disabled:opacity-50 disabled:cursor-not-allowed"
              >
                {activeAction === 'verify' ? 'Verifying OTP...' : 'Verify OTP'}
              </button>

              <div className="text-center pt-1">
                <button
                  type="button"
                  onClick={handleResendOtp}
                  disabled={isControlsDisabled}
                  className="inline-flex items-center text-sm font-semibold text-primary-600 hover:text-primary-700 transition disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  <RefreshCw
                    className={`w-4 h-4 mr-1.5 ${
                      activeAction === 'resend' ? 'animate-spin' : ''
                    }`}
                  />
                  {activeAction === 'resend' ? 'Resending OTP...' : 'Resend OTP'}
                </button>
              </div>
            </form>
          )}
        </div>
      </div>
    </div>
  );
};

export default CustomerLoginPage;
