import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { errorMessage } from "../api/client";
import { commitOperation, previewOperation } from "../api/hooks";
import type { OperationCommit, OperationPreview } from "../api/types";

export interface SharedScope {
  asins: string[];
  /** 当前操作的目标组（用于提示）。 */
  setLabel?: string;
}

interface OperationDialogProps {
  title: string;
  operation: string;
  payload: Record<string, unknown>;
  onClose: () => void;
  onCommitted: (commit: OperationCommit) => void;
  /** 共享组（>1 ASIN）时提供，用于要求用户明确 all / split。 */
  sharedScope?: SharedScope | null;
  testId?: string;
  confirmLabel?: string;
}

const TYPE_LABELS: Record<string, string> = {
  main: "主图",
  extra: "配图",
  ap: "A+ 图",
  other: "其他图",
};

const OPERATION_VERBS: Record<string, string> = {
  "asset_set.replace": "替换",
  "asset_set.attach": "添加",
  "asset_set.remove_items": "移出",
  "asset_set.reorder": "调整顺序",
  "ap_module.create": "新建 A+ 模块",
  "ap_module.rename": "重命名 A+ 模块",
  "ap_module.remove": "删除 A+ 模块",
  "asin.assign": "关联 ASIN",
  "asin.unassign": "解除 ASIN",
  "asset.set_status": "修改状态",
  "trash.restore": "恢复",
};

function conflictsOf(error: unknown): { code: string; message: string; details?: unknown }[] {
  if (!error || typeof error !== "object") return [];
  const candidate = error as { code?: string; message?: string; details?: unknown };
  if (typeof candidate.message !== "string") return [];
  return [{ code: candidate.code ?? "ERROR", message: candidate.message, details: candidate.details }];
}

function itemTypeOf(payload: Record<string, unknown>): string {
  const direct = payload.type;
  if (typeof direct === "string") return TYPE_LABELS[direct] ?? "";
  const assets = payload.assets;
  if (Array.isArray(assets) && assets.length > 0) {
    const first = assets[0] as { type?: unknown };
    if (typeof first?.type === "string") return TYPE_LABELS[first.type] ?? "";
  }
  return "";
}

/**
 * 统一「预演 → 确认提交」对话框（所有域写操作共用）。
 *
 * 任务 1 要求（方案 §3.1）：
 * - 共享组必须先明确范围：修改全部 N 个 ASIN ／ 仅修改所选 ASIN（至少 1 个且不能全选）；
 * - 预览绑定当次输入：任一项改动立刻作废旧预览并禁用提交；乱序返回只接受最新请求；
 * - 提交按钮说明业务结果；提交中冻结范围与按钮，防连击。
 */
export function OperationDialog({
  title,
  operation,
  payload,
  onClose,
  onCommitted,
  sharedScope,
  testId = "op-dialog",
  confirmLabel = "确认提交",
}: OperationDialogProps) {
  const sharedAsins = sharedScope?.asins ?? [];
  const isShared = sharedAsins.length > 1;
  const [policy, setPolicy] = useState<"" | "all" | "split">("");
  const [selectedAsins, setSelectedAsins] = useState<string[]>([]);
  const [preview, setPreview] = useState<OperationPreview | null>(null);
  const [previewError, setPreviewError] = useState<unknown>(null);
  const [previewing, setPreviewing] = useState(false);
  const [committing, setCommitting] = useState(false);
  const [commitError, setCommitError] = useState<unknown>(null);
  const autoPreviewed = useRef(false);
  /** 预览结果绑定的输入签名；与当前签名不一致时不允许提交。 */
  const previewSignature = useRef<string | null>(null);
  /** 请求序号：只接受最新一次预演响应。 */
  const requestSeq = useRef(0);
  const committingRef = useRef(false);

  const splitValid = selectedAsins.length >= 1 && selectedAsins.length < sharedAsins.length;

  const effectivePayload = useMemo(() => {
    if (!isShared || !policy) return payload;
    const scoped: Record<string, unknown> = { ...payload, shared_policy: policy };
    if (policy === "split") scoped.selected_asins = selectedAsins;
    return scoped;
  }, [payload, isShared, policy, selectedAsins]);

  /** 当前输入的稳定签名：任何业务输入变化都会产生新签名。 */
  const signature = useMemo(
    () => JSON.stringify({ operation, payload: effectivePayload }),
    [operation, effectivePayload],
  );

  /** 允许预演的前提：共享组必须已明确合法范围。 */
  const scopeResolved = !isShared || policy === "all" || (policy === "split" && splitValid);
  const stale = preview !== null && previewSignature.current !== signature;

  // 输入一变立刻作废旧预览（并让在途请求失效），避免用旧计划提交
  useEffect(() => {
    requestSeq.current += 1;
    previewSignature.current = null;
    setPreview(null);
    setPreviewError(null);
    setCommitError(null);
  }, [signature]);

  const runPreview = useCallback(async () => {
    if (!scopeResolved) return;
    const seq = (requestSeq.current += 1);
    setPreviewing(true);
    setPreviewError(null);
    setCommitError(null);
    try {
      const data = await previewOperation(operation, effectivePayload);
      if (seq !== requestSeq.current) return; // 乱序返回：丢弃旧响应
      previewSignature.current = signature;
      setPreview(data);
    } catch (error) {
      if (seq !== requestSeq.current) return;
      setPreview(null);
      setPreviewError(error);
    } finally {
      if (seq === requestSeq.current) setPreviewing(false);
    }
  }, [operation, effectivePayload, scopeResolved, signature]);

  useEffect(() => {
    if (autoPreviewed.current) return;
    if (!scopeResolved) return;
    autoPreviewed.current = true;
    void runPreview();
  }, [runPreview, scopeResolved]);

  const handleCommit = async () => {
    if (committingRef.current) return;
    if (!preview?.can_apply || previewSignature.current !== signature) return;
    committingRef.current = true;
    setCommitting(true);
    setCommitError(null);
    try {
      const result = await commitOperation(preview.plan_id);
      onCommitted(result);
      onClose();
    } catch (error) {
      setCommitError(error);
      // 计划过期或关联已变：作废旧预览，要求重新核对
      previewSignature.current = null;
      setPreview(null);
    } finally {
      committingRef.current = false;
      setCommitting(false);
    }
  };

  const hardConflicts = (preview?.conflicts ?? []).filter((conflict) => conflict.severity !== "warning");
  const warnings = (preview?.conflicts ?? []).filter((conflict) => conflict.severity === "warning");
  const affectedAsins = preview?.affected_asins ?? [];

  const commitLabelText = useMemo(() => {
    if (!preview) return confirmLabel;
    const verb = OPERATION_VERBS[operation] ?? "执行";
    const typeLabel = itemTypeOf(payload);
    const scopeText =
      isShared && policy === "all"
        ? `全部 ${sharedAsins.length} 个 ASIN`
        : affectedAsins.length > 0
          ? `${affectedAsins.length} 个 ASIN`
          : "当前素材组";
    const prefix = preview.split_required ? "仅" : "";
    const suffix = typeLabel ? ` 的${typeLabel}` : "";
    return `${prefix}${verb} ${scopeText}${suffix}`;
  }, [preview, operation, payload, affectedAsins.length, confirmLabel, isShared, policy, sharedAsins.length]);

  return (
    <div className="modal-backdrop" role="presentation">
      <div className="modal" role="dialog" aria-modal="true" aria-label={title} data-testid={testId}>
        <div className="modal-head">
          <h2>{title}</h2>
          <span className="badge blue mono">{operation}</span>
          <button type="button" className="btn sm ghost" onClick={onClose} aria-label="关闭">
            ✕
          </button>
        </div>
        <div className="modal-body">
          {isShared ? (
            <div className="shared-scope" data-testid="shared-scope">
              <div className="banner warn" style={{ marginBottom: 10 }}>
                该素材组被 {sharedAsins.length} 个 ASIN 共享
                {sharedScope?.setLabel ? `（${sharedScope.setLabel}）` : ""}。修改前必须明确影响范围：
              </div>
              <label className="check">
                <input
                  type="radio"
                  name="shared-policy"
                  value="all"
                  checked={policy === "all"}
                  disabled={committing}
                  onChange={() => setPolicy("all")}
                  data-testid="shared-policy-all"
                />
                修改全部 {sharedAsins.length} 个 ASIN（{sharedAsins.join("、")}）
              </label>
              <label className="check">
                <input
                  type="radio"
                  name="shared-policy"
                  value="split"
                  checked={policy === "split"}
                  disabled={committing}
                  onChange={() => setPolicy("split")}
                  data-testid="shared-policy-split"
                />
                仅修改所选 ASIN（复制本组后只改选中的，其余保持原组）
              </label>
              {policy === "split" ? (
                <div className="shared-options">
                  {sharedAsins.map((asin) => (
                    <label key={asin} className="check">
                      <input
                        type="checkbox"
                        checked={selectedAsins.includes(asin)}
                        disabled={committing}
                        onChange={(event) =>
                          setSelectedAsins((current) =>
                            event.target.checked ? [...current, asin] : current.filter((item) => item !== asin),
                          )
                        }
                        data-testid={`shared-asin-${asin}`}
                      />
                      {asin}
                    </label>
                  ))}
                  <div className="small muted" data-testid="op-scope-hint" style={{ marginTop: 4 }}>
                    {splitValid
                      ? `将新建一个独立素材组：${selectedAsins.join("、")} 使用新图；其余 ${
                          sharedAsins.length - selectedAsins.length
                        } 个 ASIN 继续使用原组。`
                      : "至少选择 1 个 ASIN，且不能全选（全选请改用「修改全部」）。"}
                  </div>
                </div>
              ) : null}
              <button
                type="button"
                className="btn sm soft"
                onClick={() => void runPreview()}
                disabled={previewing || !scopeResolved || committing}
                data-testid="op-preview-button"
              >
                {previewing ? "预演中…" : "按此范围重新预演"}
              </button>
            </div>
          ) : null}

          {previewError ? (
            <div className="notice error" data-testid="op-preview-error" style={{ marginBottom: 10 }}>
              预演失败：{errorMessage(previewError)}
            </div>
          ) : null}

          {stale ? (
            <div className="notice" data-testid="op-stale-hint" style={{ marginBottom: 10 }}>
              影响范围已改变，旧预览已作废，请重新预演后再提交。
            </div>
          ) : null}

          {preview ? (
            <div data-testid="op-preview">
              <div className="flex" style={{ marginBottom: 8 }}>
                <span className={`badge ${preview.can_apply ? "green" : "red"}`} data-testid="op-can-apply">
                  {preview.can_apply ? "可以提交" : "存在冲突，不能提交"}
                </span>
                <span className="small muted">变更 {preview.changes} 项</span>
                {preview.split_required ? <span className="badge orange">将拆分出新素材组</span> : null}
              </div>

              {preview && typeof preview.summary === "object" && preview.summary !== null ? (
                <div className="notice small" data-testid="op-summary">
                  {Object.entries(preview.summary as Record<string, unknown>)
                    .filter(([, value]) => value !== null && value !== "" && value !== undefined)
                    .map(([key, value]) => (
                      <div key={key}>
                        {key}：{Array.isArray(value) ? (value.length ? value.join("、") : "无") : String(value)}
                      </div>
                    ))}
                </div>
              ) : null}
              <div className="op-section">
                <span className="op-label">受影响 ASIN</span>
                <div className="op-asins" data-testid="op-affected-asins">
                  {affectedAsins.length === 0 ? <span className="muted small">无（不涉及 ASIN 关联）</span> : null}
                  {affectedAsins.map((asin) => (
                    <span key={asin} className="tag blue" data-testid={`op-affected-asin-${asin}`}>
                      {asin}
                    </span>
                  ))}
                  {(preview.other_asins_unchanged ?? []).length > 0 ? (
                    <span className="small muted">其余不变：{(preview.other_asins_unchanged ?? []).join("、")}</span>
                  ) : null}
                </div>
              </div>

              {hardConflicts.length > 0 ? (
                <div className="notice error" data-testid="op-conflicts" style={{ marginTop: 10 }}>
                  <div style={{ fontWeight: 600, marginBottom: 4 }}>冲突原因</div>
                  {hardConflicts.map((conflict, index) => (
                    <div key={`${conflict.code}-${index}`}>
                      · {conflict.message}
                      {conflict.asins && conflict.asins.length > 0 ? `（${conflict.asins.join("、")}）` : ""}
                    </div>
                  ))}
                </div>
              ) : null}
              {warnings.length > 0 ? (
                <div className="notice" style={{ marginTop: 10 }} data-testid="op-warnings">
                  {warnings.map((conflict, index) => (
                    <div key={`${conflict.code}-${index}`}>提示：{conflict.message}</div>
                  ))}
                </div>
              ) : null}
              {preview.before || preview.after ? (
                <div className="small muted" style={{ marginTop: 8 }}>
                  变更前：{JSON.stringify(preview.before ?? {})} → 变更后：{JSON.stringify(preview.after ?? {})}
                </div>
              ) : null}
            </div>
          ) : null}

          {commitError ? (
            <div className="notice error" data-testid="op-commit-error" style={{ marginTop: 10 }}>
              <div>
                提交失败：{errorMessage(commitError)}
                {preview === null ? "（计划已失效或关联变化，请重新预演）" : ""}
              </div>
              {conflictsOf(commitError).map((item) => (
                <div key={item.code}>
                  {item.code}：{item.message}
                </div>
              ))}
            </div>
          ) : null}
        </div>
        <div className="modal-foot">
          {!isShared ? (
            <button
              type="button"
              className="btn sm"
              onClick={() => void runPreview()}
              disabled={previewing || committing}
              data-testid="op-preview-button"
            >
              {previewing ? "预演中…" : "重新预演"}
            </button>
          ) : null}
          <span className="spacer" />
          <button type="button" className="btn" onClick={onClose} disabled={committing}>
            取消
          </button>
          <button
            type="button"
            className="btn primary"
            onClick={() => void handleCommit()}
            disabled={committing || !preview?.can_apply || previewSignature.current !== signature}
            data-testid="op-commit-button"
            title={commitLabelText}
          >
            {committing ? "提交中…" : commitLabelText}
          </button>
        </div>
      </div>
    </div>
  );
}
