import { useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { commitOperation, previewOperation, useImageSetDetail } from "../../api/hooks";
import { errorMessage } from "../../api/client";
import type { ApModule, OperationCommit, SetItem, ViewDefaults } from "../../api/types";
import { AspectImage } from "../../components/AspectImage";
import { AssetPickerDialog } from "../../components/AssetPickerDialog";
import { ExportDialog } from "../../components/ExportDialog";
import { ImageReviewDialog, type ReviewItem } from "../../components/ImageReviewDialog";
import { Modal } from "../../components/Modal";
import { OperationDialog } from "../../components/OperationDialog";
import { TextPromptDialog } from "../../components/TextPromptDialog";
import { useToast } from "../../components/Toast";
import { ITEM_TYPE_LABELS, ITEM_TYPE_ORDER, formatDimensions } from "../../lib/labels";
import { gridStyle } from "../../lib/viewDefaults";

interface OpRequest {
  title: string;
  operation: string;
  payload: Record<string, unknown>;
  confirmLabel?: string;
}

interface SetDetailPanelProps {
  setId: string;
  viewDefaults: ViewDefaults;
  onClose: () => void;
  onOpenLayout: () => void;
  onChanged: () => void;
  onUpload: () => void;
  onAddApImage?: (moduleId: string, device: "pc" | "mobile") => void;
}

function ItemCard({
  item,
  index,
  total,
  selected,
  onToggle,
  onMove,
  onReplace,
  onRemove,
  onPreview,
}: {
  item: SetItem;
  index: number;
  total: number;
  selected: boolean;
  onToggle: (checked: boolean) => void;
  onMove: (delta: number) => void;
  onReplace: () => void;
  onRemove: () => void;
  onPreview?: () => void;
}) {
  return (
    <figure className="image-card" data-testid="sheet-item" data-item-id={item.id} data-type={item.type} data-asset-id={item.asset_id}>
      <button
        type="button"
        className="image-card-media"
        onClick={() => onPreview?.()}
        aria-label={`查看大图 ${item.title || item.asset.original_name}`}
        data-testid="sheet-image-open"
      >
        <AspectImage asset={item.asset} testId="sheet-image" alt={item.title || item.asset.original_name} />
      </button>
      <figcaption className="image-card-body">
        <div className="image-card-title" data-testid="sheet-item-title">
          {item.title || item.asset.original_name}
        </div>
        <div className="image-card-meta small muted">
          {ITEM_TYPE_LABELS[item.type]} · {formatDimensions(item.asset.display_width, item.asset.display_height)} · 序号{" "}
          {item.sort_order ?? 0}
        </div>
        <div className="image-card-actions">
          <label className="check">
            <input type="checkbox" checked={selected} onChange={(event) => onToggle(event.target.checked)} />
            选
          </label>
          <button type="button" className="btn sm ghost" disabled={index === 0} onClick={() => onMove(-1)} data-testid="item-up">
            ↑
          </button>
          <button
            type="button"
            className="btn sm ghost"
            disabled={index === total - 1}
            onClick={() => onMove(1)}
            data-testid="item-down"
          >
            ↓
          </button>
          <button type="button" className="btn sm" onClick={onReplace} data-testid="item-replace">
            替换
          </button>
          <button type="button" className="btn sm danger" onClick={onRemove} data-testid="item-remove">
            移出
          </button>
        </div>
      </figcaption>
    </figure>
  );
}

function ApEnd({
  device,
  item,
  onReplace,
  onRemove,
  onAdd,
  onPreview,
}: {
  device: "pc" | "mobile";
  item: SetItem | null;
  onReplace: (item: SetItem) => void;
  onRemove: (item: SetItem) => void;
  onAdd?: (device: "pc" | "mobile") => void;
  onPreview?: () => void;
}) {
  const label = device === "pc" ? "PC" : "Mobile";
  if (!item) {
    return (
      <div className="ap-end missing" data-testid={`ap-missing-${device}`}>
        <span className="ap-end-label">{label}</span>
        <div className="missing-end">缺 {label}</div>
        {onAdd ? (
          <button type="button" className="btn sm primary" onClick={() => onAdd(device)} data-testid={`ap-add-${device}`}>
            ＋ 添加{label === "PC" ? "电脑端" : "移动端"}图
          </button>
        ) : null}
      </div>
    );
  }
  return (
    <div className="ap-end" data-testid={`ap-end-${device}`}>
      <span className="ap-end-label">{label}</span>
      <button type="button" className="ap-end-media" onClick={() => onPreview?.()} data-testid={`ap-end-open-${device}`}>
        <AspectImage asset={item.asset} testId={`ap-end-image-${device}`} alt={`${label} 端 A+ 图片`} />
      </button>
      <div className="ap-end-meta small muted">
        {formatDimensions(item.asset.display_width, item.asset.display_height)}
      </div>
      <div className="flex">
        <button type="button" className="btn sm" onClick={() => onReplace(item)} data-testid={`ap-replace-${device}`}>
          替换
        </button>
        <button type="button" className="btn sm danger" onClick={() => onRemove(item)} data-testid={`ap-remove-image-${device}`}>
          移出
        </button>
      </div>
    </div>
  );
}

/** 素材组详情：普通图片按类型网格、A+ 模块 PC/Mobile 双端、布局设置、排序/替换/移出/ASIN/导出等写操作。 */
export function SetDetailPanel({
  setId,
  viewDefaults,
  onClose,
  onOpenLayout,
  onChanged,
  onUpload,
  onAddApImage,
}: SetDetailPanelProps) {
  const detailQuery = useImageSetDetail(setId);
  const detail = detailQuery.data;
  const toast = useToast();
  const queryClient = useQueryClient();

  const [op, setOp] = useState<OpRequest | null>(null);
  const [reordering, setReordering] = useState(false);
  const [review, setReview] = useState<{ items: ReviewItem[]; index: number } | null>(null);
  const [stitchOpen, setStitchOpen] = useState(false);
  // A+ 双端图片按模块顺序展平，供审图左右切换
  const apReview = () => {
    const flat: ReviewItem[] = [];
    for (const module of detail?.ap_modules ?? []) {
      for (const device of ["pc", "mobile"] as const) {
        const end = device === "pc" ? module.pc : module.mobile;
        if (end) {
          flat.push({
            id: end.id,
            asset: end.asset,
            title: `${module.title} · ${device === "pc" ? "PC" : "移动端"}`,
          });
        }
      }
    }
    return flat;
  };
  const apReviewItems = apReview;
  const apReviewIndex = (moduleId: string, device: "pc" | "mobile") => {
    const items = apReview();
    const module = detail?.ap_modules.find((entry) => entry.id === moduleId);
    const end = module ? (device === "pc" ? module.pc : module.mobile) : null;
    return end ? items.findIndex((entry) => entry.id === end.id) : 0;
  };
  const [replaceItem, setReplaceItem] = useState<SetItem | null>(null);
  const [exportOpen, setExportOpen] = useState(false);
  const [asinOpen, setAsinOpen] = useState(false);
  const [newAsins, setNewAsins] = useState("");
  const [moduleCreateOpen, setModuleCreateOpen] = useState(false);
  const [moduleRename, setModuleRename] = useState<ApModule | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());

  const groups = useMemo(() => {
    const byType = new Map<string, SetItem[]>();
    for (const type of ITEM_TYPE_ORDER) {
      byType.set(
        type,
        (detail?.normal_items ?? []).filter((item) => item.type === type).sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0)),
      );
    }
    return byType;
  }, [detail]);

  const canApPc = Boolean(detail?.ap_modules.some((module) => module.pc));
  const canApMobile = Boolean(detail?.ap_modules.some((module) => module.mobile));
  const sharedScope = detail && detail.asins.length > 1 ? { asins: detail.asins, setLabel: detail.scene.name } : null;

  const openOp = (title: string, operation: string, payload: Record<string, unknown>, confirmLabel?: string) => {
    setOp({ title, operation, payload, confirmLabel });
  };

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ["image-set-detail", setId] });
    void queryClient.invalidateQueries({ queryKey: ["image-sets"] });
    void queryClient.invalidateQueries({ queryKey: ["filters"] });
    onChanged();
  };

  /** 排序是低风险操作：直接预演+提交，不再弹确认框；失败时提示并保持原顺序。 */
  const applyReorder = async (payload: Record<string, unknown>) => {
    if (reordering) return;
    setReordering(true);
    try {
      const preview = await previewOperation("asset_set.reorder", payload);
      if (!preview.can_apply) {
        const reason = preview.conflicts.map((item) => item.message).join("；") || "预演未通过";
        toast.push(`无法调整顺序：${reason}`, "error");
        return;
      }
      await commitOperation(preview.plan_id);
      toast.push("顺序已保存");
      invalidate();
    } catch (error) {
      toast.push(`顺序保存失败：${errorMessage(error)}`, "error");
    } finally {
      setReordering(false);
    }
  };
  const handleCommitted = (commit: OperationCommit) => {
    const result = commit.result as {
      new_set_id?: string | null;
      set_id?: string;
      module_id?: string;
      removed_item_ids?: string[];
    };
    const splitCreated = Boolean(result.new_set_id) || (Boolean(result.set_id) && result.set_id !== setId);
    let message = "操作已提交";
    if (splitCreated) message = "已拆分出新素材组，受影响 ASIN 已转移";
    else if (commit.operation.startsWith("ap_module")) message = "A+ 模块已更新";
    else if (commit.operation === "asset_set.replace") message = "组内图片已替换";
    else if (commit.operation === "asset_set.remove_items") message = "图片已移出素材组";
    else if (commit.operation === "asset_set.reorder") message = "顺序已保存";
    else if (commit.operation === "image_set.delete") {
      toast.push("素材组已删除，组内图片仍保留在素材库");
      onClose();
      return;
    }
    else if (commit.operation.startsWith("asin.")) message = "ASIN 关联已更新";
    toast.push(message);
    setOp(null);
    setSelected(new Set());
    invalidate();
  };

  const toggleSelected = (itemId: string, checked: boolean) => {
    setSelected((current) => {
      const next = new Set(current);
      if (checked) next.add(itemId);
      else next.delete(itemId);
      return next;
    });
  };

  const moveItem = (group: SetItem[], index: number, delta: number) => {
    if (!detail) return;
    const ids = group.map((item) => item.id);
    const target = index + delta;
    if (target < 0 || target >= ids.length) return;
    const swapped = [...ids];
    [swapped[index], swapped[target]] = [swapped[target], swapped[index]];
    void applyReorder({
      set_id: detail.id,
      type: group[0]?.type,
      ordered_item_ids: swapped,
    });
  };

  const moveModule = (index: number, delta: number) => {
    if (!detail) return;
    const ids = detail.ap_modules.map((module) => module.id);
    const target = index + delta;
    if (target < 0 || target >= ids.length) return;
    const swapped = [...ids];
    [swapped[index], swapped[target]] = [swapped[target], swapped[index]];
    void applyReorder({ set_id: detail.id, ordered_module_ids: swapped });
  };

  const removeItems = (itemIds: string[]) => {
    if (!detail || itemIds.length === 0) return;
    openOp(itemIds.length > 1 ? `移出 ${itemIds.length} 张图片` : "移出组内图片", "asset_set.remove_items", {
      set_id: detail.id,
      item_ids: itemIds,
    });
  };

  const selectedItems = (detail?.normal_items ?? []).filter((item) => selected.has(item.id));
  const reorderSelected = (delta: number) => {
    if (!detail || selectedItems.length !== 1) return;
    const item = selectedItems[0];
    const group = groups.get(item.type) ?? [];
    const index = group.findIndex((entry) => entry.id === item.id);
    if (index < 0) return;
    moveItem(group, index, delta);
  };

  const assignAsins = () => {
    if (!detail) return;
    const parsed = newAsins
      .split(/[\s,，;；]+/)
      .map((item) => item.trim().toUpperCase())
      .filter(Boolean);
    const toAssign = parsed.filter((asin) => !detail.asins.includes(asin));
    if (toAssign.length === 0) {
      toast.push("没有需要新增的 ASIN", "info");
      return;
    }
    setAsinOpen(false);
    openOp("关联 ASIN", "asin.assign", { set_id: detail.id, asins: toAssign });
  };

  if (detailQuery.isLoading) {
    return (
      <section className="section section-pad detail-panel" data-testid="set-detail">
        <p className="muted">正在加载素材组详情…</p>
      </section>
    );
  }

  if (!detail) {
    const reason = detailQuery.isError
      ? errorMessage(detailQuery.error)
      : "素材组可能已被删除，或链接里的 ID 已失效";
    return (
      <section className="section section-pad detail-panel" data-testid="set-detail">
        <div className="banner warn" data-testid="detail-unavailable">
          无法打开该素材组：{reason}
        </div>
        <div className="flex" style={{ gap: 8 }}>
          <button type="button" className="btn" onClick={() => void detailQuery.refetch()} data-testid="detail-retry">
            重试
          </button>
          <button type="button" className="btn primary" onClick={onClose} data-testid="detail-back-to-list">
            返回素材组
          </button>
        </div>
      </section>
    );
  }

  const totalNormal = detail.normal_items.length;

  return (
    <section className="section section-pad detail-panel" data-testid="set-detail" data-set-id={detail.id}>
      <div className="detail-head">
        <div style={{ minWidth: 0 }}>
          <div className="kicker">SET DETAIL · 真实宽高比</div>
          <h2 data-testid="detail-title">
            <span className="mono">{detail.product.sku_code}</span> · {detail.product.product_name}
          </h2>
          <div className="meta-line">
            <span className="tag">场景：{detail.scene.name}</span>
            {detail.product.category_name ? <span className="tag">{detail.product.category_name}</span> : null}
            <span className="muted small">普通 {totalNormal} 张 · A+ {detail.ap_modules.length} 模块</span>
            <span className="muted tiny">revision {detail.revision}</span>
          </div>
          <div className="detail-asins" data-testid="detail-asins">
            <span className="small muted">当前 ASIN：</span>
            {detail.asins.length === 0 ? <span className="tag">未关联</span> : null}
            {detail.asins.map((asin) => (
              <span key={asin} className="tag blue mono">
                {asin}
                <button
                  type="button"
                  className="tag-x"
                  title="取消该 ASIN 关联"
                  onClick={() => openOp("取消 ASIN 关联", "asin.unassign", { set_id: detail.id, asins: [asin] })}
                >
                  ✕
                </button>
              </span>
            ))}
            <button type="button" className="btn sm soft" onClick={() => setAsinOpen(true)} data-testid="edit-asins">
              编辑 ASIN
            </button>
          </div>
        </div>
        <div className="page-actions">
          <button type="button" className="btn" onClick={onUpload} data-testid="detail-upload">
            ＋ 上传 / 归类
          </button>
          <button type="button" className="btn" onClick={() => setExportOpen(true)} data-testid="open-export">
            导出
          </button>
          <button type="button" className="btn" onClick={onOpenLayout} data-testid="detail-layout">
            布局设置
          </button>
          <button
            type="button"
            className="btn danger"
            onClick={() => openOp("删除素材组", "image_set.delete", { set_id: detail.id }, "确认删除")}
            data-testid="delete-set"
          >
            删除素材组
          </button>
          <button type="button" className="btn" onClick={onClose} data-testid="close-detail">
            关闭
          </button>
        </div>
      </div>

      <div className="detail-tabs" role="tablist" data-testid="detail-tabs">
        <button
          type="button"
          role="tab"
          className="btn sm"
          onClick={() => document.getElementById("detail-normal")?.scrollIntoView({ behavior: "smooth", block: "start" })}
          data-testid="detail-tab-normal"
        >
          主图与配图（{totalNormal}）
        </button>
        <button
          type="button"
          role="tab"
          className="btn sm"
          onClick={() => document.getElementById("detail-ap")?.scrollIntoView({ behavior: "smooth", block: "start" })}
          data-testid="detail-tab-ap"
        >
          A+（{detail.ap_modules.length} 模块）
        </button>
      </div>

      <div className="normal-head" id="detail-normal">
        <h3>普通图片（{totalNormal}）</h3>
        {selected.size > 0 ? (
          <div className="flex" data-testid="batch-bar">
            <span className="small">已选 {selected.size} 张</span>
            <button
              type="button"
              className="btn sm"
              disabled={selectedItems.length !== 1}
              onClick={() => reorderSelected(-1)}
              data-testid="batch-up"
            >
              上移
            </button>
            <button
              type="button"
              className="btn sm"
              disabled={selectedItems.length !== 1}
              onClick={() => reorderSelected(1)}
              data-testid="batch-down"
            >
              下移
            </button>
            <button type="button" className="btn sm danger" onClick={() => removeItems([...selected])} data-testid="batch-remove">
              批量移出
            </button>
            <button type="button" className="btn sm ghost" onClick={() => setSelected(new Set())}>
              清空选择
            </button>
          </div>
        ) : (
          <span className="small muted">图片按 display_width/display_height 展示，不裁切、不强制 1:1</span>
        )}
      </div>

      {ITEM_TYPE_ORDER.map((type) => {
        const group = groups.get(type) ?? [];
        if (group.length === 0) return null;
        return (
          <section key={type} className="detail-section" data-testid={`normal-section-${type}`}>
            <div className="section-title">
              <h4>
                {ITEM_TYPE_LABELS[type]}（{group.length}）
              </h4>
              <span className="small muted">按 sort_order 排序</span>
            </div>
            <div className="normal-grid" data-testid={`normal-grid-${type}`} style={gridStyle(viewDefaults.normal)}>
              {group.map((item, index) => (
                <ItemCard
                  key={item.id}
                  item={item}
                  index={index}
                  total={group.length}
                  selected={selected.has(item.id)}
                  onToggle={(checked) => toggleSelected(item.id, checked)}
                  onMove={(delta) => moveItem(group, index, delta)}
                  onReplace={() => setReplaceItem(item)}
                  onRemove={() => removeItems([item.id])}
                  onPreview={() =>
                    setReview({
                      items: detail.normal_items.map((entry) => ({
                        id: entry.id,
                        asset: entry.asset,
                        title: entry.title || entry.asset.original_name,
                      })),
                      index: detail.normal_items.findIndex((entry) => entry.id === item.id),
                    })
                  }
                />
              ))}
            </div>
          </section>
        );
      })}

      <section className="detail-section" id="detail-ap" data-testid="aplus-section">
        <div className="section-title">
          <h4>A+ 内容（{detail.ap_modules.length} 模块）</h4>
          <button
            type="button"
            className="btn sm"
            onClick={() => setStitchOpen(true)}
            disabled={detail.ap_modules.length === 0}
            data-testid="ap-stitch-open"
          >
            拼接预览
          </button>
          <button type="button" className="btn sm primary" onClick={() => setModuleCreateOpen(true)} data-testid="ap-create-module">
            ＋ 新建 A+ 模块
          </button>
        </div>
        {detail.ap_modules.length === 0 ? (
          <div className="empty-inline">暂无 A+ 模块；A+ 图片按模块顺序、PC / Mobile 双端独立展示。</div>
        ) : (
          <div className="ap-modules-grid" data-testid="ap-modules-grid" style={gridStyle(viewDefaults.ap)}>
            {detail.ap_modules.map((module, moduleIndex) => (
              <figure className="ap-module-card" key={module.id} data-testid={`ap-module-${module.id}`}>
                <div className="ap-module-head">
                  <strong data-testid="ap-module-title">{module.title}</strong>
                  <div className="flex">
                    <button
                      type="button"
                      className="btn sm ghost"
                      disabled={moduleIndex === 0}
                      onClick={() => moveModule(moduleIndex, -1)}
                      data-testid="ap-module-up"
                    >
                      ↑
                    </button>
                    <button
                      type="button"
                      className="btn sm ghost"
                      disabled={moduleIndex === detail.ap_modules.length - 1}
                      onClick={() => moveModule(moduleIndex, 1)}
                      data-testid="ap-module-down"
                    >
                      ↓
                    </button>
                    <button type="button" className="btn sm" onClick={() => setModuleRename(module)} data-testid="ap-rename">
                      改名
                    </button>
                    <button
                      type="button"
                      className="btn sm danger"
                      onClick={() => openOp("删除 A+ 模块", "ap_module.remove", { set_id: detail.id, module_id: module.id })}
                      data-testid="ap-remove"
                    >
                      删除
                    </button>
                  </div>
                </div>
                <div className="ap-module-ends" data-testid={`ap-module-ends-${module.id}`}>
                  <ApEnd device="pc" item={module.pc} onReplace={setReplaceItem} onRemove={(item) => removeItems([item.id])} onAdd={(device) => onAddApImage?.(module.id, device)} onPreview={() => setReview({ items: apReviewItems(), index: apReviewIndex(module.id, "pc") })} />
                  <ApEnd
                    device="mobile"
                    item={module.mobile}
                    onReplace={setReplaceItem}
                    onRemove={(item) => removeItems([item.id])}
                    onAdd={(device) => onAddApImage?.(module.id, device)}
                    onPreview={() => setReview({ items: apReviewItems(), index: apReviewIndex(module.id, "mobile") })}
                  />
                </div>
              </figure>
            ))}
          </div>
        )}
      </section>

      {op ? (
        <OperationDialog
          title={op.title}
          operation={op.operation}
          payload={op.payload}
          sharedScope={sharedScope}
          confirmLabel={op.confirmLabel}
          onClose={() => setOp(null)}
          onCommitted={handleCommitted}
        />
      ) : null}

      {replaceItem ? (
        <AssetPickerDialog
          title="选择替换图片"
          onClose={() => setReplaceItem(null)}
          onSelect={(asset) => {
            const item = replaceItem;
            setReplaceItem(null);
            openOp("替换组内图片", "asset_set.replace", {
              set_id: setId,
              item_id: item.id,
              new_asset_id: asset.id,
            });
          }}
        />
      ) : null}

      {exportOpen ? (
        <ExportDialog
          setId={detail.id}
          setLabel={`${detail.product.sku_code} · ${detail.scene.name}`}
          canApPc={canApPc}
          canApMobile={canApMobile}
          asins={detail.asins}
          apPcMissing={detail.ap_modules.filter((module) => !module.pc).length}
          apMobileMissing={detail.ap_modules.filter((module) => !module.mobile).length}
          onClose={() => setExportOpen(false)}
        />
      ) : null}

      {stitchOpen ? (
        <Modal
          title="A+ 拼接预览"
          subtitle="按模块顺序上下拼接，模拟亚马逊详情页的连续长图效果"
          onClose={() => setStitchOpen(false)}
          wide
          testId="ap-stitch-preview"
        >
          <div className="ap-stitch-columns">
            {(["pc", "mobile"] as const).map((device) => (
              <div className="ap-stitch-column" key={device}>
                <div className="ap-stitch-column-head">{device === "pc" ? "PC 端" : "移动端"}</div>
                {detail.ap_modules.map((module) => {
                  const end = device === "pc" ? module.pc : module.mobile;
                  return end ? (
                    <img
                      key={`${module.id}-${device}`}
                      className="ap-stitch-image"
                      src={`/api/v1/assets/${end.asset.id}/file`}
                      alt={`${module.title} · ${device === "pc" ? "PC" : "移动端"}`}
                      data-testid="ap-stitch-image"
                    />
                  ) : (
                    <div className="ap-stitch-missing" key={`${module.id}-${device}`}>
                      {module.title} · 缺{device === "pc" ? " PC" : "移动端"}
                    </div>
                  );
                })}
              </div>
            ))}
          </div>
        </Modal>
      ) : null}

      {review ? (
        <ImageReviewDialog
          items={review.items}
          index={review.index}
          onIndexChange={(next) => setReview({ items: review.items, index: next })}
          onClose={() => setReview(null)}
        />
      ) : null}

      {moduleCreateOpen ? (
        <TextPromptDialog
          title="新建 A+ 模块"
          label="模块标题"
          placeholder="例如：场景展示 / 卖点对比"
          confirmLabel="预演并确认"
          testId="ap-module-create-dialog"
          onCancel={() => setModuleCreateOpen(false)}
          onSubmit={(title) => {
            setModuleCreateOpen(false);
            openOp("新建 A+ 模块", "ap_module.create", { set_id: setId, title });
          }}
        />
      ) : null}

      {moduleRename ? (
        <TextPromptDialog
          title="A+ 模块改名"
          label="新的模块标题"
          initialValue={moduleRename.title}
          confirmLabel="预演并确认"
          testId="ap-module-rename-dialog"
          onCancel={() => setModuleRename(null)}
          onSubmit={(title) => {
            const module = moduleRename;
            setModuleRename(null);
            openOp("A+ 模块改名", "ap_module.rename", { set_id: setId, module_id: module.id, title });
          }}
        />
      ) : null}

      {asinOpen ? (
        <Modal
          title="编辑当前使用 ASIN"
          onClose={() => setAsinOpen(false)}
          small
          testId="asin-editor"
          footer={
            <>
              <span className="spacer" />
              <button type="button" className="btn" onClick={() => setAsinOpen(false)}>
                取消
              </button>
              <button type="button" className="btn primary" onClick={assignAsins} data-testid="asin-assign-submit">
                预演并确认
              </button>
            </>
          }
        >
          <p className="small muted">
            同一 SKU/场景下同一 ASIN 当前只指向一组；关联到其他组时会冲突并给出可读原因。
          </p>
          <div className="flex" style={{ margin: "10px 0" }}>
            {detail.asins.length === 0 ? <span className="tag">当前未关联</span> : null}
            {detail.asins.map((asin) => (
              <span key={asin} className="tag blue mono">
                {asin}
                <button
                  type="button"
                  className="tag-x"
                  onClick={() => {
                    setAsinOpen(false);
                    openOp("取消 ASIN 关联", "asin.unassign", { set_id: detail.id, asins: [asin] });
                  }}
                >
                  ✕
                </button>
              </span>
            ))}
          </div>
          <label className="field">
            <span>新增 ASIN（逗号/换行分隔，Amazon US 10 位）</span>
            <textarea
              rows={3}
              value={newAsins}
              onChange={(event) => setNewAsins(event.target.value)}
              placeholder="B0XXXXXXXX"
              data-testid="asin-input"
            />
          </label>
        </Modal>
      ) : null}
    </section>
  );
}
