import React, { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import * as z from 'zod';
import { AlertCircle } from 'lucide-react';
import {
  AdminApiError,
  createAdminFoodItem,
  getAdminCategories,
  type AdminCategory,
} from '../../api/adminApi';
import { mapUiFoodTypeToApi } from '../../api/publicApi';

const PRICE_PATTERN = /^\d{1,8}(\.\d{1,2})?$/;

const isValidOptionalHttpUrl = (value: string): boolean => {
  const trimmed = value.trim();
  if (!trimmed) return true;
  if (trimmed.length > 2048 || /\s/.test(trimmed)) return false;
  try {
    const parsed = new URL(trimmed);
    return parsed.protocol === 'http:' || parsed.protocol === 'https:';
  } catch {
    return false;
  }
};

const foodSchema = z.object({
  name: z
    .string()
    .trim()
    .min(1, 'Food name is required')
    .max(200, 'Food name must be at most 200 characters'),
  categoryId: z.string().min(1, 'Category is required'),
  price: z
    .string()
    .trim()
    .min(1, 'Price is required')
    .refine(val => PRICE_PATTERN.test(val), {
      message: 'Price must be a non-negative number with up to 2 decimal places',
    }),
  description: z
    .string()
    .max(2000, 'Description must be at most 2000 characters')
    .optional(),
  imageUrl: z
    .string()
    .optional()
    .refine(val => isValidOptionalHttpUrl(val ?? ''), {
      message: 'Image URL must be a valid http:// or https:// URL',
    }),
  foodType: z.enum(['VEG', 'NONVEG', 'EGG'], {
    message: 'Food type is required',
  }),
});

type FoodFormValues = z.infer<typeof foodSchema>;

function mapErrorMessage(err: unknown, fallback: string): string {
  if (err instanceof AdminApiError) {
    if (err.isNetworkError) {
      return 'Unable to reach the server. Please check that the backend is running and try again.';
    }
    if (err.status === 503) {
      return 'Menu service is temporarily unavailable. Please try again later.';
    }
    if (err.status === 401) {
      return 'Your administrator session has expired. Please sign in again.';
    }
    if (err.status === 403) {
      return 'Request was blocked by security checks. Please refresh the page and try again.';
    }
    return err.detail || fallback;
  }
  return fallback;
}

const AddFood: React.FC = () => {
  const navigate = useNavigate();
  const [categories, setCategories] = useState<AdminCategory[]>([]);
  const [isLoadingCategories, setIsLoadingCategories] = useState(true);
  const [categoriesError, setCategoriesError] = useState('');
  const [submitError, setSubmitError] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);

  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<FoodFormValues>({
    resolver: zodResolver(foodSchema) as any,
    defaultValues: {
      name: '',
      categoryId: '',
      price: '',
      description: '',
      imageUrl: '',
    },
  });

  useEffect(() => {
    const controller = new AbortController();
    const loadCategories = async () => {
      try {
        const data = await getAdminCategories(controller.signal);
        setCategories(data.categories);
        setCategoriesError('');
      } catch (err) {
        if (err instanceof DOMException && err.name === 'AbortError') {
          return;
        }
        setCategoriesError(
          mapErrorMessage(err, 'Failed to load categories from the server.')
        );
      } finally {
        if (!controller.signal.aborted) {
          setIsLoadingCategories(false);
        }
      }
    };
    void loadCategories();
    return () => {
      controller.abort();
    };
  }, []);

  const onSubmit = async (data: FoodFormValues) => {
    if (isSubmitting) return;
    setSubmitError('');
    setIsSubmitting(true);

    const normalizedDescription = data.description?.trim() || null;
    const normalizedImageUrl = data.imageUrl?.trim() || null;

    try {
      await createAdminFoodItem({
        name: data.name.trim(),
        category_id: data.categoryId,
        food_type: mapUiFoodTypeToApi(data.foodType),
        price: Number(data.price).toFixed(2),
        description: normalizedDescription,
        image_url: normalizedImageUrl,
        is_active: true,
      });
      navigate('/admin/foods');
    } catch (err) {
      setSubmitError(mapErrorMessage(err, 'Failed to create food item.'));
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <div className="max-w-3xl mx-auto">
      <h1 className="text-3xl font-bold text-gray-900 mb-8">Add New Food</h1>

      <div className="bg-white rounded-3xl shadow-sm border border-gray-100 p-8">
        {categoriesError && (
          <div className="mb-6 p-4 bg-red-50 border border-red-200 text-red-700 rounded-xl flex items-center gap-2 text-sm">
            <AlertCircle className="w-5 h-5 shrink-0 text-red-600" />
            <span className="font-medium">{categoriesError}</span>
          </div>
        )}

        {submitError && (
          <div className="mb-6 p-4 bg-red-50 border border-red-200 text-red-700 rounded-xl flex items-center gap-2 text-sm">
            <AlertCircle className="w-5 h-5 shrink-0 text-red-600" />
            <span className="font-medium">{submitError}</span>
          </div>
        )}

        <form onSubmit={handleSubmit(onSubmit)} className="space-y-6">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
            <div className="md:col-span-2">
              <label className="block text-sm font-medium text-gray-700 mb-1">Food Name</label>
              <input
                {...register('name')}
                type="text"
                maxLength={200}
                disabled={isSubmitting}
                className="w-full p-3 border border-gray-300 rounded-xl focus:ring-primary-500 focus:border-primary-500 disabled:opacity-60"
              />
              {errors.name && <p className="mt-1 text-sm text-red-600">{errors.name.message}</p>}
            </div>

            <div>
              <label className="block text-sm font-medium text-gray-700 mb-1">Category</label>
              <select
                {...register('categoryId')}
                disabled={isLoadingCategories || isSubmitting}
                className="w-full p-3 border border-gray-300 rounded-xl focus:ring-primary-500 focus:border-primary-500 disabled:opacity-60"
              >
                <option value="">
                  {isLoadingCategories ? 'Loading categories...' : 'Select Category'}
                </option>
                {categories.map(cat => (
                  <option key={cat.id} value={cat.id}>{cat.name}</option>
                ))}
              </select>
              {errors.categoryId && <p className="mt-1 text-sm text-red-600">{errors.categoryId.message}</p>}
            </div>

            <div>
              <label className="block text-sm font-medium text-gray-700 mb-1">Food Type</label>
              <select
                {...register('foodType')}
                disabled={isSubmitting}
                className="w-full p-3 border border-gray-300 rounded-xl focus:ring-primary-500 focus:border-primary-500 disabled:opacity-60"
              >
                <option value="">Select Food Type</option>
                <option value="VEG">Vegetarian (Veg)</option>
                <option value="NONVEG">Non-Vegetarian (Non-Veg)</option>
                <option value="EGG">Egg</option>
              </select>
              {errors.foodType && <p className="mt-1 text-sm text-red-600">{errors.foodType.message}</p>}
            </div>

            <div>
              <label className="block text-sm font-medium text-gray-700 mb-1">Price (₹)</label>
              <input
                {...register('price')}
                type="number"
                step="0.01"
                min="0"
                disabled={isSubmitting}
                className="w-full p-3 border border-gray-300 rounded-xl focus:ring-primary-500 focus:border-primary-500 disabled:opacity-60"
              />
              {errors.price && <p className="mt-1 text-sm text-red-600">{errors.price.message}</p>}
            </div>

            <div className="md:col-span-2">
              <label className="block text-sm font-medium text-gray-700 mb-1">Description</label>
              <textarea
                {...register('description')}
                rows={3}
                maxLength={2000}
                disabled={isSubmitting}
                className="w-full p-3 border border-gray-300 rounded-xl focus:ring-primary-500 focus:border-primary-500 disabled:opacity-60"
              />
              {errors.description && <p className="mt-1 text-sm text-red-600">{errors.description.message}</p>}
            </div>

            <div className="md:col-span-2">
              <label className="block text-sm font-medium text-gray-700 mb-1">Food Image URL</label>
              <input
                {...register('imageUrl')}
                type="url"
                placeholder="https://..."
                disabled={isSubmitting}
                className="w-full p-3 border border-gray-300 rounded-xl focus:ring-primary-500 focus:border-primary-500 disabled:opacity-60"
              />
              {errors.imageUrl && <p className="mt-1 text-sm text-red-600">{errors.imageUrl.message}</p>}
            </div>
          </div>

          <div className="flex justify-end space-x-4 pt-4 border-t border-gray-100">
            <button
              type="submit"
              disabled={isSubmitting || isLoadingCategories || categories.length === 0}
              className="px-8 py-3 bg-primary-600 text-white font-bold rounded-xl hover:bg-primary-700 transition shadow-lg shadow-primary-500/30 disabled:opacity-60 disabled:cursor-not-allowed"
            >
              {isSubmitting ? 'Adding Food...' : 'Add Food'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
};

export default AddFood;
