import { useMemo, useState } from "react";
import { errorMessage } from "../../api/client";
import type { FilterOptions } from "../../api/types";
import { commitOperation, createImageSet, createScene, previewOperation, uploadAssets } from "../../api/hooks";
import { ApiError, apiRequest } from "../../api/client";
import { Modal } from "../../components/Modal";
import { SkuPicker } from "../../components/SkuPicker";
import { useToast } from "../../components/Toast";

export interface AttachAsset {
  asset_id: string;
  type: "main" | "extra" | "other" | "ap";
  module_id?: string | null;
  device?: "pc" | "mobile" | null;
}

interface AttachDialogProps {
  products: { id: string; sku_code: string; product_name: string; category_id?: string; category_name?: string | null }[];
  scenes: FilterOptions["scenes"];
  defaultSkuId?: string;
  defaultSceneId?: string;
  /** 已有素材（从素材库/未归类选中批量归类）时提供，跳过滤上传步骤。 */
  existingAssets?: AttachAsset[];
  onClose: () => void;
  onReady: (prepared: { setId: string; asins: string[]; assets: AttachAsset[] }) => void;
}

const SCENE_NEW = "__new__";

/**
 * 上传/归类图片：品类 → SKU → 场景（可新建）→ 图片类型（主图/配图/A+/其他）→ 上传 →
 * 找到/创建素材组 → 交给上层用 asset_set.attach 预演/提交。
 *
 * A+ 说明（依据用户实测反馈）：A+ 必须落在「模块 + 端别（PC/移动）」上，
 * 因此选择 A+ 时先确定模块名与端别；模块不存在则先创建（同样走预演→提交）。
 * 场景名是使用场景（车库架/枪柜/书架），主图/A+ 属于图片类型，不要混用。
 */
export function AttachDialog({
  products,
  scenes,
  defaultSkuId,
  defaultSceneId,
  existingAssets,
  onClose,
  onReady,
}: AttachDialogProps) {
  const toast = useToast();
  const [categoryId, setCategoryId] = useState("");
  const [skuId, setSkuId] = useState(defaultSkuId ?? "");
  const [sceneId, setSceneId] = useState(defaultSceneId ?? SCENE_NEW);
  const [newSceneName, setNewSceneName] = useState("");
  const [itemType, setItemType] = useState<AttachAsset["type"]>("extra");
  const [apDevice, setApDevice] = useState<"pc" | "mobile">("pc");
  const [files, setFiles] = useState<FileList | null>(null);
  const [busy, setBusy] = useState(false);
  const [log, setLog] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);

  const appendLog = (message: string) => setLog((current) => [...current, message]);

  const categories = useMemo(() => {
    const seen = new Map<string, string>();
    for (const product of products) {
      if (product.category_id && !seen.has(product.category_id)) {
        seen.set(product.category_id, product.category_name ?? product.category_id);
      }
    }
    return [...seen.entries()].map(([id, name]) => ({ id, name }));
  }, [products]);

  const skuItems = useMemo(
    () => (categoryId ? products.filter((product) => product.category_id === categoryId) : products),
    [products, categoryId],
  );

  const skuScenes = skuId ? scenes.filter((scene) => scene.sku_id === skuId) : [];

  const isAp = itemType === "ap";

  const submit = async () => {
    setError(null);
    if (!skuId) {
      setError("请先选择 SKU");
      return;
    }
    if (!existingAssets && (!files || files.length === 0)) {
      setError("请选择要上传的图片文件");
      return;
    }
    if (sceneId === SCENE_NEW && newSceneName.trim() === "") {
      setError("请输入新场景名称，或选择一个已有场景");
      return;
    }
    setBusy(true);
    try {
      let assets: AttachAsset[] = existingAssets ?? [];
      if (!existingAssets && files) {
        appendLog(`上传 ${files.length} 个文件（initial_status=library）…`);
        const upload = await uploadAssets(files, "library");
        if (upload.failed.length > 0) {
          throw new Error(
            `有 ${upload.failed.length} 个文件上传失败：${upload.failed
              .map((item) => `${item.file_name}（${item.message}）`)
              .join("；")}`,
          );
        }
        assets = upload.asset_ids.map((assetId) => ({ asset_id: assetId, type: itemType }));
        appendLog(`上传成功 ${upload.asset_ids.length} 张`);
      }

      let resolvedSceneId = sceneId;
      if (sceneId === SCENE_NEW) {
        appendLog(`创建场景「${newSceneName.trim()}」…`);
        const scene = await createScene(skuId, newSceneName.trim());
        resolvedSceneId = scene.id;
      }

      appendLog("查找该场景下的素材组…");
      const existing = await apiRequest<{ items: { id: string; asins: string[] }[]; total: number }>(
        `/api/v1/image-sets?scene_id=${encodeURIComponent(resolvedSceneId)}&limit=1`,
      );
      let setId: string;
      let asins: string[];
      if (existing.items.length > 0) {
        setId = existing.items[0].id;
        asins = existing.items[0].asins;
        appendLog("已找到现有素材组，将追加图片");
      } else {
        const created = await createImageSet(resolvedSceneId);
        setId = created.id;
        asins = created.asins;
        appendLog("已创建新素材组");
      }

      if (isAp) {
        // A+ 不暴露"模块"概念：按顺序自动编号（A+1、A+2…），同端已有图则排到下一个序号，
        // 因此不会出现"同模块同端重复"冲突；另一端上传时按同一顺序自动配对。
        type ApModule = { id: string; title: string; pc: unknown; mobile: unknown };
        const readModules = async (): Promise<ApModule[]> => {
          const detail = await apiRequest<{ ap_modules: ApModule[] }>(`/api/v1/image-sets/${setId}`);
          return detail.ap_modules;
        };
        let modules = await readModules();
        // 本轮已分配出去的模块 ID：服务器要等 attach 提交后才记录占用，
        // 回读会把它们仍看作空位，导致同一个模块的同一端被分配两次，
        // 提交时报「同模块同端重复」(DUPLICATE_AP_POSITION)。
        const reserved = new Set<string>();
        // 编号从现有 A+n 的最大值继续，避免与历史模块重名导致定位到已占用的端
        let counter = modules.reduce((max, module) => {
          const matched = /^A\+(\d+)$/.exec(module.title);
          return matched ? Math.max(max, Number(matched[1])) : max;
        }, 0);
        const assigned: AttachAsset[] = [];
        for (const asset of assets) {
          let slot = modules.find((module) => !module[apDevice] && !reserved.has(module.id));
          if (!slot) {
            counter += 1;
            const title = `A+${counter}`;
            appendLog(`自动创建 A+ 位置 ${title}（${apDevice === "pc" ? "PC" : "移动"}端）…`);
            const preview = await previewOperation("ap_module.create", { set_id: setId, title });
            if (!preview.can_apply) {
              const reason = preview.conflicts.map((item) => item.message).join("；") || "预演未通过";
              throw new Error(`无法创建 A+ 位置：${reason}`);
            }
            const committed = await commitOperation(preview.plan_id);
            const createdId = String((committed.result as { module_id?: unknown }).module_id ?? "");
            modules = await readModules();
            slot = createdId
              ? modules.find((module) => module.id === createdId)
              : modules.find((module) => module.title === title && !reserved.has(module.id));
            if (!slot) throw new Error("A+ 位置创建后未能定位");
          }
          reserved.add(slot.id);
          assigned.push({ asset_id: asset.asset_id, type: "ap", module_id: slot.id, device: apDevice });
        }
        assets = assigned;
      }

      onReady({ setId, asins, assets });
    } catch (caught) {
      if (caught instanceof ApiError) setError(`${caught.message}（${caught.code}）`);
      else setError(errorMessage(caught));
      toast.push("上传/归类失败，请检查错误信息", "error");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      title={existingAssets ? "归类已选素材" : "上传 / 归类图片"}
      subtitle={existingAssets ? `${existingAssets.length} 张已选素材` : "支持多文件"}
      onClose={onClose}
      wide
      testId="attach-dialog"
      footer={
        <>
          <span className="spacer" />
          <button type="button" className="btn" onClick={onClose} disabled={busy}>
            取消
          </button>
          <button type="button" className="btn primary" onClick={() => void submit()} disabled={busy} data-testid="attach-submit">
            {busy ? "处理中…" : "下一步：预演加入"}
          </button>
        </>
      }
    >
      {existingAssets ? (
        <div className="notice" data-testid="attach-existing-count">
          将为已选的 {existingAssets.length} 张素材创建/追加到素材组，类型默认「{typeLabel(itemType)}」。
        </div>
      ) : null}
      <div className="form-grid">
        <div className="form-row">
          <label className="field">
            <span>品类（用于缩小 SKU 范围）</span>
            <select
              className="select"
              value={categoryId}
              onChange={(event) => {
                setCategoryId(event.target.value);
                setSkuId("");
              }}
              data-testid="attach-category"
            >
              <option value="">全部品类</option>
              {categories.map((category) => (
                <option key={category.id} value={category.id}>
                  {category.name}
                </option>
              ))}
            </select>
          </label>
          <div className="field">
            <span>目标 SKU</span>
            <SkuPicker
              items={skuItems}
              selectedLabel={(() => {
                const product = products.find((item) => item.id === skuId);
                return product ? `${product.sku_code} · ${product.product_name}` : null;
              })()}
              onClear={() => setSkuId("")}
              onSelect={(item) => {
                setSkuId(item.id);
                setSceneId(SCENE_NEW);
              }}
              placeholder="输入 SKU 或产品名（可滚动浏览全部）"
              inputTestId="attach-sku-input"
              wrapTestId="attach-sku"
            />
          </div>
          <label className="field">
            <span>目标场景</span>
            <select
              className="select"
              value={sceneId}
              onChange={(event) => setSceneId(event.target.value)}
              data-testid="attach-scene"
              disabled={!skuId}
            >
              <option value={SCENE_NEW}>＋ 新建场景…</option>
              {skuScenes.map((scene) => (
                <option key={scene.id} value={scene.id}>
                  {scene.name}（{scene.set_count} 组）
                </option>
              ))}
            </select>
          </label>
          {sceneId === SCENE_NEW ? (
            <label className="field">
              <span>新场景名称</span>
              <input
                className="input"
                value={newSceneName}
                placeholder="例如：车库架 / 枪柜 / 书架"
                onChange={(event) => setNewSceneName(event.target.value)}
                data-testid="attach-new-scene"
              />
            </label>
          ) : null}
          <label className="field">
            <span>图片类型</span>
            <select className="select" value={itemType} onChange={(event) => setItemType(event.target.value as AttachAsset["type"])} data-testid="attach-type">
              <option value="main">主图</option>
              <option value="extra">配图</option>
              <option value="ap">A+ 图</option>
              
            </select>
          </label>
          {isAp ? (
            <>
              <label className="field">
                <span>A+ 端别</span>
                <select className="select" value={apDevice} onChange={(event) => setApDevice(event.target.value as "pc" | "mobile")} data-testid="attach-ap-device">
                  <option value="pc">PC 端</option>
                  <option value="mobile">移动端</option>
                </select>
              </label>
              <div className="notice small">
                A+ 按顺序自动编号（A+1、A+2…），同端已有图会自动排到下一个编号，无需命名；
                另一端再上传一次即可按相同顺序配对。
              </div>
            </>
          ) : null}
        </div>
        {!existingAssets ? (
          <label className="field">
            <span>图片文件（PNG/JPEG/WebP，可多选）</span>
            <input
              type="file"
              multiple
              accept="image/png,image/jpeg,image/webp"
              onChange={(event) => setFiles(event.target.files)}
              data-testid="attach-files"
            />
          </label>
        ) : null}
      </div>
      {log.length > 0 ? (
        <div className="upload-log small muted" data-testid="attach-log">
          {log.map((line, index) => (
            <div key={index}>· {line}</div>
          ))}
        </div>
      ) : null}
      {error ? (
        <div className="notice error" style={{ marginTop: 10 }} data-testid="attach-error">
          {error}
        </div>
      ) : null}
    </Modal>
  );
}

function typeLabel(type: AttachAsset["type"]): string {
  if (type === "main") return "主图";
  if (type === "extra") return "配图";
  if (type === "ap") return "A+ 图";
  return "其他";
}
