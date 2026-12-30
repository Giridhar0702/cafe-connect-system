import React, { useState, useEffect, useCallback } from 'react';
import { Link } from 'react-router-dom';
import { AlertCircle, Edit2, Layers, Plus, Trash2, X } from 'lucide-react';
import {
  AdminApiError,
  deleteAdminFoodItem,
  getAdminFoodItems,
  updateAdminFoodItemAvailability,
  type AdminFoodItem,
} from '../../api/adminApi';
import { formatInrPrice } from '../../api/publicApi';
import { useStore } from '../../store/StoreContext';

function mapFoodError(err: unknown, fallback: string): string {
  if (err instanceof AdminApiError) {
    if (err.isNetworkError) {
      return 'Unable to reach the server. Please check that the backend is running and try again.';
    }
    switch (err.status) {
      case 400:
      case 404:
      case 409:
      case 422:
        return err.detail || fallback;
      case 401:
        return 'Your administrator session has expired. Please sign in again.';
      case 403:
        return 'Request was blocked by security checks. Please refresh the page and try again.';
      case 503:
        return 'Menu service is temporarily unavailable. Please try again later.';
      default:
        return err.detail || fallback;
    }
  }
  return fallback;
}

const FoodManagement: React.FC = () => {
  const { adminSearchQuery } = useStore();

  const [foods, setFoods] = useState<AdminFoodItem[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [actionError, setActionError] = useState('');

  const [togglingIds, setTogglingIds] = useState<Record<string, boolean>>({});
  const [deleteId, setDeleteId] = useState<string | null>(null);
  const [isDeleting, setIsDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState('');

  const fetchFoods = useCallback(async (signal?: AbortSignal) => {
    try {
      const data = await getAdminFoodItems(signal);
      setFoods(data.items);
      setLoadError('');
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') {
        return;
      }
      setLoadError(
        mapFoodError(err, 'Failed to load food items from the server.')
      );
    } finally {
      if (!signal?.aborted) {
        setIsLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const loadInitial = async () => {
      await fetchFoods(controller.signal);
    };
    void loadInitial();
    return () => {
      controller.abort();
    };
  }, [fetchFoods]);

  const handleRetryLoad = () => {
    setIsLoading(true);
    setLoadError('');
    setActionError('');
    void fetchFoods();
  };

  const filteredFoods = foods.filter(food => {
    if (!adminSearchQuery || !adminSearchQuery.trim()) return true;
    const q = adminSearchQuery.trim().toLowerCase();
    return (
      food.name.toLowerCase().includes(q) ||
      food.category_name.toLowerCase().includes(q)
    );
  });

  const handleToggleAvailability = async (food: AdminFoodItem) => {
    if (togglingIds[food.id]) return;

    const nextIsActive = !food.is_active;
    setActionError('');
    setTogglingIds(prev => ({ ...prev, [food.id]: true }));
    setFoods(prev =>
      prev.map(item =>
        item.id === food.id ? { ...item, is_active: nextIsActive } : item
      )
    );

    try {
      const updated = await updateAdminFoodItemAvailability(
        food.id,
        nextIsActive
      );
      setFoods(prev =>
        prev.map(item => (item.id === updated.id ? updated : item))
      );
    } catch (err) {
      // Revert optimistic toggle if backend update failed
      setFoods(prev =>
        prev.map(item =>
          item.id === food.id ? { ...item, is_active: food.is_active } : item
        )
      );
      setActionError(
        mapFoodError(err, 'Failed to update food item availability.')
      );
    } finally {
      setTogglingIds(prev => {
        const next = { ...prev };
        delete next[food.id];
        return next;
      });
    }
  };

  const handleDelete = (id: string) => {
    setDeleteError('');
    setDeleteId(id);
  };

  const handleCloseDeleteModal = () => {
    if (isDeleting) return;
    setDeleteId(null);
    setDeleteError('');
  };

  const confirmDelete = async () => {
    if (!deleteId || isDeleting) return;

    setDeleteError('');
    setActionError('');
    setIsDeleting(true);

    try {
      await deleteAdminFoodItem(deleteId);
      setDeleteId(null);
      await fetchFoods();
    } catch (err) {
      setDeleteError(
        mapFoodError(err, 'Failed to delete food item.')
      );
    } finally {
      setIsDeleting(false);
    }
  };

  const foodToDelete = foods.find(item => item.id === deleteId);

  return (
    <div className="space-y-6">
      <div className="flex justify-between items-center">
        <h1 className="text-2xl font-bold text-gray-800">Food Management</h1>
        <div className="flex items-center gap-3">
          <Link
            to="/admin/categories"
            className="border border-gray-200 bg-white hover:bg-gray-50 text-gray-700 px-4 py-2 rounded-xl text-sm font-semibold flex items-center gap-2 transition shadow-sm"
          >
            <Layers className="w-4 h-4 text-primary-600" />
            Manage Categories
          </Link>
          <Link
            to="/admin/foods/add"
            className="bg-primary-600 hover:bg-primary-700 text-white px-4 py-2 rounded-xl text-sm font-semibold flex items-center gap-1.5 transition shadow-sm"
          >
            <Plus className="w-4 h-4" />
            Add Food
          </Link>
        </div>
      </div>

      {actionError && (
        <div className="p-3.5 bg-red-50 border border-red-200 text-red-700 rounded-xl flex items-center justify-between text-sm">
          <div className="flex items-center gap-2">
            <AlertCircle className="w-4 h-4 shrink-0 text-red-600" />
            <span className="font-medium">{actionError}</span>
          </div>
          <button
            type="button"
            onClick={() => setActionError('')}
            className="text-red-500 hover:text-red-700 p-1"
            aria-label="Dismiss error"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      <div className="bg-white rounded-2xl shadow-sm border border-gray-100 overflow-x-auto">
        <table className="w-full text-left min-w-[700px]">
          <thead className="bg-gray-50 border-b border-gray-100">
            <tr>
              <th className="p-4 font-medium text-gray-600">Name</th>
              <th className="p-4 font-medium text-gray-600">Category</th>
              <th className="p-4 font-medium text-gray-600">Price</th>
              <th className="p-4 font-medium text-gray-600">Status</th>
              <th className="p-4 font-medium text-gray-600">Actions</th>
            </tr>
          </thead>
          <tbody>
            {isLoading ? (
              <tr>
                <td colSpan={5} className="p-8 text-center text-gray-500 text-sm">
                  Loading food items...
                </td>
              </tr>
            ) : loadError ? (
              <tr>
                <td colSpan={5} className="p-8 text-center">
                  <div className="flex flex-col items-center gap-3 text-gray-600">
                    <AlertCircle className="w-8 h-8 text-red-500" />
                    <p className="text-sm font-medium text-red-700">{loadError}</p>
                    <button
                      type="button"
                      onClick={handleRetryLoad}
                      className="px-4 py-2 text-sm bg-primary-600 hover:bg-primary-700 text-white rounded-xl font-bold shadow-sm transition"
                    >
                      Retry
                    </button>
                  </div>
                </td>
              </tr>
            ) : filteredFoods.length === 0 ? (
              <tr>
                <td colSpan={5} className="p-8 text-center text-gray-500 text-sm">
                  No food items found. Add a food item to get started.
                </td>
              </tr>
            ) : (
              filteredFoods.map(food => {
                const isToggling = Boolean(togglingIds[food.id]);
                return (
                  <tr key={food.id} className="border-b border-gray-50 last:border-0">
                    <td className="p-4 font-medium text-gray-900">{food.name}</td>
                    <td className="p-4">{food.category_name}</td>
                    <td className="p-4 font-medium">{formatInrPrice(food.price)}</td>

                    <td className="p-4">
                      <div className="flex items-center space-x-3">
                        <button
                          type="button"
                          disabled={isToggling}
                          onClick={() => void handleToggleAvailability(food)}
                          className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none focus:ring-2 focus:ring-primary-600 focus:ring-offset-2 disabled:opacity-60 disabled:cursor-not-allowed ${food.is_active ? 'bg-green-500' : 'bg-gray-300'}`}
                        >
                          <span className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow ring-0 transition duration-200 ease-in-out ${food.is_active ? 'translate-x-5' : 'translate-x-0'}`} />
                        </button>
                        <span className={`text-sm font-medium ${food.is_active ? 'text-green-600' : 'text-gray-500'}`}>
                          {food.is_active ? 'Available' : 'Unavailable'}
                        </span>
                      </div>
                    </td>
                    <td className="p-4">
                      <div className="flex space-x-3">
                        <Link to={`/admin/foods/${food.id}/edit`} className="text-blue-600 hover:text-blue-800 transition" title="Edit">
                          <Edit2 className="w-5 h-5" />
                        </Link>
                        <button onClick={() => handleDelete(food.id)} className="text-red-600 hover:text-red-800 transition" title="Delete">
                          <Trash2 className="w-5 h-5" />
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>

      {deleteId && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black bg-opacity-50 backdrop-blur-sm p-4">
          <div className="bg-white rounded-2xl p-6 max-w-sm w-full shadow-2xl transform transition-all animate-in fade-in zoom-in duration-200">
            <h3 className="text-xl font-bold text-gray-900 mb-2 flex items-center">
              <Trash2 className="w-6 h-6 text-red-500 mr-2" />
              Delete Food Item
            </h3>
            <p className="text-gray-600 mb-4">
              Are you sure you want to delete{' '}
              <strong>{foodToDelete?.name || 'this food item'}</strong>? This action cannot be undone.
            </p>
            {deleteError && (
              <div className="mb-4 p-3 bg-red-50 border border-red-200 rounded-xl text-xs text-red-700 flex items-start gap-2">
                <AlertCircle className="w-4 h-4 text-red-600 shrink-0 mt-0.5" />
                <span className="font-medium">{deleteError}</span>
              </div>
            )}
            <div className="flex justify-end space-x-3">
              <button
                type="button"
                disabled={isDeleting}
                onClick={handleCloseDeleteModal}
                className="px-4 py-2 text-gray-600 hover:bg-gray-100 rounded-xl font-medium transition disabled:opacity-50"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={isDeleting}
                onClick={() => void confirmDelete()}
                className="px-4 py-2 bg-red-600 text-white rounded-xl hover:bg-red-700 font-bold transition shadow-sm disabled:opacity-60 disabled:cursor-not-allowed"
              >
                {isDeleting ? 'Deleting...' : 'Delete'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

export default FoodManagement;
