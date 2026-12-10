import { useState } from "react";
import { ApiError, apiRequest } from "../api/client";
import type { CommitResult, ImportAction, ImportBatch, ImportRow } from "../api/types";
import { FIELD_LABELS } from "../lib/sheet";

const ACTION_LABELS: Record<ImportAction, string> = {
  insert: "新增",
  update: "更新",
  unchanged: "无变化",
  skip: "跳过",
  conflict: "冲突",
  error: "错误",
};

const ACTION_CLASS: Record<ImportAction, string> = {
  insert: "green",
  update: "blue",
  unchanged: "",
  skip: "orange",
  conflict: "red",
  error: "red",
};

const PREVIEW_ROWS = 20;

function summarizeRow(row: ImportRow): string {
  const after = row.after ?? {};
  if (row.action === "insert") {
    return [after.category, after.product_name].filter(Boolean).join(" / ");
  }
  if (row.action === "update") {
    const before = row.before ?? {};
    const fields = ["category", "product_name", "sku_code", "spec", "note"] as const;
    return fields
      .filter((field) => (before[field] ?? "") !== (after[field] ?? ""))
      .map((field) => `${FIELD_LABELS[field]}：${before[field] || "（空）"} → ${after[field] || "（空）"}`)
      .join("；");
  }
  if (row.action === "unchanged") {
    return [after.category, after.product_name].filter(Boolean).join(" / ");
  }
  return "";
}

function blockedRowNumbers(error: unknown): number[] {
  if (!(error instanceof ApiError)) return [];
  const details = error.details;
  if (!details || typeof details !== "object") return [];
  const numbers = (details as { row_numbers?: unknown }).row_numbers;
  return Array.isArray(numbers) ? numbers.filter((value): value is number => typeof value === "number") : [];
}

interface PreviewDialogProps {
  batch: ImportBatch;
  source: "file" | "table";
  onClose: () => void;
  onCommitted: (result: CommitResult) => void;
}

/**
 * 统一预览/提交对话框：文件导入与表格编辑保存共用。
 * 展示 insert/update/unchanged/skip/conflict/error 数量、前 20 行差异与警告（如 NUMERIC_SKU）。
 */
export function PreviewDialog({ batch, source, onClose, onCommitted }: PreviewDialogProps) {
  const [allowValidOnly, setAllowValidOnly] = useState(false);
  const [committing, setCommitting] = useState(false);
  const [commitError, setCommitError] = useState<unknown>(null);

  const counts = batch.counts;
  const blocking = (counts.error ?? 0) + (counts.conflict ?? 0);
  const rows = batch.rows.slice(0, PREVIEW_ROWS);
  const blockedRows = blockedRowNumbers(commitError);
  const errorText = commitError instanceof Error ? commitError.message : null;

  const handleCommit = async () => {
    setCommitting(true);
    setCommitError(null);
    try {
      const result = await apiRequest<CommitResult>(`/api/v1/product-imports/${batch.id}/commit`, {
        json: { mode: batch.mode, allow_valid_only: allowValidOnly, confirm: true },
      });
      onCommitted(result);
    } catch (error) {
      setCommitError(error);
    } finally {
      setCommitting(false);
    }
  };

  return (
    <div className="modal-backdrop" role="presentation">
      <div className="modal" role="dialog" aria-modal="true" aria-label="导入预览" data-testid="preview-dialog">
        <div className="modal-head">
          <h2>{source === "file" ? `导入预览 · ${batch.source_name}` : "保存变更预览"}</h2>
          <span className="badge" data-testid="preview-mode">
            {batch.mode === "upsert" ? "按 SKU 更新（upsert）" : "仅新增（insert_only）"}
          </span>
          <button type="button" className="btn sm ghost" onClick={onClose} aria-label="关闭">
            ✕
          </button>
        </div>

        <div className="modal-body">
          <div className="count-grid">
            {(
              [
                ["insert", "新增"],
                ["update", "更新"],
                ["unchanged", "无变化"],
                ["skip", "跳过"],
                ["conflict", "冲突"],
                ["error", "错误"],
              ] as const
            ).map(([key, label]) => (
              <div key={key} className={`count-card ${key}`}>
                <span>{label}</span>
                <b data-testid={`count-${key}`}>{counts[key] ?? 0}</b>
              </div>
            ))}
          </div>
          <div className="flex" style={{ marginBottom: 10 }}>
            <span className="small muted">
              共 {counts.total ?? batch.rows_total} 行 · 警告 {counts.warnings ?? 0} 行 · 预览 15 分钟内有效
            </span>
            {counts.warnings ? <span className="badge orange">数字型 SKU 等警告会按文本保存，请核对前导零</span> : null}
            {blocking > 0 ? <span className="badge red">存在 {blocking} 行错误/冲突，默认不允许直接提交</span> : null}
          </div>

          {rows.length > 0 ? (
            <table className="preview-table">
              <thead>
                <tr>
                  <th style={{ width: 56 }}>行</th>
                  <th style={{ width: 64 }}>动作</th>
                  <th style={{ width: 130 }}>SKU</th>
                  <th>差异 / 内容</th>
                  <th style={{ width: 240 }}>提醒与原因</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={`${row.row_no}-${row.sku_code ?? "row"}`}>
                    <td className="mono">{row.row_no}</td>
                    <td>
                      <span className={`badge ${ACTION_CLASS[row.action]}`}>{ACTION_LABELS[row.action]}</span>
                    </td>
                    <td className="mono">{row.sku_code ?? "—"}</td>
                    <td>{summarizeRow(row) || "—"}</td>
                    <td className="issue">
                      {row.issues.length === 0
                        ? "—"
                        : row.issues.map((issue, index) => <div key={`${issue.code}-${index}`}>{issue.message}</div>)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p className="muted">没有可预览的行。</p>
          )}
          {batch.rows_total > rows.length ? (
            <p className="muted small" style={{ marginTop: 8 }}>
              仅显示前 {rows.length} 行，共 {batch.rows_total} 行。
            </p>
          ) : null}

          {commitError ? (
            <div className="notice error" style={{ marginTop: 12 }} data-testid="commit-error">
              <div>提交失败：{errorText}</div>
              {blockedRows.length > 0 ? <div>涉及行号：{blockedRows.slice(0, 50).join("、")}</div> : null}
              {commitError instanceof ApiError && commitError.code === "IMPORT_HAS_ERRORS" ? (
                <div>可勾选「仅提交有效行」跳过错误/冲突行，或取消后修正数据重新预览。</div>
              ) : null}
              {commitError instanceof ApiError && commitError.code === "BATCH_EXPIRED" ? (
                <div>预览已过期，请取消后重新导入/保存以生成新的预览批次。</div>
              ) : null}
            </div>
          ) : null}
        </div>

        <div className="modal-foot">
          {blocking > 0 ? (
            <a className="btn sm" href={`/api/v1/product-imports/${batch.id}/errors.csv`} data-testid="errors-download">
              下载错误报告 CSV
            </a>
          ) : null}
          {blocking > 0 ? (
            <label className="check">
              <input type="checkbox" checked={allowValidOnly} onChange={(event) => setAllowValidOnly(event.target.checked)} />
              仅提交有效行（跳过错误/冲突行）
            </label>
          ) : null}
          <span className="spacer" />
          <button type="button" className="btn" onClick={onClose} disabled={committing}>
            取消
          </button>
          <button type="button" className="btn primary" onClick={() => void handleCommit()} disabled={committing} data-testid="commit-button">
            {committing ? "提交中…" : "确认提交"}
          </button>
        </div>
      </div>
    </div>
  );
}
