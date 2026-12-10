import { useMemo, useState } from "react";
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
import { AttachDialog, type AttachAsset } from "./AttachDialog";
import { SetDetailPanel } from "./SetDetailPanel";

const PAGE_SIZE = 24;

interface PendingAttach {
  setId: string;
  asins: string[];
  assets: AttachAsset[];
}

function SetCard({ set, onSelect }: { set: ImageSetSummary; onSelect: () => void }) {
  const counts = set.item_counts;
  return (
    <button type="button" className="set-card" onClick={onSelect} data-testid="set-card" data-set-id={set.id}>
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
          <span className="mono">{set.sku_code}</span>
          <span className="set-product">{set.product_name}</span>
        </div>
        <div className="set-meta small muted">
          场景 <strong>{set.scene_name}</strong>
          {set.optional_label ? ` · ${set.optional_label}` : ""}
        </div>
        <div className="set-asins">
          {set.asins.length === 0 ? (
            <span className="tag" data-testid="asin-unassigned">未关联 ASIN</span>
          ) : (
            set.asins.map((asin) => (
              <span key={asin} className="tag blue mono">
                {asin}
              </span>
            ))
          )}
        </div>
        <div className="set-counts small">
          <span>主图 {counts.main}</span>
          <span>配图 {counts.extra}</span>
          <span>其他 {counts.other}</span>
          <span>A+ {counts.ap}</span>
        </div>
      </div>
    </button>
  );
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
  const [attachDefaults, setAttachDefaults] = useState<{ skuId?: string; sceneId?: string; assets?: AttachAsset[] }>({});
  const [pendingAttach, setPendingAttach] = useState<PendingAttach | null>(null);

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

      {!setsQuery.isLoading && items.length === 0 ? (
        <div className="empty-state" data-testid="workspace-empty">
          <h3>{selectedSku ? `SKU ${selectedSku.sku_code} 还没有素材组` : "当前筛选下没有素材组"}</h3>
          <p>可以上传图片并归类到 SKU/场景（自动创建素材组），或调整上方四项筛选。</p>
          <button type="button" className="btn primary" onClick={openUploadDialog}>
            上传 / 归类图片
          </button>
        </div>
      ) : null}

      <div className="set-grid" data-testid="set-grid">
        {items.map((set) => (
          <SetCard key={set.id} set={set} onSelect={() => selectSet(set.id)} />
        ))}
      </div>

      {selectedSetId ? (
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
        />
      ) : null}

      {layoutOpen ? <ViewSettingsPanel viewDefaults={viewDefaults} onClose={() => setLayoutOpen(false)} /> : null}

      {attachOpen ? (
        <AttachDialog
          products={products}
          scenes={filtersQuery.data?.scenes ?? []}
          defaultSkuId={attachDefaults.skuId}
          defaultSceneId={attachDefaults.sceneId}
          existingAssets={attachDefaults.assets}
          onClose={() => setAttachOpen(false)}
          onReady={handleAttachReady}
        />
      ) : null}

      {pendingAttach ? (
        <OperationDialog
          title="将图片加入素材组"
          operation="asset_set.attach"
          payload={{
            set_id: pendingAttach.setId,
            assets: pendingAttach.assets,
          }}
          sharedScope={pendingAttach.asins.length > 1 ? { asins: pendingAttach.asins } : null}
          onClose={() => setPendingAttach(null)}
          onCommitted={handleAttachCommitted}
          testId="attach-op-dialog"
        />
      ) : null}
    </section>
  );
}
