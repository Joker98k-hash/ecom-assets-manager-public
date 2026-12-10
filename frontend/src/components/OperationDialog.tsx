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

function conflictsOf(error: unknown): { code: string; message: string; details?: unknown }[] {
  if (!error || typeof error !== "object") return [];
  const candidate = error as { code?: string; message?: string; details?: unknown };
  if (typeof candidate.message !== "string") return [];
  return [{ code: candidate.code ?? "ERROR", message: candidate.message, details: candidate.details }];
}

/**
 * 统一「预演 → 确认提交」对话框（所有域写操作共用）。
 * - 共享组必须明确 shared_policy=all 或 split + selected_asins 后才能通过预演；
 * - can_apply=false 时展示 conflicts 原因并禁止直接提交。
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

  const effectivePayload = useMemo(() => {
    if (!isShared || !policy) return payload;
    const scoped: Record<string, unknown> = { ...payload, shared_policy: policy };
    if (policy === "split") scoped.selected_asins = selectedAsins;
    return scoped;
  }, [payload, isShared, policy, selectedAsins]);

  const runPreview = useCallback(async () => {
    setPreviewing(true);
    setPreviewError(null);
    setCommitError(null);
    try {
      const data = await previewOperation(operation, effectivePayload);
      setPreview(data);
    } catch (error) {
      setPreview(null);
      setPreviewError(error);
    } finally {
      setPreviewing(false);
    }
  }, [operation, effectivePayload]);

  useEffect(() => {
    if (autoPreviewed.current) return;
    autoPreviewed.current = true;
    void runPreview();
  }, [runPreview]);

  const handleCommit = async () => {
    if (!preview?.can_apply) return;
    setCommitting(true);
    setCommitError(null);
    try {
      const result = await commitOperation(preview.plan_id);
      onCommitted(result);
      onClose();
    } catch (error) {
      setCommitError(error);
    } finally {
      setCommitting(false);
    }
  };

  const hardConflicts = (preview?.conflicts ?? []).filter((conflict) => conflict.severity !== "warning");
  const warnings = (preview?.conflicts ?? []).filter((conflict) => conflict.severity === "warning");
  const affectedAsins = preview?.affected_asins ?? [];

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
                该素材组被 {sharedAsins.length} 个 ASIN 共享。修改前必须明确影响范围：
              </div>
              <label className="check">
                <input
                  type="radio"
                  name="shared-policy"
                  value="all"
                  checked={policy === "all"}
                  onChange={() => setPolicy("all")}
                  data-testid="shared-policy-all"
                />
                全部共享 ASIN 一起修改（{sharedAsins.join("、")}）
              </label>
              <label className="check">
                <input
                  type="radio"
                  name="shared-policy"
                  value="split"
                  checked={policy === "split"}
                  onChange={() => setPolicy("split")}
                  data-testid="shared-policy-split"
                />
                拆分并选择 ASIN（复制本组后仅修改所选 ASIN）
              </label>
              {policy === "split" ? (
                <div className="shared-options">
                  {sharedAsins.map((asin) => (
                    <label key={asin} className="check">
                      <input
                        type="checkbox"
                        checked={selectedAsins.includes(asin)}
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
                </div>
              ) : null}
              <button type="button" className="btn sm soft" onClick={() => void runPreview()} disabled={previewing} data-testid="op-preview-button">
                {previewing ? "预演中…" : "按此范围重新预演"}
              </button>
            </div>
          ) : null}

          {previewError ? (
            <div className="notice error" data-testid="op-preview-error" style={{ marginBottom: 10 }}>
              预演失败：{errorMessage(previewError)}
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
              <div>提交失败：{errorMessage(commitError)}</div>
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
            <button type="button" className="btn sm" onClick={() => void runPreview()} disabled={previewing} data-testid="op-preview-button">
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
            disabled={committing || !preview?.can_apply}
            data-testid="op-commit-button"
          >
            {committing ? "提交中…" : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
