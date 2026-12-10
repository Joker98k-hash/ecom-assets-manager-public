import { useEffect, useMemo, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import { errorMessage } from "../../api/client";
import { useFilterOptions, useImageSetsPage, useViewDefaults } from "../../api/hooks";
import type { ImageSetSummary, OperationCommit } from "../../api/types";
import { useAuth } from "../../auth/AuthProvider";
import { FilterBar } from "../../components/FilterBar";
import { OperationDialog } from "../../components/OperationDialog";
import { useToast } from "../../components/Toast";
import { ViewSettingsPanel } from "../../components/ViewSettingsPanel";
import { useProducts } from "../products/useProducts";
import { buildImageSetQuery, filtersFromSearchParams, filtersToSearchParams, EMPTY_FILTERS } from "../../lib/filters";
import { AttachDialog, type AttachPrepared } from "./AttachDialog";
import { SetDetailPanel } from "./SetDetailPanel";

const PAGE_SIZE = 24;

type PendingAttach = AttachPrepared;

function SetCard({ set, onSelect, active }: { set: ImageSetSummary; onSelect: () => void; active?: boolean }) {
  const counts = set.item_counts;
  return (
    <button
      type="button"
      className={`set-card${active ? " is-active" : ""}`}
      onClick={onSelect}
      data-testid="set-card"
      data-set-id={set.id}
    >
      <div className="set-cover">
        {set.cover_asset_id ? (
          <img
            src={`/api/v1/assets/${set.cover_asset_id}/thumbnail`}
            alt={`${set.sku_code} 封面`}
            loading="lazy"
            onError={(event) => {
              event.currentTarget.src = `/api/v1/assets/${set.cover_asset_id}/file`;
            }}
          />
        ) : (
          <span className="set-cover-empty">暂无图片</span>
        )}
        <span className="set-cover-badge badge">{set.ap_module_count} 个 A+ 模块</span>
      </div>
      <div className="set-body">
        <div className="set-title">
          <span className="set-product">{set.product_name}</span>
        </div>
        <div className="set-meta small muted">
          <span className="mono">{set.sku_code}</span> · 场景 <strong>{set.scene_name}</strong>
          {set.optional_label ? ` · ${set.optional_label}` : ""}
        </div>
        <div className="set-asins">
          {set.asins.length === 0 ? (
            <span className="tag" data-testid="asin-unassigned">未关联 ASIN</span>
          ) : (
            <>
              {set.asins.slice(0, 3).map((asin) => (
                <span key={asin} className="tag blue mono">
                  {asin}
                </span>
              ))}
              {set.asins.length > 3 ? <span className="tag">+{set.asins.length - 3}</span> : null}
            </>
          )}
        </div>
        <div className="set-counts small">
          <span>主图 {counts.main}</span>
          <span>配图 {counts.extra}</span>
          {counts.main === 0 ? (
            <span className="tag red" data-testid="badge-missing-main">
              缺主图
            </span>
          ) : null}
          {set.ap_module_count === 0 ? (
            <span className="tag" data-testid="badge-no-ap">暂无 A+</span>
          ) : (
            <>
              <span data-testid="badge-ap-complete">A+ 双端齐全 {set.ap_complete_module_count ?? 0}</span>
              {(set.ap_missing_module_count ?? 0) > 0 ? (
                <span className="tag orange" data-testid="badge-ap-missing">
                  缺端模块 {set.ap_missing_module_count}
                </span>
              ) : null}
            </>
          )}
        </div>
      </div>
    </button>
  );
}

/** 宽屏断点：≥1200px 采用列表 + 详情双栏（方案任务 3）。 */
function useWideLayout(): boolean {
  const [wide, setWide] = useState(() =>
    typeof window === "undefined" ? true : window.matchMedia("(min-width: 1200px)").matches,
  );
  useEffect(() => {
    const mql = window.matchMedia("(min-width: 1200px)");
    const listener = (event: MediaQueryListEvent) => setWide(event.matches);
    mql.addEventListener("change", listener);
    setWide(mql.matches);
    return () => mql.removeEventListener("change", listener);
  }, []);
  return wide;
}

/** /workspace：四项组合筛选 + 素材组列表 + 组详情（普通/A+ 真实宽高比网格与写操作）。 */
export function WorkspacePage() {
  const { status } = useAuth();
  const authenticated = status === "authenticated";
  const [searchParams, setSearchParams] = useSearchParams();
  const filters = useMemo(() => filtersFromSearchParams(searchParams), [searchParams]);
  const selectedSetId = searchParams.get("set") ?? "";
  const page = Math.max(0, Number(searchParams.get("page") ?? "0") || 0);
  const toast = useToast();
  const queryClient = useQueryClient();

  const productsQuery = useProducts(authenticated);
  const products = productsQuery.data?.items ?? [];
  const filtersQuery = useFilterOptions(filters, authenticated);
  const viewDefaults = useViewDefaults(authenticated);
  const setsQuery = useImageSetsPage(buildImageSetQuery(filters, { offset: page * PAGE_SIZE, limit: PAGE_SIZE }), authenticated);

  const [layoutOpen, setLayoutOpen] = useState(false);
  const [attachOpen, setAttachOpen] = useState(false);
  const [attachDefaults, setAttachDefaults] = useState<{
    skuId?: string;
    sceneId?: string;
    assets?: { asset_id: string }[];
    setId?: string;
    moduleId?: string;
    device?: "pc" | "mobile";
  }>({});
  const [pendingAttach, setPendingAttach] = useState<PendingAttach | null>(null);
  const wide = useWideLayout();
  const listRef = useRef<HTMLDivElement | null>(null);
  const listScrollTop = useRef(0);

  // 从详情返回列表时恢复滚动位置（筛选/分页/选中都在 URL 里，天然保留）
  const leavingDetail = useRef(false);
  useEffect(() => {
    if (selectedSetId) {
      leavingDetail.current = true;
      listScrollTop.current = window.scrollY;
      return;
    }
    if (leavingDetail.current) {
      window.scrollTo({ top: listScrollTop.current });
      leavingDetail.current = false;
    }
  }, [selectedSetId]);

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ["image-sets"] });
    void queryClient.invalidateQueries({ queryKey: ["filters"] });
    void queryClient.invalidateQueries({ queryKey: ["image-set-detail"] });
  };

  const updateFilters = (patch: Partial<typeof filters>) => {
    const next = { ...filters, ...patch };
    setSearchParams((current) => {
      const params = filtersToSearchParams(current, next);
      params.delete("set");
      params.delete("page");
      return params;
    });
  };

  const selectSet = (setId: string) => {
    setSearchParams((current) => {
      const params = new URLSearchParams(current);
      if (setId) params.set("set", setId);
      else params.delete("set");
      return params;
    });
  };

  const goPage = (next: number) => {
    setSearchParams((current) => {
      const params = new URLSearchParams(current);
      if (next <= 0) params.delete("page");
      else params.set("page", String(next));
      return params;
    });
  };

  const total = setsQuery.data?.total ?? 0;
  const items = setsQuery.data?.items ?? [];
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const selectedSku = products.find((product) => product.id === filters.skuId);
  const hasActiveFilters = Boolean(
    filters.categoryId || filters.skuId || filters.sceneId || filters.asin || filters.asinState,
  );

  const handleAttachReady = (prepared: PendingAttach) => {
    setAttachOpen(false);
    setPendingAttach(prepared);
  };

  const handleAttachCommitted = (commit: OperationCommit) => {
    const created = Array.isArray((commit.result as { created?: unknown }).created)
      ? ((commit.result as { created: unknown[] }).created.length as number)
      : 0;
    toast.push(`图片已加入素材组（${created} 张），素材组数据已刷新`);
    setPendingAttach(null);
    refresh();
  };

  const openUploadDialog = () => {
    setAttachDefaults({
      skuId: filters.skuId || selectedSku?.id,
      sceneId: filters.sceneId || undefined,
    });
    setAttachOpen(true);
  };

  return (
    <section data-testid="workspace-page">
      <div className="page-intro">
        <div>
          <div className="kicker">WORKSPACE</div>
          <h1>素材工作台</h1>
          <p>按 SKU / 场景 / ASIN 组合筛选素材组，图片按真实宽高比展示；普通与 A+ 布局相互独立。</p>
        </div>
        <div className="page-actions">
          <button type="button" className="btn" onClick={openUploadDialog} data-testid="upload-classify">
            ＋ 上传 / 归类图片
          </button>
          <button type="button" className="btn" onClick={() => setLayoutOpen(true)} data-testid="open-layout">
            网格布局设置
          </button>
          <button type="button" className="btn" onClick={refresh}>
            刷新
          </button>
        </div>
      </div>

      <div className="section section-pad" style={{ marginBottom: 12 }}>
        <FilterBar
          filters={filters}
          options={filtersQuery.data}
          products={products}
          onChange={updateFilters}
          onReset={() => {
            setSearchParams((current) => {
              const params = filtersToSearchParams(current, EMPTY_FILTERS);
              params.delete("set");
              params.delete("page");
              return params;
            });
          }}
          extra={
            <span className="hint" data-testid="filter-candidates-hint">
              候选：{filtersQuery.data?.categories.length ?? 0} 品类 · {filtersQuery.data?.scenes.length ?? 0} 场景 ·{" "}
              {filtersQuery.data?.asins.length ?? 0} ASIN
            </span>
          }
        />
      </div>

      <div className={wide ? "workspace-split" : "workspace-stack"} data-testid="workspace-layout">
        <div
          className={`workspace-list${!wide && selectedSetId ? " is-hidden" : ""}`}
          ref={listRef}
          data-testid="workspace-list"
        >
      <div className="gallery-head">
        <div>
          <h2 style={{ fontSize: 16 }}>素材组</h2>
          <span className="small muted" data-testid="sets-total">
            共 {setsQuery.isLoading ? "—" : total} 个 · 第 {totalPages <= 1 ? 1 : page + 1}/{totalPages} 页
            {selectedSku ? ` · SKU ${selectedSku.sku_code}` : ""}
          </span>
        </div>
        <div className="page-actions">
          <button type="button" className="btn sm" disabled={page === 0} onClick={() => goPage(page - 1)} data-testid="sets-prev">
            上一页
          </button>
          <button
            type="button"
            className="btn sm"
            disabled={page + 1 >= totalPages}
            onClick={() => goPage(page + 1)}
            data-testid="sets-next"
          >
            下一页
          </button>
        </div>
      </div>

      {setsQuery.isError ? (
        <div className="banner warn">
          加载素材组失败：{errorMessage(setsQuery.error)}
          <button type="button" className="btn sm" onClick={() => void setsQuery.refetch()}>
            重试
          </button>
        </div>
      ) : null}

      {setsQuery.isLoading ? (
        <div className="empty-state" data-testid="workspace-loading">
          <h3>正在加载素材组…</h3>
          <p className="small muted">首次加载通常只需一两秒。</p>
        </div>
      ) : null}

      {!setsQuery.isLoading && items.length === 0 ? (
        <div className="empty-state" data-testid="workspace-empty">
          {hasActiveFilters ? (
            <>
              <h3>当前筛选下没有素材组</h3>
              <p>可以放宽筛选条件，或直接为这个 SKU 上传图片并归类。</p>
              <div className="flex" style={{ gap: 8, justifyContent: "center" }}>
                <button
                  type="button"
                  className="btn"
                  onClick={() =>
                    setSearchParams((current) => {
                      const params = filtersToSearchParams(current, EMPTY_FILTERS);
                      params.delete("set");
                      params.delete("page");
                      return params;
                    })
                  }
                  data-testid="workspace-clear-filters"
                >
                  清除筛选
                </button>
                <button type="button" className="btn primary" onClick={openUploadDialog} data-testid="workspace-empty-upload">
                  上传 / 归类图片
                </button>
              </div>
            </>
          ) : (
            <>
              <h3>{selectedSku ? `SKU ${selectedSku.sku_code} 还没有素材组` : "还没有素材组"}</h3>
              <p>上传图片并归类到 SKU / 场景，会自动创建素材组。</p>
              <button type="button" className="btn primary" onClick={openUploadDialog} data-testid="workspace-empty-upload">
                上传 / 归类图片
              </button>
            </>
          )}
        </div>
      ) : null}

      <div className="set-grid" data-testid="set-grid">
        {items.map((set) => (
          <SetCard key={set.id} set={set} active={set.id === selectedSetId} onSelect={() => selectSet(set.id)} />
        ))}
      </div>

        </div>
        {selectedSetId ? (
          <div className="workspace-detail" data-testid="workspace-detail-column">
            {!wide ? (
              <button
                type="button"
                className="btn sm"
                onClick={() => selectSet("")}
                data-testid="back-to-list"
                style={{ marginBottom: 8 }}
              >
                ← 返回素材组
              </button>
            ) : null}
            <SetDetailPanel
              setId={selectedSetId}
              viewDefaults={viewDefaults}
              onClose={() => selectSet("")}
              onOpenLayout={() => setLayoutOpen(true)}
              onChanged={refresh}
              onUpload={() => {
                setAttachDefaults({});
                setAttachOpen(true);
              }}
              onAddApImage={(moduleId, device) => {
                setAttachDefaults({ setId: selectedSetId, moduleId, device });
                setAttachOpen(true);
              }}
            />
          </div>
        ) : wide ? (
          <div className="workspace-detail workspace-detail-empty small muted" data-testid="workspace-detail-empty">
            从左侧选择一个素材组，查看图片、缺项与 ASIN。
          </div>
        ) : null}
      </div>

      {layoutOpen ? <ViewSettingsPanel viewDefaults={viewDefaults} onClose={() => setLayoutOpen(false)} /> : null}

      {attachOpen ? (
        <AttachDialog
          products={products}
          scenes={filtersQuery.data?.scenes ?? []}
          defaultSkuId={attachDefaults.skuId}
          defaultSceneId={attachDefaults.sceneId}
          existingAssets={attachDefaults.assets}
          lock={
            attachDefaults.setId && attachDefaults.moduleId
              ? { setId: attachDefaults.setId, moduleId: attachDefaults.moduleId, device: attachDefaults.device ?? "pc" }
              : null
          }
          onClose={() => setAttachOpen(false)}
          onReady={handleAttachReady}
        />
      ) : null}

      {pendingAttach ? (
        <OperationDialog
          title={pendingAttach.title}
          operation={pendingAttach.operation}
          payload={pendingAttach.payload}
          sharedScope={pendingAttach.asins.length > 1 ? { asins: pendingAttach.asins } : null}
          onClose={() => setPendingAttach(null)}
          onCommitted={handleAttachCommitted}
          testId="attach-op-dialog"
        />
      ) : null}
    </section>
  );
}
