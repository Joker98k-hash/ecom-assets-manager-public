import { useCallback, useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useVirtualizer } from "@tanstack/react-virtual";
import { useNavigate } from "react-router-dom";
import { apiRequest, errorMessage } from "../api/client";
import type { Asset, OperationCommit, Page } from "../api/types";
import {
  useAssetDetail,
  useAssetsPage,
  useFilterOptions,
  useTags,
  useViewDefaults,
} from "../api/hooks";
import { useAuth } from "../auth/AuthProvider";
import { useProducts } from "../features/products/useProducts";
import { AttachDialog } from "../features/workspace/AttachDialog";
import {
  buildAssetQuery,
  EMPTY_FILTERS,
  selectedSceneName,
  type DashboardFilters,
  type FilterUrlState,
} from "../lib/filters";
import { formatBytes, formatDimensions, formatTime, statusLabel } from "../lib/labels";
import { resolveColumnCount } from "../lib/viewDefaults";
import { FilterBar } from "./FilterBar";
import { Modal } from "./Modal";
import { QuickUpload } from "./QuickUpload";
import { OperationDialog } from "./OperationDialog";
import { useToast } from "./Toast";

type BatchMode = "add" | "remove";

const PAGE_LIMIT = 50;
/** 卡片正文（文件名/尺寸/标签）大致高度与行间距，用于虚拟化行高估算。 */
const CARD_BODY_HEIGHT = 96;
const CARD_GAP = 8;

interface AssetLibraryViewProps {
  title: string;
  kicker: string;
  description: string;
  /** 固定状态（未归类 / 参考图）；不传则显示状态筛选。 */
  lockedStatus?: "unclassified" | "reference";
  /** 显示「归类到 SKU/场景」按钮。 */
  allowClassify?: boolean;
  /** 显示「转为参考图 / 移出参考图」批量动作。 */
  referenceAction?: "set" | "unset";
  /** 提供时在页头显示「快速上传」：选图即入库，无需先登记 SKU/场景/素材组。 */
  quickUpload?: "unclassified" | "library" | "reference";
  quickUploadLabel?: string;
}

function useContainerWidth(ref: React.RefObject<HTMLDivElement | null>): number {
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    const observer = new ResizeObserver((entries) => {
      const entry = entries[0];
      if (entry) setWidth(entry.contentRect.width);
    });
    observer.observe(element);
    setWidth(element.clientWidth);
    return () => observer.disconnect();
  }, [ref]);
  return width;
}

function AssetCard({
  asset,
  selected,
  onToggle,
  onOpen,
}: {
  asset: Asset;
  selected: boolean;
  onToggle: (checked: boolean) => void;
  onOpen: () => void;
}) {
  const [src, setSrc] = useState(`/api/v1/assets/${asset.id}/thumbnail`);
  useEffect(() => {
    setSrc(asset.thumbnail_state === "ready" ? `/api/v1/assets/${asset.id}/thumbnail` : `/api/v1/assets/${asset.id}/file`);
  }, [asset.id, asset.thumbnail_state]);
  return (
    <div
      className={`asset-card${selected ? " selected" : ""}`}
      data-testid="asset-card"
      data-asset-id={asset.id}
      data-status={asset.status}
      onClick={onOpen}
    >
      <label className="asset-check" onClick={(event) => event.stopPropagation()}>
        <input type="checkbox" checked={selected} onChange={(event) => onToggle(event.target.checked)} data-testid="asset-check" />
      </label>
      <div className="asset-thumb">
        <img src={src} alt={asset.original_name} loading="lazy" onError={() => setSrc(`/api/v1/assets/${asset.id}/file`)} />
      </div>
      <div className="asset-card-body">
        <div className="asset-name" title={asset.original_name}>
          {asset.original_name}
        </div>
        <div className="asset-meta small muted">
          <span className="mono">{formatDimensions(asset.display_width, asset.display_height)}</span>
          <span className="tag">{statusLabel(asset.status)}</span>
          {asset.usage?.in_use ? <span className="tag blue">使用中</span> : null}
        </div>
        <div className="asset-tags">
          {asset.tags.slice(0, 3).map((tag) => (
            <span key={tag.id} className="tag green">
              {tag.name}
            </span>
          ))}
          {asset.tags.length > 3 ? <span className="tag">+{asset.tags.length - 3}</span> : null}
        </div>
      </div>
    </div>
  );
}

/** A07 全库/未归类/参考图共用素材网格：组合筛选、虚拟化、懒加载缩略图、批量选择与打标/状态。 */
export function AssetLibraryView({
  title,
  kicker,
  description,
  lockedStatus,
  allowClassify = false,
  referenceAction,
  quickUpload,
  quickUploadLabel,
}: AssetLibraryViewProps) {
  const { status: authStatus } = useAuth();
  const authenticated = authStatus === "authenticated";
  const toast = useToast();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const productsQuery = useProducts(authenticated);
  const products = productsQuery.data?.items ?? [];
  const viewDefaults = useViewDefaults(authenticated);
  const tagsQuery = useTags(authenticated);
  const tags = tagsQuery.data ?? [];

  const [filters, setFilters] = useState<DashboardFilters>(EMPTY_FILTERS);
  const [q, setQ] = useState("");
  const [type, setType] = useState("");
  const [status, setStatus] = useState(lockedStatus ?? "");
  const [tagIds, setTagIds] = useState<string[]>([]);
  const [tagMode, setTagMode] = useState<"any" | "all">("any");
  const [tagPanelOpen, setTagPanelOpen] = useState(false);
  const [offset, setOffset] = useState(0);
  const [selection, setSelection] = useState<Set<string>>(new Set());
  const [snapshotCount, setSnapshotCount] = useState<number | null>(null);
  const [detailId, setDetailId] = useState<string | null>(null);
  const [tagDialog, setTagDialog] = useState<BatchMode | null>(null);
  const [newTagName, setNewTagName] = useState("");
  const [tagChoice, setTagChoice] = useState<string[]>([]);
  const [statusDialog, setStatusDialog] = useState(false);
  const [targetStatus, setTargetStatus] = useState("library");
  const [classifyOpen, setClassifyOpen] = useState(false);
  const [pendingOp, setPendingOp] = useState<{
    operation: string;
    payload: Record<string, unknown>;
    title: string;
    sharedAsins?: string[];
  } | null>(null);
  const [trashError, setTrashError] = useState<string | null>(null);

  const scrollRef = useRef<HTMLDivElement | null>(null);
  const containerWidth = useContainerWidth(scrollRef);

  const filterOptions = useFilterOptions(filters, authenticated);
  // 全库素材页的品类/SKU 候选只保留「确实有素材」的记录（由 /filters/asset-skus 提供）
  const [assetProducts, setAssetProducts] = useState<
    { id: string; sku_code: string; product_name: string; category_id: string }[] | null
  >(null);
  useEffect(() => {
    let cancelled = false;
    apiRequest<{ items: { id: string; sku_code: string; product_name: string; category_id: string }[] }>(
      "/api/v1/filters/asset-skus",
    )
      .then((data) => {
        if (!cancelled) setAssetProducts(data.items);
      })
      .catch(() => {
        if (!cancelled) setAssetProducts(null);
      });
    return () => {
      cancelled = true;
    };
  }, []);
  const productsForFilter = assetProducts ?? products;
  const categoriesForFilter = assetProducts
    ? (filterOptions.data?.categories ?? [])
        .filter((category) => assetProducts.some((product) => product.category_id === category.id))
        .map((category) => ({
          ...category,
          product_count: assetProducts.filter((product) => product.category_id === category.id).length,
        }))
    : filterOptions.data?.categories ?? [];
  const state: FilterUrlState = { filters, q, type, status, tagIds, tagMode };
  const sceneName = selectedSceneName(filters, filterOptions.data?.scenes ?? []);
  const query = buildAssetQuery(state, { offset, limit: PAGE_LIMIT, sceneName });
  const assetsQuery = useAssetsPage(query, authenticated);
  const detailQuery = useAssetDetail(detailId);

  const items = assetsQuery.data?.items ?? [];
  const total = assetsQuery.data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_LIMIT));
  const columnCount = resolveColumnCount(viewDefaults.normal, containerWidth || 1100);
  const rowCount = Math.ceil(items.length / Math.max(1, columnCount));

  const rowVirtualizer = useVirtualizer({
    count: rowCount,
    getScrollElement: () => scrollRef.current,
    // 依据真实宽高比估算行高（图片按原始比例完整展示，不再固定 150px 裁切感）
    estimateSize: (index: number) => {
      const rowItems = items.slice(index * columnCount, index * columnCount + columnCount);
      const cellWidth = (containerWidth || 1100) / Math.max(1, columnCount);
      const thumbHeight = rowItems.reduce((tallest, item) => {
        const ratio = item.display_width > 0 ? item.display_height / item.display_width : 1;
        const height = Math.min(cellWidth * ratio, cellWidth * 1.6);
        return Math.max(tallest, height);
      }, 120);
      return Math.round(thumbHeight + CARD_BODY_HEIGHT + CARD_GAP);
    },
    overscan: 3,
  });

  const filterSignature = buildAssetQuery(state, { limit: 1, sceneName });

  useEffect(() => {
    setOffset(0);
    setSnapshotCount(null);
    setSelection((current) => {
      if (current.size > 0) toast.push("筛选条件已改变，已清空选择", "info");
      return new Set();
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filterSignature]);

  const updateFilters = (patch: Partial<DashboardFilters>) => setFilters((current) => ({ ...current, ...patch }));

  const toggleSelect = (assetId: string, checked: boolean) => {
    setSelection((current) => {
      const next = new Set(current);
      if (checked) next.add(assetId);
      else next.delete(assetId);
      return next;
    });
    setSnapshotCount(null);
  };

  const selectCurrentPage = () => {
    setSelection(new Set(items.map((asset) => asset.id)));
    setSnapshotCount(null);
  };

  const selectAllFiltered = async () => {
    try {
      const ids: string[] = [];
      let currentOffset = 0;
      for (;;) {
        const page = await apiRequest<Page<Asset>>(
          `/api/v1/assets?${buildAssetQuery(state, { offset: currentOffset, limit: 100, sceneName })}`,
        );
        ids.push(...page.items.map((asset) => asset.id));
        currentOffset += page.items.length;
        if (page.items.length === 0 || currentOffset >= page.total) break;
      }
      setSelection(new Set(ids));
      setSnapshotCount(ids.length);
      toast.push(`已选择当前筛选结果的 ${ids.length} 张素材（快照）`);
    } catch (error) {
      toast.push(`选择失败：${errorMessage(error)}`, "error");
    }
  };

  const invalidate = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: ["assets"] });
    void queryClient.invalidateQueries({ queryKey: ["asset-detail"] });
    void queryClient.invalidateQueries({ queryKey: ["tags"] });
    void queryClient.invalidateQueries({ queryKey: ["filters"] });
  }, [queryClient]);

  const handleCommitted = (commit: OperationCommit) => {
    toast.push(`操作已提交（${commit.operation}）`);
    setPendingOp(null);
    setTagDialog(null);
    setStatusDialog(false);
    setClassifyOpen(false);
    setSelection(new Set());
    setSnapshotCount(null);
    invalidate();
  };

  const openTagOperation = async (mode: BatchMode) => {
    let chosen = tagChoice;
    if (newTagName.trim()) {
      try {
        const created = await apiRequest<{ id: string; name: string }>("/api/v1/tags", {
          method: "POST",
          json: { name: newTagName.trim() },
        });
        chosen = [...chosen, created.id];
        void queryClient.invalidateQueries({ queryKey: ["tags"] });
      } catch (error) {
        toast.push(`新建标签失败：${errorMessage(error)}`, "error");
        return;
      }
    }
    if (chosen.length === 0) {
      toast.push("请至少选择一个标签", "info");
      return;
    }
    setTagDialog(null);
    setPendingOp({
      operation: mode === "add" ? "tags.add" : "tags.remove",
      payload: { asset_ids: [...selection], tag_ids: chosen },
      title: mode === "add" ? "批量添加标签" : "批量移除标签",
    });
    setTagChoice([]);
    setNewTagName("");
  };

  const setAssetsStatus = (assetIds: string[], target: string) => {
    setPendingOp({
      operation: "asset.set_status",
      payload: { asset_ids: assetIds, target_status: target },
      title: `修改素材状态为「${statusLabel(target)}」`,
    });
  };

  const trashAsset = async (assetId: string) => {
    setTrashError(null);
    try {
      await apiRequest(`/api/v1/assets/${assetId}/trash`, { method: "POST" });
      toast.push("素材已移入回收站");
      setDetailId(null);
      invalidate();
    } catch (error) {
      setTrashError(errorMessage(error));
    }
  };

  /** 在素材详情里直接新建标签并打标，不必先跳到标签管理。 */
  const createAndTagAsset = async (assetId: string) => {
    const name = newTagName.trim();
    if (!name) return;
    try {
      const tag = await apiRequest<{ id: string; name: string }>("/api/v1/tags", {
        method: "POST",
        json: { name },
      });
      const plan = await apiRequest<{ plan_id: string; can_apply: boolean }>("/api/v1/operations/preview", {
        method: "POST",
        json: { operation: "tags.add", payload: { asset_ids: [assetId], tag_ids: [tag.id] } },
      });
      if (!plan.can_apply) {
        toast.push("无法打标：请检查标签是否有效", "error");
        return;
      }
      await apiRequest(`/api/v1/operations/${plan.plan_id}/commit`, { method: "POST", json: { confirm: true } });
      setNewTagName("");
      toast.push(`已新建标签「${tag.name}」并打标`);
      void queryClient.invalidateQueries({ queryKey: ["assets"] });
      void detailQuery.refetch();
    } catch (error) {
      toast.push(`新建标签失败：${errorMessage(error)}`, "error");
    }
  };

  const renderDialog = () => {
    if (tagDialog) {
      return (
        <Modal
          title={tagDialog === "add" ? "批量添加标签" : "批量移除标签"}
          onClose={() => setTagDialog(null)}
          small
          testId="tag-batch-dialog"
          footer={
            <>
              <span className="spacer" />
              <button type="button" className="btn" onClick={() => setTagDialog(null)}>
                取消
              </button>
              <button type="button" className="btn primary" onClick={() => void openTagOperation(tagDialog)} data-testid="tag-batch-submit">
                预演并确认
              </button>
            </>
          }
        >
          <p className="small muted">将作用于已选 {selection.size} 张素材；预演会显示受影响的素材数。</p>
          <div className="tag-picker">
            {tags.map((tag) => (
              <label key={tag.id} className="tag-option">
                <input
                  type="checkbox"
                  checked={tagChoice.includes(tag.id)}
                  onChange={(event) =>
                    setTagChoice((current) =>
                      event.target.checked ? [...current, tag.id] : current.filter((item) => item !== tag.id),
                    )
                  }
                />
                {tag.name}（{tag.asset_count}）
              </label>
            ))}
            {tags.length === 0 ? <span className="muted small">还没有标签，可在下方直接新建。</span> : null}
          </div>
          <label className="field" style={{ marginTop: 10 }}>
            <span>新建标签（可选）</span>
            <input className="input" value={newTagName} onChange={(event) => setNewTagName(event.target.value)} placeholder="输入新标签名" />
          </label>
        </Modal>
      );
    }
    if (statusDialog) {
      return (
        <Modal
          title="批量修改素材状态"
          onClose={() => setStatusDialog(false)}
          small
          testId="status-batch-dialog"
          footer={
            <>
              <span className="spacer" />
              <button type="button" className="btn" onClick={() => setStatusDialog(false)}>
                取消
              </button>
              <button
                type="button"
                className="btn primary"
                onClick={() => {
                  setStatusDialog(false);
                  setAssetsStatus([...selection], targetStatus);
                }}
                data-testid="status-batch-submit"
              >
                预演并确认
              </button>
            </>
          }
        >
          <label className="field">
            <span>目标状态（{selection.size} 张）</span>
            <select className="select" value={targetStatus} onChange={(event) => setTargetStatus(event.target.value)}>
              <option value="unclassified">未归类</option>
              <option value="library">素材库</option>
              <option value="reference">参考图</option>
            </select>
          </label>
        </Modal>
      );
    }
    if (classifyOpen) {
      return (
        <AttachDialog
          products={productsForFilter}
          scenes={filterOptions.data?.scenes ?? []}
          existingAssets={[...selection].map((assetId) => ({ asset_id: assetId }))}
          onClose={() => setClassifyOpen(false)}
          onReady={(prepared) => {
            setClassifyOpen(false);
            setPendingOp({
              operation: prepared.operation,
              payload: prepared.payload,
              title: prepared.title,
              sharedAsins: prepared.asins,
            });
          }}
        />
      );
    }
    if (pendingOp) {
      const sharedAsins = pendingOp.sharedAsins ?? null;
      return (
        <OperationDialog
          title={pendingOp.title}
          operation={pendingOp.operation}
          payload={pendingOp.payload}
          sharedScope={sharedAsins && sharedAsins.length > 1 ? { asins: sharedAsins } : null}
          onClose={() => setPendingOp(null)}
          onCommitted={handleCommitted}
          testId="asset-op-dialog"
        />
      );
    }
    return null;
  };

  return (
    <section data-testid="asset-library">
      <div className="page-intro">
        <div>
          <div className="kicker">{kicker}</div>
          <h1>{title}</h1>
          <p>{description}</p>
        </div>
        <div className="page-actions">
          {quickUpload ? (
            <QuickUpload
              initialStatus={quickUpload}
              label={quickUploadLabel}
              testId="library-quick-upload"
              onUploaded={() => {
                void assetsQuery.refetch();
                void filterOptions.refetch();
              }}
            />
          ) : null}
          <button type="button" className="btn" onClick={() => void assetsQuery.refetch()}>
            刷新
          </button>
        </div>
      </div>

      <div className="section section-pad" style={{ marginBottom: 12 }}>
        <FilterBar
          filters={filters}
          options={filterOptions.data ? { ...filterOptions.data, categories: categoriesForFilter } : undefined}
          products={productsForFilter}
          onChange={(patch) => {
            updateFilters(patch);
            setOffset(0);
          }}
          onReset={() => {
            setFilters(EMPTY_FILTERS);
            setQ("");
            setType("");
            setStatus(lockedStatus ?? "");
            setTagIds([]);
            setTagMode("any");
            setOffset(0);
          }}
          extra={
            <>
              <div className="search-box">
                <input
                  className="input"
                  placeholder="搜索文件名 / 别名"
                  value={q}
                  onChange={(event) => setQ(event.target.value)}
                  data-testid="asset-q"
                />
              </div>
              <select className="select" value={type} onChange={(event) => setType(event.target.value)} data-testid="asset-type" aria-label="图片类型筛选">
                <option value="">全部类型</option>
                <option value="main">主图</option>
                <option value="extra">配图</option>
                
                <option value="ap">A+</option>
                <option value="unused">未使用（未挂到素材组）</option>
              </select>
              {!lockedStatus ? (
                <select
                  className="select"
                  value={status}
                  onChange={(event) => setStatus(event.target.value)}
                  data-testid="asset-status"
                  aria-label="素材状态筛选"
                >
                  <option value="">全部状态</option>
                  <option value="unclassified">未归类</option>
                  <option value="library">素材库</option>
                  <option value="reference">参考图</option>
                </select>
              ) : null}
              <button
                type="button"
                className={`btn sm${tagIds.length > 0 ? " soft" : ""}`}
                onClick={() => setTagPanelOpen((open) => !open)}
                data-testid="tag-filter-toggle"
              >
                标签筛选{tagIds.length > 0 ? `（${tagIds.length}）` : ""}
              </button>
            </>
          }
        />
        {tagPanelOpen ? (
          <div className="tag-filter-panel" data-testid="tag-filter-panel">
            <div className="tag-picker">
              {tags.map((tag) => (
                <label key={tag.id} className="tag-option">
                  <input
                    type="checkbox"
                    checked={tagIds.includes(tag.id)}
                    onChange={(event) =>
                      setTagIds((current) =>
                        event.target.checked ? [...current, tag.id] : current.filter((item) => item !== tag.id),
                      )
                    }
                  />
                  {tag.name}（{tag.asset_count}）
                </label>
              ))}
              {tags.length === 0 ? <span className="muted small">暂无标签</span> : null}
            </div>
            <div className="flex" style={{ marginTop: 8 }}>
              <label className="check">
                <input type="radio" checked={tagMode === "any"} onChange={() => setTagMode("any")} /> 任一标签（OR）
              </label>
              <label className="check">
                <input type="radio" checked={tagMode === "all"} onChange={() => setTagMode("all")} /> 全部标签（AND）
              </label>
              <button type="button" className="btn sm" onClick={() => setTagIds([])}>
                清空标签筛选
              </button>
            </div>
          </div>
        ) : null}
      </div>

      <div className="gallery-head">
        <div>
          <h2 style={{ fontSize: 16 }}>素材</h2>
          <span className="small muted" data-testid="assets-total">
            共 {assetsQuery.isLoading ? "—" : total} 张 · 第 {totalPages <= 1 ? 1 : Math.floor(offset / PAGE_LIMIT) + 1}/{totalPages} 页
          </span>
        </div>
        <div className="page-actions">
          <button
            type="button"
            className="btn sm"
            disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, offset - PAGE_LIMIT))}
            data-testid="assets-prev"
          >
            上一页
          </button>
          <button
            type="button"
            className="btn sm"
            disabled={offset + PAGE_LIMIT >= total}
            onClick={() => setOffset(offset + PAGE_LIMIT)}
            data-testid="assets-next"
          >
            下一页
          </button>
        </div>
      </div>

      <div className="selection-bar" data-testid="selection-bar">
        <span>
          已选 <strong data-testid="selection-count">{selection.size}</strong> 张
          {snapshotCount !== null ? `（当前筛选快照 ${snapshotCount} 张）` : ""}
        </span>
        <button type="button" className="btn sm" onClick={selectCurrentPage} data-testid="select-page">
          全选本页
        </button>
        <button type="button" className="btn sm" onClick={() => void selectAllFiltered()} data-testid="select-all-filtered">
          选择当前筛选全部结果
        </button>
        <button type="button" className="btn sm ghost" onClick={() => setSelection(new Set())}>
          清空选择
        </button>
        <span className="spacer" />
        <button
          type="button"
          className="btn sm"
          disabled={selection.size === 0}
          onClick={() => setTagDialog("add")}
          data-testid="batch-tag-add"
        >
          批量打标
        </button>
        <button type="button" className="btn sm" disabled={selection.size === 0} onClick={() => setTagDialog("remove")} data-testid="batch-tag-remove">
          批量移除标签
        </button>
        <button
          type="button"
          className="btn sm"
          disabled={selection.size === 0}
          onClick={() => {
            setTargetStatus(lockedStatus === "reference" ? "library" : "library");
            setStatusDialog(true);
          }}
          data-testid="batch-status"
        >
          批量改状态
        </button>
        <button
          type="button"
          className="btn sm danger"
          disabled={selection.size === 0}
          onClick={async () => {
            const ids = [...selection];
            try {
              const preview = await apiRequest<{
                changes: number;
                detach_items?: number;
                skipped?: { code: string; message: string }[];
              }>("/api/v1/operations/preview", {
                method: "POST",
                json: {
                  operation: "asset.set_status",
                  payload: { asset_ids: ids, target_status: "trash", detach: true },
                },
              });
              const eligible = preview.changes ?? 0;
              const skipped = preview.skipped ?? [];
              if (eligible === 0) {
                const reasons = [...new Set(skipped.map((item) => item.message))].join("\n");
                window.alert(
                  `选中的 ${ids.length} 张素材都无法移入回收站。\n\n${reasons || "没有可处理的素材"}`,
                );
                return;
              }
              const detachCount = preview.detach_items ?? 0;
              const coverSkipped = skipped.filter((item) => item.code === "COVER_IN_USE").length;
              const ok = window.confirm(
                `将移入回收站：${eligible} 张。\n` +
                  (detachCount > 0 ? `其中 ${detachCount} 处素材组引用会被一并移出（组内其他图不受影响）。\n` : "") +
                  (coverSkipped > 0 ? `${coverSkipped} 张因是产品封面图会被跳过。\n` : "") +
                  `\n${skipped.length > 0 ? `另有 ${skipped.length} 张被跳过。\n` : ""}继续？`,
              );
              if (!ok) return;
              setPendingOp({
                operation: "asset.set_status",
                payload: { asset_ids: ids, target_status: "trash", detach: true },
                title: "将素材移入回收站",
              });
            } catch (error) {
              toast.push(`预演失败：${errorMessage(error)}`, "error");
            }
          }}
          data-testid="batch-trash"
        >
          移入回收站
        </button>
        {allowClassify ? (
          <button type="button" className="btn sm soft" disabled={selection.size === 0} onClick={() => setClassifyOpen(true)} data-testid="batch-classify">
            归类到 SKU / 场景
          </button>
        ) : null}
        {referenceAction === "set" ? (
          <button
            type="button"
            className="btn sm"
            disabled={selection.size === 0}
            onClick={() => setAssetsStatus([...selection], "reference")}
            data-testid="batch-set-reference"
          >
            设为参考图
          </button>
        ) : null}
        {referenceAction === "unset" ? (
          <button
            type="button"
            className="btn sm"
            disabled={selection.size === 0}
            onClick={() => setAssetsStatus([...selection], "library")}
            data-testid="batch-unset-reference"
          >
            移出参考图
          </button>
        ) : null}
      </div>

      {assetsQuery.isError ? (
        <div className="banner warn">
          加载素材失败：{errorMessage(assetsQuery.error)}
          <button type="button" className="btn sm" onClick={() => void assetsQuery.refetch()}>
            重试
          </button>
        </div>
      ) : null}
      {!assetsQuery.isLoading && items.length === 0 ? (
        <div className="empty-state" data-testid="assets-empty">
          <h3>没有符合条件的素材</h3>
          <p>调整筛选条件，或到工作台上传图片。</p>
        </div>
      ) : null}

      <div className="asset-grid-scroll" ref={scrollRef} data-testid="asset-grid-scroll">
        <div style={{ height: rowVirtualizer.getTotalSize(), position: "relative" }}>
          {rowVirtualizer.getVirtualItems().map((virtualRow) => {
            const rowItems = items.slice(virtualRow.index * columnCount, virtualRow.index * columnCount + columnCount);
            return (
              <div
                key={virtualRow.key}
                className="asset-virtual-row"
                style={{
                  position: "absolute",
                  top: 0,
                  left: 0,
                  width: "100%",
                  height: virtualRow.size,
                  transform: `translateY(${virtualRow.start}px)`,
                  display: "grid",
                  gridTemplateColumns: `repeat(${columnCount}, minmax(0, 1fr))`,
                  gap: viewDefaults.normal.gap_px,
                }}
              >
                {rowItems.map((asset) => (
                  <AssetCard
                    key={asset.id}
                    asset={asset}
                    selected={selection.has(asset.id)}
                    onToggle={(checked) => toggleSelect(asset.id, checked)}
                    onOpen={() => setDetailId(asset.id)}
                  />
                ))}
              </div>
            );
          })}
        </div>
      </div>

      {detailId ? (
        <Modal
          title={detailQuery.data?.original_name ?? "素材详情"}
          onClose={() => {
            setDetailId(null);
            setTrashError(null);
          }}
          wide
          testId="asset-detail"
          footer={
            <>
              {detailQuery.data?.usage?.image_set_items?.[0] ? (
                <button
                  type="button"
                  className="btn"
                  onClick={() => {
                    const usage = detailQuery.data?.usage?.image_set_items?.[0];
                    if (usage) navigate(`/workspace?set=${usage.image_set_id}`);
                  }}
                  data-testid="asset-open-workspace"
                >
                  在工作台打开
                </button>
              ) : null}
              <span className="spacer" />
              <button
                type="button"
                className="btn danger"
                onClick={() => detailId && void trashAsset(detailId)}
                data-testid="asset-trash"
              >
                移入回收站
              </button>
              <button type="button" className="btn" onClick={() => setDetailId(null)}>
                关闭
              </button>
            </>
          }
        >
          {detailQuery.isLoading ? <p className="muted">加载中…</p> : null}
          {detailQuery.data ? (
            <div className="preview-grid">
              <div>
                <img
                  className="asset-detail-image"
                  src={`/api/v1/assets/${detailQuery.data.id}/file`}
                  alt={detailQuery.data.original_name}
                />
              </div>
              <div className="preview-details">
                <h3 className="mono">{detailQuery.data.original_name}</h3>
                <p className="small muted">
                  真实尺寸 {detailQuery.data.original_width} × {detailQuery.data.original_height}
                  {detailQuery.data.original_width !== detailQuery.data.display_width ||
                  detailQuery.data.original_height !== detailQuery.data.display_height
                    ? ` · 显示尺寸 ${formatDimensions(detailQuery.data.display_width, detailQuery.data.display_height)}`
                    : ""}
                  {" · "}
                  {formatBytes(detailQuery.data.byte_size)} · {statusLabel(detailQuery.data.status)}
                </p>
                <p className="small muted">
                  别名：{detailQuery.data.aliases.length > 0 ? detailQuery.data.aliases.join("、") : "无"}
                </p>
                <div className="small muted">
                  标签：{detailQuery.data.tags.length > 0 ? detailQuery.data.tags.map((tag) => tag.name).join("、") : "无"}
                </div>
                <div className="flex" style={{ gap: 6, marginTop: 4 }} data-testid="asset-inline-tag">
                  <input
                    className="input"
                    style={{ maxWidth: 200 }}
                    placeholder="新建标签，如：防水"
                    value={newTagName}
                    onChange={(event) => setNewTagName(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter") void createAndTagAsset(detailQuery.data.id);
                    }}
                    data-testid="asset-new-tag-input"
                  />
                  <button
                    type="button"
                    className="btn sm"
                    onClick={() => void createAndTagAsset(detailQuery.data.id)}
                    disabled={!newTagName.trim()}
                    data-testid="asset-new-tag-save"
                  >
                    新建并打标
                  </button>
                </div>
                <p className="small muted">创建时间：{formatTime(detailQuery.data.created_at)}</p>
                <h4 style={{ marginTop: 10, fontSize: 13 }}>使用位置（{detailQuery.data.usage?.image_set_items.length ?? 0}）</h4>
                {detailQuery.data.usage?.image_set_items.map((usage) => (
                  <div key={usage.item_id} className="usage-item small">
                    <span className="mono">{usage.sku_code}</span> · {usage.scene_name} · {usage.type === "ap" ? `A+ ${usage.device ?? ""}` : usage.type}
                    {usage.asins.length > 0 ? ` · ASIN ${usage.asins.join("、")}` : " · 未关联 ASIN"}
                    <button
                      type="button"
                      className="btn sm ghost"
                      onClick={() => navigate(`/workspace?set=${usage.image_set_id}`)}
                    >
                      前往
                    </button>
                  </div>
                ))}
                {(detailQuery.data.usage?.image_set_items.length ?? 0) === 0 ? (
                  <p className="small muted">未被任何素材组引用（可安全移入回收站）。</p>
                ) : null}
                {trashError ? (
                  <div className="notice error" style={{ marginTop: 10 }} data-testid="asset-trash-error">
                    无法移入回收站：{trashError}
                  </div>
                ) : null}
              </div>
            </div>
          ) : null}
        </Modal>
      ) : null}

      {renderDialog()}
    </section>
  );
}
