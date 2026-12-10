/** 共享查询/操作 hooks：筛选候选、标签、视图设置、素材/素材组分页、作业轮询。 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { apiRequest, ApiError } from "./client";
import type {
  Asset,
  FilterOptions,
  HealthInfo,
  ImageSetSummary,
  Job,
  OperationCommit,
  OperationPreview,
  Scene,
  SettingsData,
  Tag,
  ViewConfig,
  ViewDefaults,
} from "./types";
import { mergedViewDefaults } from "../lib/viewDefaults";
import type { DashboardFilters } from "../lib/filters";

export const SETTINGS_KEY = ["settings"] as const;
export const TAGS_KEY = ["tags"] as const;
export const FILTERS_KEY = (query: string) => ["filters", query] as const;
export const ASSETS_KEY = (query: string) => ["assets", query] as const;
export const SETS_KEY = (query: string) => ["image-sets", query] as const;
export const JOB_KEY = (id: string) => ["job", id] as const;

function filterQuery(filters: DashboardFilters): string {
  const params = new URLSearchParams();
  if (filters.categoryId) params.set("category_id", filters.categoryId);
  if (filters.skuId) params.set("sku_id", filters.skuId);
  if (filters.asin) params.set("asin", filters.asin);
  return params.toString();
}

export function useFilterOptions(filters: DashboardFilters, enabled: boolean) {
  const query = filterQuery(filters);
  return useQuery({
    queryKey: FILTERS_KEY(query),
    queryFn: async () => {
      const suffix = query ? `?${query}` : "";
      return apiRequest<FilterOptions>(`/api/v1/filters${suffix}`);
    },
    enabled,
    staleTime: 15_000,
  });
}

export function useTags(enabled: boolean) {
  return useQuery({
    queryKey: TAGS_KEY,
    queryFn: async () => (await apiRequest<{ items: Tag[] }>("/api/v1/tags")).items,
    enabled,
    staleTime: 10_000,
  });
}

export function useSettings(enabled: boolean) {
  return useQuery({
    queryKey: SETTINGS_KEY,
    queryFn: () => apiRequest<SettingsData>("/api/v1/settings"),
    enabled,
    staleTime: 5_000,
  });
}

export function useViewDefaults(enabled: boolean): ViewDefaults {
  const settings = useSettings(enabled);
  return mergedViewDefaults(settings.data?.view_defaults);
}

export async function patchViewGroup(group: "normal" | "ap", config: ViewConfig): Promise<void> {
  await apiRequest("/api/v1/settings", {
    method: "PATCH",
    json: { key: `view_defaults.${group}`, value: config },
  });
}

export async function patchTheme(theme: "light" | "dark" | "system"): Promise<void> {
  await apiRequest("/api/v1/settings", { method: "PATCH", json: { key: "theme", value: theme } });
}

export function usePatchViewGroup() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ group, config }: { group: "normal" | "ap"; config: ViewConfig }) => patchViewGroup(group, config),
    onSuccess: () => void client.invalidateQueries({ queryKey: SETTINGS_KEY }),
  });
}

export function useTopHealth(enabled = true) {
  return useQuery({
    queryKey: ["health-top"],
    queryFn: () => apiRequest<HealthInfo>("/health"),
    enabled,
    refetchInterval: 30_000,
    staleTime: 10_000,
  });
}

export function useAssetsPage(query: string, enabled = true) {
  return useQuery({
    queryKey: ASSETS_KEY(query),
    queryFn: () => apiRequest<{ items: Asset[]; total: number; offset: number; limit: number }>(`/api/v1/assets?${query}`),
    enabled,
    staleTime: 3_000,
  });
}

export function useAssetDetail(assetId: string | null, enabled = true) {
  return useQuery({
    queryKey: ["asset-detail", assetId],
    queryFn: () => apiRequest<Asset>(`/api/v1/assets/${assetId}`),
    enabled: enabled && Boolean(assetId),
    staleTime: 3_000,
  });
}

export function useImageSetsPage(query: string, enabled = true) {
  return useQuery({
    queryKey: SETS_KEY(query),
    queryFn: () =>
      apiRequest<{ items: ImageSetSummary[]; total: number; offset: number; limit: number }>(
        `/api/v1/image-sets?${query}`,
      ),
    enabled,
    staleTime: 3_000,
  });
}

export function useImageSetDetail(setId: string | null, enabled = true) {
  return useQuery({
    queryKey: ["image-set-detail", setId],
    queryFn: () => apiRequest<import("./types").ImageSetDetail>(`/api/v1/image-sets/${setId}`),
    enabled: enabled && Boolean(setId),
    staleTime: 2_000,
  });
}

/** 预览任意域操作（写操作统一入口）。 */
export async function previewOperation(operation: string, payload: Record<string, unknown>): Promise<OperationPreview> {
  return apiRequest<OperationPreview>("/api/v1/operations/preview", {
    method: "POST",
    json: { operation, payload },
  });
}

const delay = (ms: number) => new Promise((resolve) => window.setTimeout(resolve, ms));

/** 提交计划；对「预览响应先返回、依赖 session 提交稍后落库」造成的短暂 PLAN_NOT_FOUND 做有限重试。 */
export async function commitOperation(planId: string): Promise<OperationCommit> {
  let lastError: unknown = null;
  for (let attempt = 0; attempt < 4; attempt += 1) {
    try {
      return await apiRequest<OperationCommit>(`/api/v1/operations/${planId}/commit`, {
        method: "POST",
        json: { confirm: true },
      });
    } catch (error) {
      lastError = error;
      if (error instanceof ApiError && error.code === "PLAN_NOT_FOUND" && attempt < 3) {
        await delay(150 + attempt * 150);
        continue;
      }
      throw error;
    }
  }
  throw lastError instanceof Error ? lastError : new Error("提交失败");
}

export function useJobPolling(jobId: string | null) {
  return useQuery({
    queryKey: JOB_KEY(jobId ?? ""),
    queryFn: () => apiRequest<Job>(`/api/v1/jobs/${jobId}`),
    enabled: Boolean(jobId),
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return status && ["succeeded", "failed", "partial", "interrupted"].includes(status) ? false : 800;
    },
  });
}

export async function createScene(skuId: string, name: string): Promise<Scene> {
  return apiRequest<Scene>("/api/v1/scenes", { method: "POST", json: { sku_id: skuId, name } });
}

export async function createImageSet(sceneId: string): Promise<ImageSetSummary> {
  return apiRequest<ImageSetSummary>("/api/v1/image-sets", { method: "POST", json: { scene_id: sceneId } });
}

export async function createTag(name: string): Promise<Tag> {
  return apiRequest<Tag>("/api/v1/tags", { method: "POST", json: { name } });
}

export async function uploadAssets(files: FileList | File[], initialStatus: string): Promise<{ items: { asset_id: string; file_name: string; thumbnail: { state: string } }[]; asset_ids: string[]; failed: { file_name: string; message: string }[] }> {
  const formData = new FormData();
  for (const file of Array.from(files)) formData.append("files", file);
  formData.append("initial_status", initialStatus);
  return apiRequest("/api/v1/assets/uploads", { method: "POST", formData });
}
