import React, { useState, useMemo, useEffect, useCallback } from 'react';
import {
  AlertCircle,
  AlertTriangle,
  ChevronDown,
  ChevronUp,
  Edit2,
  FolderTree,
  GripVertical,
  Layers,
  Plus,
  Trash2,
  UtensilsCrossed,
  X,
} from 'lucide-react';
import {
  AdminApiError,
  createAdminCategory,
  deleteAdminCategory,
  getAdminCategories,
  reorderAdminCategories,
  updateAdminCategory,
  type AdminCategory,
} from '../../api/adminApi';
import { useStore } from '../../store/StoreContext';

function mapCategoryError(err: unknown, fallback: string): string {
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
        return 'Category service is temporarily unavailable. Please try again later.';
      default:
        return err.detail || fallback;
    }
  }

  return fallback;
}

function sortByDisplayOrder(list: AdminCategory[]): AdminCategory[] {
  return [...list].sort((a, b) => {
    if (a.display_order !== b.display_order) {
      return a.display_order - b.display_order;
    }
    if (a.created_at !== b.created_at) {
      return a.created_at.localeCompare(b.created_at);
    }
    return a.id.localeCompare(b.id);
  });
}

const CategoriesManagement: React.FC = () => {
  const { adminSearchQuery } = useStore();

  const [categories, setCategories] = useState<AdminCategory[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [actionError, setActionError] = useState('');

  const [categoryName, setCategoryName] = useState('');
  const [editingId, setEditingId] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  const [deleteId, setDeleteId] = useState<string | null>(null);
  const [isDeleting, setIsDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState('');

  const [isReordering, setIsReordering] = useState(false);
  const [draggedId, setDraggedId] = useState<string | null>(null);
  const [dragOverId, setDragOverId] = useState<string | null>(null);

  const isSearching = Boolean(
    adminSearchQuery && adminSearchQuery.trim().length > 0
  );

  const fetchCategories = useCallback(async (signal?: AbortSignal) => {
    try {
      const data = await getAdminCategories(signal);
      setCategories(sortByDisplayOrder(data.categories));
      setLoadError('');
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') {
        return;
      }
      setLoadError(
        mapCategoryError(err, 'Failed to load categories from the server.')
      );
    } finally {
      if (!signal?.aborted) {
        setIsLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void fetchCategories(controller.signal);
    return () => {
      controller.abort();
    };
  }, [fetchCategories]);

  const handleRetryLoad = () => {
    setIsLoading(true);
    setLoadError('');
    setActionError('');
    void fetchCategories();
  };

  // Filter categories for display while preserving database display_order
  const filteredCategories = useMemo(() => {
    const sorted = sortByDisplayOrder(categories);
    if (adminSearchQuery && adminSearchQuery.trim().length > 0) {
      const q = adminSearchQuery.trim().toLowerCase();
      return sorted.filter(c => c.name.toLowerCase().includes(q));
    }
    return sorted;
  }, [categories, adminSearchQuery]);

  const persistReorder = async (reorderedList: AdminCategory[]) => {
    if (isReordering || isSearching) return;

    const previousCategories = categories;
    const optimistic = reorderedList.map((item, idx) => ({
      ...item,
      display_order: idx + 1,
    }));

    setActionError('');
    setCategories(optimistic);
    setIsReordering(true);

    try {
      const data = await reorderAdminCategories(
        reorderedList.map(item => item.id)
      );
      setCategories(sortByDisplayOrder(data.categories));
    } catch (err) {
      setCategories(previousCategories);
      setActionError(
        mapCategoryError(
          err,
          'Failed to save category order. Changes have been reverted.'
        )
      );
      // Re-sync with backend to ensure UI matches database state after failure
      void fetchCategories();
    } finally {
      setIsReordering(false);
    }
  };

  const handleMove = (catId: string, direction: 'up' | 'down') => {
    if (isReordering || isSearching) return;
    const sorted = sortByDisplayOrder(categories);
    const index = sorted.findIndex(c => c.id === catId);
    if (index === -1) return;
    const targetIndex = direction === 'up' ? index - 1 : index + 1;
    if (targetIndex < 0 || targetIndex >= sorted.length) return;

    const reordered = [...sorted];
    const [movedItem] = reordered.splice(index, 1);
    reordered.splice(targetIndex, 0, movedItem);

    void persistReorder(reordered);
  };

  const handleDragStart = (e: React.DragEvent, id: string) => {
    if (isSearching || isReordering) return;
    setDraggedId(id);
    e.dataTransfer.effectAllowed = 'move';
    e.dataTransfer.setData('text/plain', id);
  };

  const handleDragOver = (e: React.DragEvent, id: string) => {
    if (isSearching || isReordering) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = 'move';
    if (dragOverId !== id) {
      setDragOverId(id);
    }
  };

  const handleDrop = (e: React.DragEvent, targetId: string) => {
    if (isSearching || isReordering) return;
    e.preventDefault();
    if (!draggedId || draggedId === targetId) {
      setDraggedId(null);
      setDragOverId(null);
      return;
    }

    const sorted = sortByDisplayOrder(categories);
    const fromIndex = sorted.findIndex(c => c.id === draggedId);
    const toIndex = sorted.findIndex(c => c.id === targetId);

    setDraggedId(null);
    setDragOverId(null);

    if (fromIndex !== -1 && toIndex !== -1) {
      const reordered = [...sorted];
      const [movedItem] = reordered.splice(fromIndex, 1);
      reordered.splice(toIndex, 0, movedItem);
      void persistReorder(reordered);
    }
  };

  const handleDragEnd = () => {
    setDraggedId(null);
    setDragOverId(null);
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (isSubmitting) return;

    const trimmedName = categoryName.trim();
    if (!trimmedName) {
      setActionError('Category name must not be empty.');
      return;
    }

    setActionError('');
    setIsSubmitting(true);

    try {
      if (editingId) {
        await updateAdminCategory(editingId, trimmedName);
        setEditingId(null);
      } else {
        await createAdminCategory(trimmedName);
      }

      setCategoryName('');
      await fetchCategories();
    } catch (err) {
      setActionError(
        mapCategoryError(
          err,
          editingId
            ? 'Failed to update category.'
            : 'Failed to create category.'
        )
      );
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleEdit = (cat: AdminCategory) => {
    setActionError('');
    setEditingId(cat.id);
    setCategoryName(cat.name);
    window.scrollTo({ top: 0, behavior: 'smooth' });
  };

  const handleCancelEdit = () => {
    setEditingId(null);
    setCategoryName('');
    setActionError('');
  };

  const handleOpenDeleteModal = (catId: string) => {
    setDeleteError('');
    setDeleteId(catId);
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
      await deleteAdminCategory(deleteId);
      const deletedId = deleteId;
      setDeleteId(null);
      if (editingId === deletedId) {
        handleCancelEdit();
      }
      await fetchCategories();
    } catch (err) {
      const message = mapCategoryError(
        err,
        'Failed to delete category.'
      );
      setDeleteError(message);
    } finally {
      setIsDeleting(false);
    }
  };

  const categoryToDelete = useMemo(() => {
    return categories.find(c => c.id === deleteId);
  }, [categories, deleteId]);

  return (
    <div className="space-y-6">
      {/* Top Header & Metrics */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-gray-800 flex items-center gap-2">
            <Layers className="w-6 h-6 text-primary-600" />
            Category Management
          </h1>
          <p className="text-sm text-gray-500 mt-1">
            Manage food menu categories, and drag rows or use arrows to arrange their order.
          </p>
        </div>

        <div className="flex items-center gap-3">
          <div className="bg-white border border-gray-100 rounded-xl px-4 py-2 shadow-sm text-sm">
            <span className="text-gray-500 font-medium">Total: </span>
            <span className="font-bold text-gray-900">{categories.length}</span>
          </div>
        </div>
      </div>

      {/* Add / Edit Form Card */}
      <div className="bg-white p-6 rounded-2xl shadow-sm border border-gray-100">
        <div className="flex items-center justify-between mb-4 pb-3 border-b border-gray-100">
          <h2 className="text-lg font-bold text-gray-800 flex items-center gap-2">
            {editingId ? (
              <>
                <Edit2 className="w-5 h-5 text-blue-600" />
                Edit Category: <span className="text-primary-600">{categoryName}</span>
              </>
            ) : (
              <>
                <Plus className="w-5 h-5 text-primary-600" />
                Add New Category
              </>
            )}
          </h2>
          {editingId && (
            <button
              type="button"
              disabled={isSubmitting}
              onClick={handleCancelEdit}
              className="text-xs text-gray-500 hover:text-gray-700 underline font-medium disabled:opacity-50"
            >
              Cancel Edit
            </button>
          )}
        </div>

        {actionError && (
          <div className="mb-4 p-3.5 bg-red-50 border border-red-200 text-red-700 rounded-xl flex items-center justify-between text-sm">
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

        <form onSubmit={e => void handleSave(e)} className="flex flex-col sm:flex-row sm:items-end gap-4">
          {/* Category Name */}
          <div className="flex-1">
            <label className="block text-sm font-medium text-gray-700 mb-1">
              Category Name <span className="text-red-500">*</span>
            </label>
            <input
              type="text"
              required
              maxLength={100}
              disabled={isSubmitting}
              value={categoryName}
              onChange={e => setCategoryName(e.target.value)}
              placeholder="e.g. Starters, Briyanis, Hot Beverages"
              className="w-full border border-gray-300 p-2.5 rounded-xl focus:ring-2 focus:ring-primary-500 focus:border-primary-500 text-sm disabled:opacity-60"
            />
          </div>

          {/* Submit button */}
          <div className="flex items-center justify-end gap-2 h-11">
            {editingId && (
              <button
                type="button"
                disabled={isSubmitting}
                onClick={handleCancelEdit}
                className="px-4 py-2.5 rounded-xl text-sm font-medium text-gray-600 hover:bg-gray-100 transition disabled:opacity-50"
              >
                Cancel
              </button>
            )}
            <button
              type="submit"
              disabled={isSubmitting}
              className="bg-primary-600 hover:bg-primary-700 text-white px-5 py-2.5 rounded-xl text-sm font-bold shadow-sm transition flex items-center gap-1.5 whitespace-nowrap disabled:opacity-60 disabled:cursor-not-allowed"
            >
              {editingId ? (
                <>
                  <Edit2 className="w-4 h-4" />
                  {isSubmitting ? 'Updating...' : 'Update Category'}
                </>
              ) : (
                <>
                  <Plus className="w-4 h-4" />
                  {isSubmitting ? 'Adding...' : 'Add Category'}
                </>
              )}
            </button>
          </div>
        </form>
      </div>

      {/* Categories Table Card */}
      <div className="bg-white rounded-2xl shadow-sm border border-gray-100 overflow-hidden">
        {isSearching && (
          <div className="px-6 py-2.5 bg-amber-50 border-b border-amber-100 text-xs text-amber-800 flex items-center justify-between">
            <span>Filtering categories by &ldquo;{adminSearchQuery}&rdquo;. Clear search to rearrange all categories.</span>
          </div>
        )}
        <div className="overflow-x-auto">
          <table className="w-full text-left min-w-[650px]">
            <thead className="bg-gray-50 border-b border-gray-100">
              <tr>
                <th className="p-4 font-semibold text-gray-600 text-xs uppercase tracking-wider w-28">
                  Order
                </th>
                <th className="p-4 font-semibold text-gray-600 text-xs uppercase tracking-wider">
                  Category Name
                </th>
                <th className="p-4 font-semibold text-gray-600 text-xs uppercase tracking-wider">
                  Food Dishes
                </th>
                <th className="p-4 font-semibold text-gray-600 text-xs uppercase tracking-wider text-right">
                  Actions
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-50">
              {isLoading ? (
                <tr>
                  <td colSpan={4} className="p-8 text-center text-gray-500 text-sm">
                    Loading categories...
                  </td>
                </tr>
              ) : loadError ? (
                <tr>
                  <td colSpan={4} className="p-8 text-center">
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
              ) : filteredCategories.length === 0 ? (
                <tr>
                  <td colSpan={4} className="p-8 text-center text-gray-500">
                    <FolderTree className="w-10 h-10 mx-auto text-gray-300 mb-2" />
                    No categories found. Create a category above.
                  </td>
                </tr>
              ) : (
                filteredCategories.map((cat, index) => {
                  const itemCount = cat.food_count;
                  const isEditing = editingId === cat.id;
                  const isFirst = index === 0;
                  const isLast = index === filteredCategories.length - 1;
                  const isBeingDragged = draggedId === cat.id;
                  const isDragTarget = dragOverId === cat.id && draggedId !== cat.id;
                  const reorderDisabled = isSearching || isReordering;

                  return (
                    <tr
                      key={cat.id}
                      draggable={!reorderDisabled}
                      onDragStart={e => handleDragStart(e, cat.id)}
                      onDragOver={e => handleDragOver(e, cat.id)}
                      onDrop={e => handleDrop(e, cat.id)}
                      onDragEnd={handleDragEnd}
                      className={`transition-colors duration-150 ${
                        isEditing ? 'bg-primary-50/40' : 'hover:bg-gray-50/70'
                      } ${
                        isBeingDragged ? 'opacity-40 bg-gray-100' : ''
                      } ${
                        isDragTarget ? 'border-t-2 border-primary-500 bg-primary-50/30' : ''
                      }`}
                    >
                      {/* Order / Reorder controls */}
                      <td className="p-4">
                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            disabled={reorderDisabled}
                            className={`p-1 text-gray-400 hover:text-gray-700 hover:bg-gray-100 rounded transition ${
                              reorderDisabled ? 'cursor-not-allowed opacity-30' : 'cursor-grab active:cursor-grabbing'
                            }`}
                            title={
                              isSearching
                                ? 'Clear search to drag'
                                : isReordering
                                ? 'Saving order...'
                                : 'Drag to reorder'
                            }
                          >
                            <GripVertical className="w-4 h-4" />
                          </button>

                          <span className="w-6 h-6 rounded-md bg-gray-100 text-gray-700 font-bold text-xs flex items-center justify-center shrink-0">
                            {cat.display_order}
                          </span>

                          <div className="flex flex-col gap-0.5">
                            <button
                              type="button"
                              disabled={reorderDisabled || isFirst}
                              onClick={() => handleMove(cat.id, 'up')}
                              className="p-0.5 rounded text-gray-500 hover:text-primary-600 hover:bg-primary-50 disabled:opacity-25 disabled:pointer-events-none transition"
                              title="Move Up"
                            >
                              <ChevronUp className="w-3.5 h-3.5" />
                            </button>
                            <button
                              type="button"
                              disabled={reorderDisabled || isLast}
                              onClick={() => handleMove(cat.id, 'down')}
                              className="p-0.5 rounded text-gray-500 hover:text-primary-600 hover:bg-primary-50 disabled:opacity-25 disabled:pointer-events-none transition"
                              title="Move Down"
                            >
                              <ChevronDown className="w-3.5 h-3.5" />
                            </button>
                          </div>
                        </div>
                      </td>

                      {/* Name */}
                      <td className="p-4">
                        <div className="font-bold text-gray-900 text-sm">{cat.name}</div>
                      </td>

                      {/* Food Count Badge */}
                      <td className="p-4">
                        <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium bg-amber-50 text-amber-800 border border-amber-200">
                          <UtensilsCrossed className="w-3.5 h-3.5 text-amber-600" />
                          {itemCount} {itemCount === 1 ? 'item' : 'items'}
                        </span>
                      </td>

                      {/* Actions */}
                      <td className="p-4 text-right">
                        <div className="flex items-center justify-end gap-2">
                          <button
                            type="button"
                            onClick={() => handleEdit(cat)}
                            className="p-1.5 text-blue-600 hover:bg-blue-50 rounded-lg transition"
                            title="Edit Category"
                          >
                            <Edit2 className="w-4 h-4" />
                          </button>
                          <button
                            type="button"
                            onClick={() => handleOpenDeleteModal(cat.id)}
                            className="p-1.5 text-red-600 hover:bg-red-50 rounded-lg transition"
                            title="Delete Category"
                          >
                            <Trash2 className="w-4 h-4" />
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
      </div>

      {/* Delete Confirmation Modal */}
      {deleteId && categoryToDelete && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 backdrop-blur-sm p-4">
          <div className="bg-white rounded-2xl p-6 max-w-md w-full shadow-2xl animate-in fade-in zoom-in-95 duration-200">
            <div className="flex items-start gap-3">
              <div className="p-3 bg-red-100 text-red-600 rounded-xl shrink-0">
                <AlertTriangle className="w-6 h-6" />
              </div>
              <div>
                <h3 className="text-lg font-bold text-gray-900">
                  Delete Category: {categoryToDelete.name}?
                </h3>
                <p className="text-sm text-gray-600 mt-1">
                  Are you sure you want to remove this category from the database?
                </p>

                {categoryToDelete.food_count > 0 && (
                  <div className="mt-3 p-3 bg-amber-50 border border-amber-200 rounded-xl text-xs text-amber-800 flex items-center gap-2">
                    <AlertTriangle className="w-4 h-4 text-amber-600 shrink-0" />
                    <span>
                      <strong>Warning:</strong> {categoryToDelete.food_count} food{' '}
                      {categoryToDelete.food_count === 1 ? 'item is' : 'items are'} currently assigned to this category. Categories with assigned dishes cannot be deleted.
                    </span>
                  </div>
                )}

                {deleteError && (
                  <div className="mt-3 p-3 bg-red-50 border border-red-200 rounded-xl text-xs text-red-700 flex items-center gap-2">
                    <AlertCircle className="w-4 h-4 text-red-600 shrink-0" />
                    <span className="font-medium">{deleteError}</span>
                  </div>
                )}
              </div>
            </div>

            <div className="mt-6 flex justify-end gap-3">
              <button
                type="button"
                disabled={isDeleting}
                onClick={handleCloseDeleteModal}
                className="px-4 py-2 text-sm text-gray-600 hover:bg-gray-100 rounded-xl font-medium transition disabled:opacity-50"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={isDeleting}
                onClick={() => void confirmDelete()}
                className="px-4 py-2 text-sm bg-red-600 hover:bg-red-700 text-white rounded-xl font-bold transition shadow-sm disabled:opacity-60 disabled:cursor-not-allowed"
              >
                {isDeleting ? 'Deleting...' : 'Delete Category'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

export default CategoriesManagement;
