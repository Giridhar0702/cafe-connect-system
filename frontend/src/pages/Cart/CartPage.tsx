import React, { useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useStore } from '../../store/StoreContext';
import { useCustomerAuth } from '../../store/customerAuthStore.ts';
import { buildCustomerAuthPath } from '../../utils/customerAuthNavigation.ts';
import { Plus, Minus, Trash2, ArrowRight, AlertTriangle, AlertCircle, UtensilsCrossed } from 'lucide-react';

const Cart: React.FC = () => {
  const {
    cart,
    updateCartQuantity,
    removeFromCart,
    clearCart,
    incompatibleCartItemIds,
    removeIncompatibleCartItems,
  } = useStore();
  const { verifySession } = useCustomerAuth();
  const navigate = useNavigate();
  const [isCheckingAuth, setIsCheckingAuth] = useState(false);
  const [checkoutError, setCheckoutError] = useState('');
  const checkoutLockRef = useRef(false);
  const incompatibleSet = new Set(incompatibleCartItemIds);
  const hasIncompatibleItems = incompatibleCartItemIds.length > 0;

  const handleProceedToCheckout = async () => {
    if (
      cart.length === 0 ||
      hasIncompatibleItems ||
      isCheckingAuth ||
      checkoutLockRef.current
    ) {
      return;
    }

    checkoutLockRef.current = true;
    setIsCheckingAuth(true);
    setCheckoutError('');

    try {
      const result = await verifySession();
      if (result.status === 'authenticated') {
        navigate('/checkout');
        return;
      }
      if (result.status === 'profile_incomplete') {
        navigate(
          buildCustomerAuthPath('/profile/complete-profile', '/checkout')
        );
        return;
      }
      if (result.status === 'unauthenticated') {
        navigate(buildCustomerAuthPath('/profile/login', '/checkout'));
        return;
      }
      setCheckoutError(
        result.error ??
          'Unable to verify your session right now. Please try again.'
      );
    } finally {
      checkoutLockRef.current = false;
      setIsCheckingAuth(false);
    }
  };

  const subtotal = cart.reduce((acc, item) => acc + (item.price * item.quantity), 0);
  const delivery = subtotal > 0 ? 30 : 0;
  const cgst = subtotal * 0.025; // 2.5% CGST
  const sgst = subtotal * 0.025; // 2.5% SGST
  const exactTotal = subtotal + delivery + cgst + sgst;
  const total = Math.ceil(exactTotal); // Round to greater integer

  if (cart.length === 0) {
    return (
      <div className="min-h-[70vh] flex flex-col items-center justify-center bg-gray-50 px-4">
        <div className="w-32 h-32 bg-gray-200 rounded-full flex items-center justify-center mb-6">
          <span className="text-6xl">🛒</span>
        </div>
        <h2 className="text-3xl font-bold text-gray-900 mb-4">Your cart is empty</h2>
        <p className="text-gray-500 mb-8 text-center max-w-md">Looks like you haven't added anything to your cart yet. Go ahead and explore our delicious menu.</p>
        <button 
          onClick={() => navigate('/menu')}
          className="px-8 py-3 bg-primary-600 text-white font-semibold rounded-full hover:bg-primary-700 transition shadow-lg hover:shadow-primary-500/30"
        >
          Browse Menu
        </button>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-gray-50 py-12">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
        <h1 className="text-3xl font-bold text-gray-900 mb-8">MY CART</h1>

        {hasIncompatibleItems && (
          <div className="mb-6 p-4 bg-amber-50 border border-amber-200 text-amber-800 rounded-2xl flex flex-col sm:flex-row sm:items-center justify-between gap-3 text-sm">
            <div className="flex items-start gap-2.5">
              <AlertTriangle className="w-5 h-5 text-amber-600 shrink-0 mt-0.5" />
              <span>
                <strong>Action required:</strong> {incompatibleCartItemIds.length}{' '}
                {incompatibleCartItemIds.length === 1 ? 'item is' : 'items are'} no longer available on the current menu. Please remove them before proceeding to checkout.
              </span>
            </div>
            <button
              type="button"
              onClick={removeIncompatibleCartItems}
              className="px-4 py-2 bg-amber-600 hover:bg-amber-700 text-white rounded-xl font-bold text-xs whitespace-nowrap transition"
            >
              Remove unavailable items
            </button>
          </div>
        )}
        
        <div className="flex flex-col lg:flex-row gap-12">
          {/* Cart Items */}
          <div className="lg:w-2/3">
            <div className="bg-white rounded-2xl shadow-sm overflow-hidden">
              <div className="p-6 border-b border-gray-100 flex justify-between items-center bg-gray-50/50">
                <h2 className="text-lg font-semibold text-gray-800">Items ({cart.length})</h2>
                <button 
                  onClick={clearCart}
                  className="text-sm text-red-500 hover:text-red-700 font-medium flex items-center"
                >
                  <Trash2 className="w-4 h-4 mr-1" /> Clear Cart
                </button>
              </div>
              <ul className="divide-y divide-gray-100">
                {cart.map(item => {
                  const isIncompatible = incompatibleSet.has(item.id);
                  return (
                  <li key={item.id} className={`p-6 flex flex-col sm:flex-row items-center gap-6 ${isIncompatible ? 'bg-amber-50/40' : ''}`}>
                    {item.imageUrl ? (
                      <img src={item.imageUrl} alt={item.name} className="w-24 h-24 object-cover rounded-xl shadow-sm" />
                    ) : (
                      <div className="w-24 h-24 bg-gray-100 rounded-xl shadow-sm flex items-center justify-center text-gray-400 shrink-0">
                        <UtensilsCrossed className="w-8 h-8" />
                      </div>
                    )}
                    
                    <div className="flex-1 text-center sm:text-left">
                      <h3 className="text-lg font-bold text-gray-900 mb-1">{item.name}</h3>
                      <p className="text-primary-600 font-semibold mb-4 sm:mb-0">₹{item.price.toFixed(2)}</p>
                      {isIncompatible && (
                        <p className="text-xs font-semibold text-amber-700 mt-1">
                          Unavailable or outdated item — remove to continue
                        </p>
                      )}
                    </div>
                    
                    <div className="flex items-center gap-6">
                      <div className="flex items-center bg-gray-100 rounded-lg border border-gray-200">
                        <button 
                          onClick={() => updateCartQuantity(item.id, item.quantity - 1)}
                          className="p-2 text-gray-600 hover:bg-gray-200 rounded-l-lg transition"
                        >
                          <Minus className="w-4 h-4" />
                        </button>
                        <span className="w-10 text-center font-semibold text-gray-900">{item.quantity}</span>
                        <button 
                          disabled={isIncompatible}
                          onClick={() => updateCartQuantity(item.id, item.quantity + 1)}
                          className="p-2 text-gray-600 hover:bg-gray-200 rounded-r-lg transition disabled:opacity-40 disabled:cursor-not-allowed"
                        >
                          <Plus className="w-4 h-4" />
                        </button>
                      </div>
                      <div className="text-right min-w-[80px]">
                        <p className="font-bold text-gray-900">₹{(item.price * item.quantity).toFixed(2)}</p>
                      </div>
                      <button 
                        onClick={() => removeFromCart(item.id)}
                        className="text-gray-400 hover:text-red-500 transition p-2"
                      >
                        <Trash2 className="w-5 h-5" />
                      </button>
                    </div>
                  </li>
                  );
                })}
              </ul>
            </div>
          </div>

          {/* Order Summary */}
          <div className="lg:w-1/3">
            <div className="bg-white rounded-2xl shadow-sm p-6 sticky top-24">
              <h2 className="text-xl font-bold text-gray-900 mb-6 pb-4 border-b border-gray-100">Order Summary</h2>
              
              <div className="space-y-4 text-gray-600 mb-6">
                <div className="flex justify-between">
                  <span>Subtotal</span>
                  <span className="font-medium text-gray-900">₹{subtotal.toFixed(2)}</span>
                </div>
                <div className="flex justify-between">
                  <span>Delivery</span>
                  <span className="font-medium text-gray-900">₹{delivery.toFixed(2)}</span>
                </div>
                <div className="flex justify-between">
                  <span>CGST (2.5%)</span>
                  <span className="font-medium text-gray-900">₹{cgst.toFixed(2)}</span>
                </div>
                <div className="flex justify-between">
                  <span>SGST (2.5%)</span>
                  <span className="font-medium text-gray-900">₹{sgst.toFixed(2)}</span>
                </div>
                {exactTotal !== total && (
                  <div className="flex justify-between text-sm text-gray-400">
                    <span>Rounding</span>
                    <span>+₹{(total - exactTotal).toFixed(2)}</span>
                  </div>
                )}
                <div className="border-t border-dashed border-gray-200 pt-4 mt-4">
                  <div className="flex justify-between items-center">
                    <span className="text-lg font-bold text-gray-900">TOTAL</span>
                    <span className="text-2xl font-bold text-primary-600">₹{total.toFixed(2)}</span>
                  </div>
                </div>
              </div>

              {checkoutError && (
                <div
                  role="alert"
                  className="mb-4 p-3.5 bg-red-50 border border-red-200 text-red-700 rounded-xl flex items-start text-sm"
                >
                  <AlertCircle className="w-5 h-5 mr-2.5 shrink-0 text-red-600 mt-0.5" />
                  <span className="font-medium">{checkoutError}</span>
                </div>
              )}

              <button 
                disabled={hasIncompatibleItems || isCheckingAuth}
                onClick={() => {
                  void handleProceedToCheckout();
                }}
                className="w-full py-4 bg-primary-600 text-white rounded-xl font-bold text-lg hover:bg-primary-700 transition shadow-lg hover:shadow-primary-500/30 flex items-center justify-center group disabled:opacity-50 disabled:cursor-not-allowed"
              >
                {isCheckingAuth ? (
                  'Checking session...'
                ) : (
                  <>
                    Proceed to Checkout
                    <ArrowRight className="w-5 h-5 ml-2 group-hover:translate-x-1 transition-transform" />
                  </>
                )}
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};

export default Cart;
