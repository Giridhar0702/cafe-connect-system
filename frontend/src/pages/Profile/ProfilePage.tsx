import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  AlertCircle,
  CheckCircle2,
  LogIn,
  LogOut,
  Package,
  User,
} from 'lucide-react';
import { CustomerAuthError } from '../../api/customerAuthApi.ts';
import { initialOrders } from '../../mocks/mockData.ts';
import { useCustomerAuth } from '../../store/customerAuthStore.ts';
import { useStore } from '../../store/StoreContext.tsx';
import type { CartItem } from '../../types/index.ts';
import {
  MAX_CUSTOMER_NAME_LENGTH,
  formatIndianMobileWithCode,
  getCustomerNameValidationError,
  tryNormalizeIndianMobile,
} from '../../utils/customerAuthValidation.ts';

const HARDCODED_MOCK_ORDER_IDS = new Set(initialOrders.map((order) => order.id));

const Profile: React.FC = () => {
  const navigate = useNavigate();
  const { orders } = useStore();
  const {
    isAuthenticated,
    customer,
    isBusy,
    beginLogin,
    updateCustomerName,
    logout,
  } = useCustomerAuth();

  const [activeTab, setActiveTab] = useState<'Personal' | 'Orders'>('Personal');
  const [isEditing, setIsEditing] = useState<boolean>(false);
  const [draftName, setDraftName] = useState<string>('');
  const [editError, setEditError] = useState<string>('');

  const handleGoToLogin = () => {
    beginLogin();
    navigate('/profile/login');
  };

  // Guest profile view: hide all profile info, hardcoded customer details, and tabs;
  // display only the Login button in the main profile content area without auto-redirecting.
  if (!isAuthenticated || !customer) {
    return (
      <div className="min-h-screen bg-gray-50 py-12 pb-24 md:pb-12">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8">
          <div className="bg-white rounded-3xl shadow-sm p-8 border border-gray-100 min-h-[420px] flex items-center justify-center">
            <button
              type="button"
              onClick={handleGoToLogin}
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

  const formattedMobile = formatIndianMobileWithCode(customer.mobileNumber);

  // Filter out hardcoded mock orders and orders belonging to any other customer.
  const customerCreatedAtMs = Date.parse(customer.createdAt);
  const customerOrders = orders.filter((order) => {
    if (HARDCODED_MOCK_ORDER_IDS.has(order.id)) {
      return false;
    }
    if (tryNormalizeIndianMobile(order.phone) !== customer.normalizedMobile) {
      return false;
    }
    const orderDateMs = Date.parse(order.date);
    if (
      Number.isFinite(customerCreatedAtMs) &&
      Number.isFinite(orderDateMs) &&
      orderDateMs < customerCreatedAtMs
    ) {
      return false;
    }
    return true;
  });

  const handleToggleEdit = () => {
    if (isBusy) return;
    if (isEditing) {
      setIsEditing(false);
      setDraftName(customer.fullName);
      setEditError('');
    } else {
      setDraftName(customer.fullName);
      setEditError('');
      setIsEditing(true);
    }
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (isBusy) return;

    const validationError = getCustomerNameValidationError(draftName);
    if (validationError !== null) {
      setEditError(
        draftName.length > 0 && draftName.trim().length === 0
          ? 'Full name cannot be empty or whitespace only.'
          : validationError
      );
      return;
    }

    setEditError('');
    try {
      await updateCustomerName(draftName);
      setIsEditing(false);
    } catch (err) {
      if (err instanceof CustomerAuthError) {
        setEditError(err.message);
      } else {
        setEditError('Unable to update profile right now. Please try again.');
      }
    }
  };

  const handleLogout = async () => {
    if (isBusy) return;
    setIsEditing(false);
    setEditError('');
    setActiveTab('Personal');
    await logout();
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
                  {customer.fullName}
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
                      onClick={handleLogout}
                      disabled={isBusy}
                      className="w-full flex items-center p-3 rounded-xl transition font-medium text-red-600 hover:bg-red-50 disabled:opacity-50"
                    >
                      <LogOut className="w-5 h-5 mr-3" /> Logout
                    </button>
                  </div>
                </div>
              </div>
            </div>
          </div>

          {/* Main Content */}
          <div className="md:w-3/4">
            <div className="bg-white rounded-3xl shadow-sm p-8 border border-gray-100 min-h-[500px]">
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

                  <form onSubmit={handleSave} noValidate className="space-y-6 max-w-lg">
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
                        value={isEditing ? draftName : customer.fullName}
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
                        <span className="inline-flex items-center text-xs font-semibold text-green-700 bg-green-50 px-2 py-0.5 rounded-full border border-green-200">
                          <CheckCircle2 className="w-3.5 h-3.5 mr-1" />
                          Verified
                        </span>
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
                        {isBusy ? 'Saving...' : 'Save Changes'}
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
                  {customerOrders.length === 0 ? (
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
                  ) : (
                    <div className="space-y-4">
                      {customerOrders.map((order) => (
                        <div
                          key={order.id}
                          className="border border-gray-200 rounded-2xl p-5 hover:shadow-md transition-shadow bg-white"
                        >
                          <div className="flex justify-between items-start mb-4 border-b border-gray-100 pb-4">
                            <div>
                              <p className="font-bold text-gray-900 text-lg">
                                Order #{order.id}
                              </p>
                              <p className="text-sm text-gray-500">
                                {new Date(order.date).toLocaleString()}
                              </p>
                            </div>
                            <div className="text-right flex flex-col items-end">
                              <p className="font-extrabold text-primary-600 text-lg">
                                ₹{order.total}
                              </p>
                              <span
                                className={`mt-1 text-xs font-bold px-3 py-1 rounded-full ${
                                  order.status === 'Delivered'
                                    ? 'bg-green-100 text-green-700'
                                    : 'bg-blue-100 text-blue-700'
                                }`}
                              >
                                {order.status}
                              </span>
                            </div>
                          </div>

                          <div className="mb-4">
                            <p className="text-sm font-medium text-gray-700 mb-2">
                              Items Ordered:
                            </p>
                            <ul className="text-sm text-gray-600 space-y-1 list-disc list-inside">
                              {order.items.map(
                                (item: CartItem, index: number) => (
                                  <li key={`${item.id}-${index}`}>
                                    {item.quantity} × {item.name}
                                  </li>
                                )
                              )}
                            </ul>
                          </div>

                          <div className="flex justify-end pt-2">
                            <button
                              type="button"
                              onClick={() => navigate(`/orders/${order.id}`)}
                              className="px-5 py-2 border border-primary-500 text-primary-600 font-semibold rounded-lg hover:bg-primary-50 transition-colors"
                            >
                              Track Order
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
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
