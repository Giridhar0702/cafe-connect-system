import React, { useRef, useState } from 'react';
import { Navigate, useNavigate } from 'react-router-dom';
import {
  AlertCircle,
  CheckCircle2,
  LogIn,
  LogOut,
  Package,
  RefreshCw,
  User,
} from 'lucide-react';
import { CustomerApiError } from '../../api/customerAuthApi.ts';
import { useCustomerAuth } from '../../store/customerAuthStore.ts';
import {
  MAX_CUSTOMER_NAME_LENGTH,
  formatIndianMobileWithCode,
  getCustomerNameValidationError,
  normalizeCustomerName,
} from '../../utils/customerAuthValidation.ts';

function mapProfileErrorMessage(err: unknown, fallback: string): string {
  if (err instanceof CustomerApiError) {
    if (err.isNetworkError) {
      return 'Unable to reach the server. Please check your connection and try again.';
    }
    if (err.status === 401) {
      return 'Your session has expired. Please log in again.';
    }
    if (err.status === 403) {
      return 'Please complete your profile before making changes.';
    }
    if (err.status === 503) {
      return 'Authentication service is temporarily unavailable. Please try again.';
    }
    return err.detail || fallback;
  }
  return fallback;
}

const Profile: React.FC = () => {
  const navigate = useNavigate();
  const {
    status,
    customer,
    serviceError,
    refreshSession,
    updateProfile,
    logout,
  } = useCustomerAuth();

  const [activeTab, setActiveTab] = useState<'Personal' | 'Orders'>('Personal');
  const [isEditing, setIsEditing] = useState<boolean>(false);
  const [draftName, setDraftName] = useState<string>('');
  const [editError, setEditError] = useState<string>('');
  const [isSaving, setIsSaving] = useState<boolean>(false);
  const [isLoggingOut, setIsLoggingOut] = useState<boolean>(false);
  const [logoutError, setLogoutError] = useState<string>('');
  const submitLockRef = useRef<boolean>(false);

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
    return <Navigate to="/profile/complete-profile" replace />;
  }

  // Guest profile view: preserve exact layout displaying only the Login button.
  if (status !== 'authenticated' || !customer) {
    return (
      <div className="min-h-screen bg-gray-50 py-12 pb-24 md:pb-12">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8">
          <div className="bg-white rounded-3xl shadow-sm p-8 border border-gray-100 min-h-[420px] flex items-center justify-center">
            <button
              type="button"
              onClick={() => navigate('/profile/login')}
              className="inline-flex items-center justify-center px-8 py-3.5 bg-primary-600 text-white rounded-xl font-bold hover:bg-primary-700 transition shadow-md"
            >
              <LogIn className="w-5 h-5 mr-2" />
              Login
            </button>
          </div>
        </div>
      </div>
    );
  }

  const displayName = customer.full_name ?? '';
  const formattedMobile = formatIndianMobileWithCode(customer.mobile_number);
  const isBusy = isSaving || isLoggingOut;

  const handleToggleEdit = () => {
    if (isBusy) return;
    if (isEditing) {
      setIsEditing(false);
      setDraftName(displayName);
      setEditError('');
    } else {
      setDraftName(displayName);
      setEditError('');
      setIsEditing(true);
    }
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (submitLockRef.current || isBusy) return;

    const validationError = getCustomerNameValidationError(draftName);
    if (validationError !== null) {
      setEditError(
        draftName.length > 0 && draftName.trim().length === 0
          ? 'Full name cannot be empty or whitespace only.'
          : validationError
      );
      return;
    }

    submitLockRef.current = true;
    setIsSaving(true);
    setEditError('');

    try {
      await updateProfile(normalizeCustomerName(draftName));
      setIsEditing(false);
    } catch (err) {
      setEditError(
        mapProfileErrorMessage(
          err,
          'Unable to update profile right now. Please try again.'
        )
      );
    } finally {
      submitLockRef.current = false;
      setIsSaving(false);
    }
  };

  const handleLogout = async () => {
    if (submitLockRef.current || isBusy) return;
    submitLockRef.current = true;
    setIsLoggingOut(true);
    setLogoutError('');

    try {
      await logout();
      setIsEditing(false);
      setEditError('');
      setActiveTab('Personal');
    } catch (err) {
      setLogoutError(
        mapProfileErrorMessage(
          err,
          'Unable to log out right now. Please try again.'
        )
      );
    } finally {
      submitLockRef.current = false;
      setIsLoggingOut(false);
    }
  };

  return (
    <div className="min-h-screen bg-gray-50 py-12 pb-24 md:pb-12">
      <div className="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8">
        <h1 className="text-3xl font-extrabold text-gray-900 mb-8">
          My Profile
        </h1>

        <div className="flex flex-col md:flex-row gap-8">
          {/* Sidebar */}
          <div className="md:w-1/4">
            <div className="bg-white rounded-3xl shadow-sm p-6 border border-gray-100 mb-6">
              <div className="flex flex-col items-center">
                <div className="w-24 h-24 bg-primary-100 rounded-full flex items-center justify-center text-primary-600 mb-4">
                  <User className="w-10 h-10" />
                </div>
                <h2 className="text-xl font-bold text-gray-900 text-center break-words max-w-full">
                  {displayName}
                </h2>
                <p className="text-gray-500 text-sm mt-1 mb-6 font-medium">
                  {formattedMobile}
                </p>

                <div className="w-full space-y-2">
                  <button
                    type="button"
                    onClick={() => setActiveTab('Personal')}
                    className={`w-full flex items-center p-3 rounded-xl transition font-medium ${
                      activeTab === 'Personal'
                        ? 'bg-primary-50 text-primary-700'
                        : 'text-gray-600 hover:bg-gray-50'
                    }`}
                  >
                    <User className="w-5 h-5 mr-3" /> Personal Info
                  </button>
                  <button
                    type="button"
                    onClick={() => setActiveTab('Orders')}
                    className={`w-full flex items-center p-3 rounded-xl transition font-medium ${
                      activeTab === 'Orders'
                        ? 'bg-primary-50 text-primary-700'
                        : 'text-gray-600 hover:bg-gray-50'
                    }`}
                  >
                    <Package className="w-5 h-5 mr-3" /> Order History
                  </button>

                  <div className="pt-2 mt-2 border-t border-gray-100">
                    <button
                      type="button"
                      onClick={() => {
                        void handleLogout();
                      }}
                      disabled={isBusy}
                      className="w-full flex items-center p-3 rounded-xl transition font-medium text-red-600 hover:bg-red-50 disabled:opacity-50"
                    >
                      <LogOut className="w-5 h-5 mr-3" />{' '}
                      {isLoggingOut ? 'Logging out...' : 'Logout'}
                    </button>
                  </div>
                </div>
              </div>
            </div>
          </div>

          {/* Main Content */}
          <div className="md:w-3/4">
            <div className="bg-white rounded-3xl shadow-sm p-8 border border-gray-100 min-h-[500px]">
              {logoutError && (
                <div
                  role="alert"
                  className="mb-6 p-3.5 bg-red-50 border border-red-200 text-red-700 rounded-xl flex items-start text-sm"
                >
                  <AlertCircle className="w-5 h-5 mr-2.5 shrink-0 text-red-600 mt-0.5" />
                  <span className="font-medium">{logoutError}</span>
                </div>
              )}

              {activeTab === 'Personal' && (
                <div>
                  <div className="flex justify-between items-center mb-6">
                    <h2 className="text-2xl font-bold text-gray-900">
                      Personal Information
                    </h2>
                    <button
                      type="button"
                      onClick={handleToggleEdit}
                      disabled={isBusy}
                      className="px-4 py-2 bg-gray-100 text-gray-700 rounded-lg hover:bg-gray-200 font-medium transition disabled:opacity-50"
                    >
                      {isEditing ? 'Cancel' : 'Edit Profile'}
                    </button>
                  </div>

                  {editError && (
                    <div
                      role="alert"
                      className="mb-5 max-w-lg p-3.5 bg-red-50 border border-red-200 text-red-700 rounded-xl flex items-start text-sm"
                    >
                      <AlertCircle className="w-5 h-5 mr-2.5 shrink-0 text-red-600 mt-0.5" />
                      <span className="font-medium">{editError}</span>
                    </div>
                  )}

                  <form
                    onSubmit={handleSave}
                    noValidate
                    className="space-y-6 max-w-lg"
                  >
                    <div>
                      <label
                        htmlFor="profile-full-name"
                        className="block text-sm font-medium text-gray-700 mb-1"
                      >
                        Full Name
                      </label>
                      <input
                        id="profile-full-name"
                        type="text"
                        maxLength={MAX_CUSTOMER_NAME_LENGTH}
                        value={isEditing ? draftName : displayName}
                        onChange={(e) => {
                          setDraftName(e.target.value);
                          if (editError) {
                            setEditError('');
                          }
                        }}
                        disabled={!isEditing || isBusy}
                        className="w-full p-3 border border-gray-300 rounded-xl focus:outline-none focus:ring-2 focus:ring-primary-500 focus:border-primary-500 disabled:bg-gray-50 disabled:text-gray-500"
                      />
                    </div>
                    <div>
                      <div className="flex items-center justify-between mb-1">
                        <label
                          htmlFor="profile-mobile-number"
                          className="block text-sm font-medium text-gray-700"
                        >
                          Mobile Number
                        </label>
                        {customer.phone_verified && (
                          <span className="inline-flex items-center text-xs font-semibold text-green-700 bg-green-50 px-2 py-0.5 rounded-full border border-green-200">
                            <CheckCircle2 className="w-3.5 h-3.5 mr-1" />
                            Verified
                          </span>
                        )}
                      </div>
                      <input
                        id="profile-mobile-number"
                        type="tel"
                        value={formattedMobile}
                        readOnly
                        aria-readonly="true"
                        disabled
                        className="w-full p-3 border border-gray-300 rounded-xl bg-gray-50 text-gray-500 cursor-not-allowed"
                      />
                    </div>
                    {isEditing && (
                      <button
                        type="submit"
                        disabled={isBusy}
                        className="px-6 py-3 bg-primary-600 text-white rounded-xl font-bold hover:bg-primary-700 shadow-md transition disabled:opacity-50"
                      >
                        {isSaving ? 'Saving...' : 'Save Changes'}
                      </button>
                    )}
                  </form>
                </div>
              )}

              {activeTab === 'Orders' && (
                <div>
                  <h2 className="text-2xl font-bold text-gray-900 mb-6">
                    Order History
                  </h2>
                  <div className="text-center py-10 bg-gray-50 rounded-2xl border border-gray-100">
                    <Package className="w-12 h-12 text-gray-400 mx-auto mb-3" />
                    <p className="text-gray-500 font-medium">
                      You haven&apos;t placed any orders yet.
                    </p>
                    <button
                      type="button"
                      onClick={() => navigate('/menu')}
                      className="mt-4 px-6 py-2 bg-primary-600 text-white rounded-lg font-medium hover:bg-primary-700 transition"
                    >
                      Start Ordering
                    </button>
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};

export default Profile;
