import { getApiBaseUrl, type FoodTypeApi } from './adminApi';

export type FoodTypeUi = 'VEG' | 'NONVEG' | 'EGG';

export interface PublicMenuFoodItem {
  id: string;
  name: string;
  food_type: FoodTypeApi;
  price: string;
  description: string | null;
  image_url: string | null;
}

export interface PublicMenuCategory {
  id: string;
  name: string;
  display_order: number;
  food_count: number;
  items: PublicMenuFoodItem[];
}

export interface PublicMenuResponse {
  categories: PublicMenuCategory[];
}

export class PublicApiError extends Error {
  readonly status: number;
  readonly detail: string;
  readonly isNetworkError: boolean;

  constructor(
    status: number,
    detail: string,
    isNetworkError: boolean = false
  ) {
    super(detail);
    this.name = 'PublicApiError';
    this.status = status;
    this.detail = detail;
    this.isNetworkError = isNetworkError;
  }
}

export function mapApiFoodTypeToUi(foodType: FoodTypeApi): FoodTypeUi {
  switch (foodType) {
    case 'non_veg':
      return 'NONVEG';
    case 'egg':
      return 'EGG';
    case 'veg':
    default:
      return 'VEG';
  }
}

export function mapUiFoodTypeToApi(foodType: FoodTypeUi): FoodTypeApi {
  switch (foodType) {
    case 'NONVEG':
      return 'non_veg';
    case 'EGG':
      return 'egg';
    case 'VEG':
    default:
      return 'veg';
  }
}

/**
 * Format a numeric or decimal-string INR price consistently (e.g. "104.00" -> "₹104.00").
 */
export function formatInrPrice(price: string | number): string {
  const num = typeof price === 'number' ? price : Number.parseFloat(price);
  if (!Number.isFinite(num)) {
    return '₹0.00';
  }
  return `₹${num.toFixed(2)}`;
}

/**
 * Fetch the public customer menu (categories + active food items) without auth.
 */
export async function getPublicMenu(
  signal?: AbortSignal
): Promise<PublicMenuResponse> {
  const url = `${getApiBaseUrl()}/api/v1/menu`;

  let response: Response;
  try {
    response = await fetch(url, {
      method: 'GET',
      headers: { Accept: 'application/json' },
      signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      throw err;
    }
    throw new PublicApiError(
      0,
      'Unable to reach the menu server. Please check your connection and try again.',
      true
    );
  }

  if (!response.ok) {
    let detail = response.statusText || 'Failed to load menu.';
    try {
      const contentType = response.headers.get('content-type') || '';
      if (contentType.includes('application/json')) {
        const data: unknown = await response.json();
        if (
          typeof data === 'object' &&
          data !== null &&
          'detail' in data &&
          typeof (data as { detail: unknown }).detail === 'string'
        ) {
          detail = (data as { detail: string }).detail;
        }
      }
    } catch {
      // Fall back to default error message.
    }
    throw new PublicApiError(response.status, detail, false);
  }

  return (await response.json()) as PublicMenuResponse;
}
