import { useEffect, useMemo, useState } from "react";
import { errorMessage } from "../../api/client";
import type { FilterOptions } from "../../api/types";
import { apiRequest, ApiError } from "../../api/client";
import { uploadAssets } from "../../api/hooks";
import { Modal } from "../../components/Modal";
import { SkuPicker } from "../../components/SkuPicker";
import { useToast } from "../../components/Toast";

export interface AttachPrepared {
  operation: string;
  payload: Record<string, unknown>;
  title: string;
  asins: string[];
}

interface AttachDialogProps {
  products: { id: string; sku_code: string; product_name: string; category_id?: string; category_name?: string | null }[];
  scenes: FilterOptions["scenes"];
  defaultSkuId?: string;
  defaultSceneId?: string;
  /** 已有素材（从素材库/未归类选中批量归类）时提供，跳过上传步骤。 */
  existingAssets?: { asset_id: string }[];
  /** 从 A+ 缺端位置进入：锁定目标组、模块与端别，只允许补这一张。 */
  lock?: { setId: string; moduleId: string; device: "pc" | "mobile" } | null;
  onClose: () => void;
  onReady: (prepared: AttachPrepared) => void;
}

type TargetKind = "existing_set" | "new_set" | "new_scene";

const SCENE_NEW = "__new__";

interface SetCandidate {
  id: string;
  scene_name?: string;
  asins?: string[];
  item_counts?: { main?: number; extra?: number; ap?: number };
  ap_module_count?: number;
}

/**
 * 上传/归类：先明确目标（已有组 / 新组挂已有场景 / 新场景建组），
 * 上传只把文件放进库，随后用一次 `asset_set.attach_batch` 提交；
 * 取消不会创建场景、素材组或 A+ 模块（任务 2 原子性要求）。
 */
export function AttachDialog({
  products,
  scenes,
  defaultSkuId,
  defaultSceneId,
  existingAssets,
  lock,
  onClose,
  onReady,
}: AttachDialogProps) {
  const toast = useToast();
  const [targetKind, setTargetKind] = useState<TargetKind>(lock || defaultSceneId ? "existing_set" : "new_set");
  const [categoryId, setCategoryId] = useState("");
  const [skuId, setSkuId] = useState(defaultSkuId ?? "");
  const [candidates, setCandidates] = useState<SetCandidate[]>([]);
  const [loadingCandidates, setLoadingCandidates] = useState(false);
  const [selectedSetId, setSelectedSetId] = useState(lock?.setId ?? "");
  const [setQuery, setSetQuery] = useState("");
  const [sceneId, setSceneId] = useState(defaultSceneId ?? SCENE_NEW);
  const [newSceneName, setNewSceneName] = useState("");
  const [itemType, setItemType] = useState<"main" | "extra" | "ap">(lock ? "ap" : "extra");
  const [apDevice, setApDevice] = useState<"pc" | "mobile">(lock?.device ?? "pc");
  const [files, setFiles] = useState<FileList | null>(null);
  const [busy, setBusy] = useState(false);
  const [log, setLog] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [uploadedCount, setUploadedCount] = useState(0);
  type Row = {
    key: string;
    name: string;
    file: File;
    status: "pending" | "uploading" | "uploaded" | "failed";
    assetId?: string;
    message?: string;
  };
  const [queue, setQueue] = useState<Row[]>([]);
  /** A+ 批量映射：行 key → {module: "new" | 模块ID, device} */
  const [mapping, setMapping] = useState<Record<string, { module: string; device: "pc" | "mobile" }>>({});
  const [apModules, setApModules] = useState<{ id: string; title: string }[]>([]);
  /** 映射表的行来源：新上传用队列，批量归类用已选素材 */
  const mappingRows: { key: string; name: string }[] = existingAssets
    ? existingAssets.map((item) => ({ key: item.asset_id, name: `素材 ${item.asset_id.slice(0, 8)}` }))
    : queue.map((row) => ({ key: row.key, name: row.name }));

  const appendLog = (message: string) => setLog((current) => [...current, message]);

  /** 逐文件上传：每个文件独立状态，失败不影响成功项，便于只重试失败项。 */
  const uploadRows = async (rows: Row[]): Promise<Row[]> => {
    let current = rows;
    for (const row of rows) {
      setQueue((prev) => prev.map((item) => (item.key === row.key ? { ...item, status: "uploading" } : item)));
      let next: Row;
      try {
        const result = await uploadAssets([row.file], "unclassified");
        if (result.failed.length > 0) {
          next = { ...row, status: "failed", message: result.failed[0].message };
        } else {
          next = { ...row, status: "uploaded", assetId: result.asset_ids[0] };
        }
      } catch (error) {
        next = { ...row, status: "failed", message: errorMessage(error) };
      }
      current = current.map((item) => (item.key === row.key ? next : item));
      setQueue((prev) => prev.map((item) => (item.key === row.key ? next : item)));
    }
    return current;
  };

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

  // 目标为「已有组」时按 SKU 拉候选；只有一个候选自动选中
  useEffect(() => {
    if (targetKind !== "existing_set" || !skuId) {
      setCandidates([]);
      return;
    }
    let cancelled = false;
    setLoadingCandidates(true);
    apiRequest<{ items: SetCandidate[]; total: number }>(
      `/api/v1/image-sets?sku_id=${encodeURIComponent(skuId)}&limit=50`,
    )
      .then((data) => {
        if (cancelled) return;
        setCandidates(data.items);
        setSelectedSetId((current) => {
          if (current && data.items.some((item) => item.id === current)) return current;
          return data.items.length === 1 ? data.items[0].id : "";
        });
      })
      .catch(() => {
        if (!cancelled) setCandidates([]);
      })
      .finally(() => {
        if (!cancelled) setLoadingCandidates(false);
      });
    return () => {
      cancelled = true;
    };
  }, [targetKind, skuId]);

  useEffect(() => {
    if (targetKind !== "existing_set" || !selectedSetId) {
      setApModules([]);
      return;
    }
    let cancelled = false;
    void apiRequest<{ ap_modules?: { id: string; title: string }[] }>(`/api/v1/image-sets/${selectedSetId}`)
      .then((detail) => {
        if (!cancelled) setApModules(detail.ap_modules ?? []);
      })
      .catch(() => {
        if (!cancelled) setApModules([]);
      });
    return () => {
      cancelled = true;
    };
  }, [targetKind, selectedSetId]);

  const filteredCandidates = useMemo(() => {
    const term = setQuery.trim().toLowerCase();
    if (!term) return candidates;
    return candidates.filter((item) =>
      `${item.scene_name ?? ""} ${(item.asins ?? []).join(" ")}`.toLowerCase().includes(term),
    );
  }, [candidates, setQuery]);

  const handleClose = () => {
    if (uploadedCount > 0) {
      toast.push(`本次未归类。已上传的 ${uploadedCount} 张新图片可在「待归类」找到`, "info");
    }
    onClose();
  };

  const submit = async (skipFailed = false) => {
    setError(null);
    // 缺端补图 / 指定目标组时，目标由锁定的组决定，不需要 SKU
    if (!skuId && targetKind !== "existing_set") {
      setError("请先选择 SKU");
      return;
    }
    if (targetKind === "existing_set" && !selectedSetId) {
      setError("请选择目标素材组");
      return;
    }
    if (targetKind === "new_set" && !sceneId) {
      setError("请选择场景");
      return;
    }
    if (targetKind === "new_scene" && newSceneName.trim() === "") {
      setError("请输入新场景名称");
      return;
    }
    if (!existingAssets && (!files || files.length === 0)) {
      setError("请选择要上传的图片文件");
      return;
    }
    setBusy(true);
    try {
      let assetIds = (existingAssets ?? []).map((item) => item.asset_id);
      if (!existingAssets) {
        const pending = queue.filter((row) => row.status !== "uploaded");
        const settled = pending.length > 0 ? await uploadRows(pending) : queue;
        const done = settled.filter((row) => row.status === "uploaded" && row.assetId);
        const broken = settled.filter((row) => row.status === "failed");
        assetIds = done.map((row) => row.assetId as string);
        setUploadedCount(assetIds.length);
        if (broken.length > 0) {
          setError(
            assetIds.length > 0
              ? `有 ${broken.length} 个文件上传失败：可只重试失败项，或仅用已成功的 ${assetIds.length} 张继续。`
              : `全部 ${broken.length} 个文件上传失败，请检查后重试。`,
          );
          if (!skipFailed) return;
        }
        appendLog(`上传成功 ${assetIds.length} 张（待归类）`);
      }

      const target =
        targetKind === "existing_set"
          ? { kind: "existing_set", set_id: selectedSetId }
          : targetKind === "new_set"
            ? { kind: "new_set", scene_id: sceneId }
            : { kind: "new_scene", sku_id: skuId, scene_name: newSceneName.trim() };

      const uploadedRows: { key: string; assetId: string }[] = existingAssets
        ? mappingRows.map((row) => ({ key: row.key, assetId: row.key }))
        : queue
            .filter((row) => row.status === "uploaded" && row.assetId)
            .map((row) => ({ key: row.key, assetId: row.assetId as string }));
      const assets = isAp
        ? assetIds.map((assetId, index) => {
            if (lock) return { asset_id: assetId, type: "ap", device: apDevice, module_id: lock.moduleId };
            const row = uploadedRows[index];
            const choice = row ? mapping[row.key] : undefined;
            const device = choice?.device ?? apDevice;
            const moduleRef = choice?.module ?? "new";
            return moduleRef === "new"
              ? { asset_id: assetId, type: "ap", device, module_key: `new-${index + 1}` }
              : { asset_id: assetId, type: "ap", device, module_id: moduleRef };
          })
        : assetIds.map((assetId) => ({ asset_id: assetId, type: itemType }));

      const payload: Record<string, unknown> = { target, assets };
      if (isAp && !lock) {
        const keys = new Set(
          assets
            .map((entry) => (entry as { module_key?: string }).module_key)
            .filter((key): key is string => Boolean(key)),
        );
        payload.new_modules = [...keys].map((key, index) => ({ key, title: `A+模块${index + 1}` }));
      }

      const currentSet = candidates.find((item) => item.id === selectedSetId);
      // 缺端补图：目标是已知组+模块+端别，走单条 attach（不需要组合目标与新模块）
      const lockedPayload = lock
        ? {
            set_id: lock.setId,
            assets: assetIds.map((assetId) => ({
              asset_id: assetId,
              type: "ap",
              device: lock.device,
              module_id: lock.moduleId,
            })),
          }
        : payload;
      onReady({
        operation: lock ? "asset_set.attach" : "asset_set.attach_batch",
        payload: lockedPayload,
        title: lock ? "补齐 A+ 端别图片" : targetKind === "existing_set" ? "加入现有素材组" : "新建素材组并归类",
        asins: currentSet?.asins ?? [],
      });
    } catch (caught) {
      if (caught instanceof ApiError) setError(`${caught.message}（${caught.code}）`);
      else setError(errorMessage(caught));
      toast.push("上传失败，请检查错误信息", "error");
    } finally {
      setBusy(false);
    }
  };

  /** 不做任何登记：把选中的文件直接放进「未归类」，以后随时可以归类。 */
  const uploadWithoutRegister = async () => {
    if (!files || files.length === 0) {
      setError("请选择要上传的图片文件");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const result = await uploadAssets(Array.from(files), "unclassified");
      if (result.failed.length > 0) {
        setError(`有 ${result.failed.length} 个文件上传失败：${result.failed[0].message}`);
        return;
      }
      toast.push(`已上传 ${result.items.length} 张到「未归类」，之后可在那里随时归类`);
      onClose();
    } catch (caught) {
      if (caught instanceof ApiError) setError(`${caught.message}（${caught.code}）`);
      else setError(errorMessage(caught));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      title={existingAssets ? "归类已选素材" : "上传 / 归类图片"}
      subtitle={existingAssets ? `${existingAssets.length} 张已选素材` : "支持多文件"}
      onClose={handleClose}
      wide
      testId="attach-dialog"
      footer={
        <>
          <span className="spacer" />
          <button type="button" className="btn" onClick={handleClose} disabled={busy}>
            取消
          </button>
          {!existingAssets && !lock ? (
            <button
              type="button"
              className="btn soft"
              onClick={() => void uploadWithoutRegister()}
              disabled={busy}
              data-testid="attach-quick-upload"
            >
              先存到「未归类」，不登记
            </button>
          ) : null}
          <button type="button" className="btn primary" onClick={() => void submit()} disabled={busy} data-testid="attach-submit">
            {busy ? "处理中…" : "下一步：预演归类"}
          </button>
        </>
      }
    >
      <div className="form-grid">
        <div className="form-row">
          <label className="field">
            <span>目标</span>
            <select
              className="select"
              value={targetKind}
              disabled={Boolean(lock)}
              onChange={(event) => setTargetKind(event.target.value as TargetKind)}
              data-testid="attach-target-kind"
            >
              <option value="existing_set">已有素材组</option>
              <option value="new_set">新建素材组（挂已有场景）</option>
              <option value="new_scene">新建场景 + 素材组</option>
            </select>
          </label>
          <label className="field">
            <span>品类（缩小 SKU 范围）</span>
            <select
              className="select"
              value={categoryId}
              onChange={(event) => {
                setCategoryId(event.target.value);
                setSkuId("");
                setSelectedSetId("");
              }}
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
              onClear={() => {
                setSkuId("");
                setSelectedSetId("");
              }}
              onSelect={(item) => {
                setSkuId(item.id);
                setSelectedSetId("");
                setSceneId(SCENE_NEW);
              }}
              placeholder="输入 SKU 或产品名（可滚动浏览全部）"
              inputTestId="attach-sku-input"
              wrapTestId="attach-sku"
            />
          </div>
        </div>

        {targetKind === "existing_set" ? (
          <div className="field">
            <span>目标素材组{loadingCandidates ? "（加载中…）" : ""}</span>
            <input
              className="input"
              placeholder="按场景名或 ASIN 过滤候选"
              value={setQuery}
              onChange={(event) => setSetQuery(event.target.value)}
              data-testid="attach-set-search"
              style={{ marginBottom: 6 }}
            />
            <select
              className="select"
              value={selectedSetId}
              onChange={(event) => setSelectedSetId(event.target.value)}
              data-testid="attach-set-select"
            >
              <option value="">请选择素材组</option>
              {filteredCandidates.map((item) => (
                <option key={item.id} value={item.id}>
                  {(item.scene_name ?? "未命名场景") +
                    `（普通 ${(item.item_counts?.main ?? 0) + (item.item_counts?.extra ?? 0)} · A+ ${item.ap_module_count ?? 0}${(item.asins ?? []).length ? ` · ASIN ${(item.asins ?? []).join("、")}` : " · 未关联 ASIN"}）`}
                </option>
              ))}
            </select>
            {candidates.length === 0 && !loadingCandidates ? (
              <span className="small muted">该 SKU 下还没有素材组，请改用「新建」目标。</span>
            ) : null}
          </div>
        ) : null}

        {targetKind !== "existing_set" ? (
          <div className="form-row">
            {targetKind === "new_set" ? (
              <label className="field">
                <span>场景</span>
                <select className="select" value={sceneId} onChange={(event) => setSceneId(event.target.value)} data-testid="attach-scene" disabled={!skuId}>
                  <option value={SCENE_NEW}>请选择场景</option>
                  {skuScenes.map((scene) => (
                    <option key={scene.id} value={scene.id}>
                      {scene.name}（{scene.set_count} 组）
                    </option>
                  ))}
                </select>
              </label>
            ) : (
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
            )}
          </div>
        ) : null}

        <div className="form-row">
          <label className="field">
            <span>图片类型</span>
            <select className="select" value={itemType} disabled={Boolean(lock)} onChange={(event) => setItemType(event.target.value as typeof itemType)} data-testid="attach-type">
              <option value="main">主图</option>
              <option value="extra">配图</option>
              <option value="ap">A+ 图</option>
            </select>
          </label>
          {isAp ? (
            <span className="small muted" data-testid="ap-preset-hint" style={{ flexBasis: "100%" }}>
              常用尺寸：PC 端 1464×600、移动端 1200×900 为团队预设；上传后按原图比例完整保留，不会被裁切。
            </span>
          ) : null}
          {isAp ? (
            <label className="field">
              <span>A+ 端别</span>
              <select className="select" value={apDevice} disabled={Boolean(lock)} onChange={(event) => setApDevice(event.target.value as "pc" | "mobile")} data-testid="attach-ap-device">
                <option value="pc">PC 端</option>
                <option value="mobile">移动端</option>
              </select>
            </label>
          ) : null}
        </div>

        {!existingAssets ? (
          <label className="field">
            <span>图片文件（PNG/JPEG/WebP，可多选）</span>
            <input
              type="file"
              multiple
              accept="image/png,image/jpeg,image/webp"
              onChange={(event) => {
                const selected = Array.from(event.target.files ?? []);
                setFiles(event.target.files);
                setQueue(
                  selected.map((file, index) => ({
                    key: `${index}-${file.name}-${file.lastModified}`,
                    name: file.name,
                    file,
                    status: "pending",
                  })),
                );
              }}
              data-testid="attach-files"
            />
          </label>
        ) : null}
      </div>
      {isAp && !lock && mappingRows.length > 0 ? (
        <div className="upload-queue" data-testid="ap-mapping">
          <table className="data-table compact">
            <thead>
              <tr>
                <th>文件</th>
                <th>目标模块</th>
                <th>端别</th>
              </tr>
            </thead>
            <tbody>
              {mappingRows.map((row) => {
                const choice = mapping[row.key] ?? { module: "new", device: apDevice };
                return (
                  <tr key={row.key} data-testid="ap-mapping-row">
                    <td className="small">{row.name}</td>
                    <td>
                      <select
                        className="select"
                        value={choice.module}
                        onChange={(event) =>
                          setMapping((prev) => ({ ...prev, [row.key]: { ...choice, module: event.target.value } }))
                        }
                        data-testid={`ap-map-module-${row.key}`}
                      >
                        <option value="new">＋ 新建模块</option>
                        {apModules.map((module) => (
                          <option key={module.id} value={module.id}>
                            {module.title}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td>
                      <select
                        className="select"
                        value={choice.device}
                        onChange={(event) =>
                          setMapping((prev) => ({
                            ...prev,
                            [row.key]: { ...choice, device: event.target.value as "pc" | "mobile" },
                          }))
                        }
                        data-testid={`ap-map-device-${row.key}`}
                      >
                        <option value="pc">PC</option>
                        <option value="mobile">移动端</option>
                      </select>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : null}

      {queue.length > 0 ? (
        <div className="upload-queue" data-testid="upload-queue">
          <table className="data-table compact">
            <thead>
              <tr>
                <th>文件</th>
                <th>状态</th>
                <th>说明</th>
              </tr>
            </thead>
            <tbody>
              {queue.map((row) => (
                <tr key={row.key} data-testid="upload-row" data-status={row.status}>
                  <td className="small">{row.name}</td>
                  <td className="small">
                    {row.status === "uploaded"
                      ? "已上传"
                      : row.status === "failed"
                        ? "失败"
                        : row.status === "uploading"
                          ? "上传中…"
                          : "待上传"}
                  </td>
                  <td className="small muted">{row.message ?? ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="flex" style={{ gap: 8, marginTop: 6 }}>
            <button
              type="button"
              className="btn sm"
              disabled={busy || queue.every((row) => row.status !== "failed")}
              onClick={async () => {
                setError(null);
                setBusy(true);
                try {
                  await uploadRows(queue.filter((row) => row.status === "failed"));
                } finally {
                  setBusy(false);
                }
              }}
              data-testid="upload-retry-failed"
            >
              只重试失败项
            </button>
            <button
              type="button"
              className="btn sm soft"
              disabled={busy || queue.filter((row) => row.status === "uploaded").length === 0}
              onClick={() => void submit(true)}
              data-testid="upload-continue-success"
            >
              仅用已成功的 {queue.filter((row) => row.status === "uploaded").length} 张继续
            </button>
          </div>
        </div>
      ) : null}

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
