import { useQuery } from "@tanstack/react-query";
import { apiRequest } from "../../api/client";
import type { Category, Page, Product } from "../../api/types";

export interface ProductsData {
  items: Product[];
  total: number;
}

export const PRODUCTS_QUERY_KEY = ["products", "all"] as const;
export const CATEGORIES_QUERY_KEY = ["categories"] as const;

const PAGE_LIMIT = 100;

/**
 * 按 offset/limit 分页拉取全部产品资料（分页循环，服务端 total 为准）。
 * 页面上所有搜索/筛选/排序都在已加载数据上完成，不影响写操作使用的稳定 ID。
 */
async function fetchAllProducts(): Promise<ProductsData> {
  const items: Product[] = [];
  let offset = 0;
  let total = 0;
  for (;;) {
    const page = await apiRequest<Page<Product>>(`/api/v1/products?offset=${offset}&limit=${PAGE_LIMIT}`);
    total = page.total;
    items.push(...page.items);
    offset += page.items.length;
    if (page.items.length === 0 || offset >= total) break;
  }
  return { items, total };
}

export function useProducts(enabled: boolean) {
  return useQuery({
    queryKey: PRODUCTS_QUERY_KEY,
    queryFn: fetchAllProducts,
    enabled,
    staleTime: 15_000,
  });
}

export function useCategories(enabled: boolean) {
  return useQuery({
    queryKey: CATEGORIES_QUERY_KEY,
    queryFn: async () => (await apiRequest<{ items: Category[] }>("/api/v1/categories")).items,
    enabled,
    staleTime: 15_000,
  });
}
