import { useEffect, useState } from "react";
import { useJobPolling } from "../api/hooks";
import { apiRequest, errorMessage } from "../api/client";
import type { ExportPreview, Job } from "../api/types";
import { isTerminalJobStatus } from "../lib/labels";
import { Modal } from "./Modal";

interface ExportDialogProps {
  setId: string;
  setLabel: string;
  canApPc: boolean;
  canApMobile: boolean;
  onClose: () => void;
}

function JobStatus({ job }: { job: Job | undefined }) {
  if (!job) return null;
  const terminal = isTerminalJobStatus(job.status);
  return (
    <div className="notice" data-testid="export-job-status" data-job-status={job.status}>
      任务 {job.id.slice(0, 8)} · 状态 <strong>{job.status}</strong>
      {job.progress?.stage ? ` · ${String(job.progress.stage)}` : ""}
      {job.error_code ? ` · 错误 ${job.error_code}` : ""}
      {!terminal ? " · 正在轮询…" : ""}
    </div>
  );
}

/** 导出预览 → 创建导出任务 → 轮询作业 → 下载；A+ 长图任务同一对话框。 */
export function ExportDialog({ setId, setLabel, canApPc, canApMobile, onClose }: ExportDialogProps) {
  const [preview, setPreview] = useState<ExportPreview | null>(null);
  const [previewError, setPreviewError] = useState<unknown>(null);
  const [loadingPreview, setLoadingPreview] = useState(true);
  const [zipJobId, setZipJobId] = useState<string | null>(null);
  const [apJobId, setApJobId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [actionError, setActionError] = useState<unknown>(null);
  const zipJob = useJobPolling(zipJobId);
  const apJob = useJobPolling(apJobId);

  useEffect(() => {
    let cancelled = false;
    setLoadingPreview(true);
    void apiRequest<ExportPreview>("/api/v1/exports/preview", {
      method: "POST",
      json: { set_ids: [setId], format: "zip" },
    })
      .then((data) => {
        if (!cancelled) setPreview(data);
      })
      .catch((error) => {
        if (!cancelled) setPreviewError(error);
      })
      .finally(() => {
        if (!cancelled) setLoadingPreview(false);
      });
    return () => {
      cancelled = true;
    };
  }, [setId]);

  const createZip = async () => {
    if (!preview) return;
    setCreating(true);
    setActionError(null);
    try {
      const job = await apiRequest<Job>("/api/v1/exports", {
        method: "POST",
        json: { plan_id: preview.plan_id, format: "zip" },
      });
      setZipJobId(job.id);
    } catch (error) {
      setActionError(error);
    } finally {
      setCreating(false);
    }
  };

  const stitch = async (device: "pc" | "mobile") => {
    setCreating(true);
    setActionError(null);
    try {
      const job = await apiRequest<Job>("/api/v1/exports/ap-stitch", {
        method: "POST",
        json: { set_id: setId, device },
      });
      setApJobId(job.id);
    } catch (error) {
      setActionError(error);
    } finally {
      setCreating(false);
    }
  };

  const zipDownload = zipJob.data?.status === "succeeded" ? `/api/v1/exports/${zipJob.data.id}/download` : null;
  const apDownload = apJob.data?.status === "succeeded" ? `/api/v1/exports/${apJob.data.id}/download` : null;

  return (
    <Modal
      title="导出"
      subtitle={setLabel}
      onClose={onClose}
      wide
      testId="export-dialog"
      footer={
        <>
          <span className="spacer" />
          <button type="button" className="btn" onClick={onClose}>
            关闭
          </button>
        </>
      }
    >
      {loadingPreview ? <p className="muted">正在生成导出预览…</p> : null}
      {previewError ? <div className="notice error">导出预览失败：{errorMessage(previewError)}</div> : null}
      {preview ? (
        <>
          <div className="flex" style={{ marginBottom: 8 }}>
            <span className={`badge ${preview.can_apply ? "green" : "red"}`} data-testid="export-can-apply">
              {preview.can_apply ? "范围有效" : "范围存在冲突"}
            </span>
            <span className="small muted">共 {preview.changes} 个文件</span>
            <span className="small muted">目标 ASIN：{preview.sets.map((set) => set.target_asin ?? "未关联/多ASIN").join("、") || "—"}</span>
          </div>
          <table className="preview-table">
            <thead>
              <tr>
                <th>素材组</th>
                <th>SKU</th>
                <th>场景</th>
                <th>当前 ASIN</th>
                <th>文件数</th>
              </tr>
            </thead>
            <tbody>
              {preview.sets.map((set) => (
                <tr key={set.set_id}>
                  <td className="mono">{set.set_id.slice(0, 8)}</td>
                  <td className="mono">{set.sku_code}</td>
                  <td>{set.scene_name}</td>
                  <td>{set.current_asins.length > 0 ? set.current_asins.join("、") : "未关联"}</td>
                  <td>{set.file_count}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {preview.conflicts.length > 0 ? (
            <div className="notice error" style={{ marginTop: 10 }} data-testid="export-conflicts">
              {preview.conflicts.map((conflict, index) => (
                <div key={`${conflict.code}-${index}`}>· {conflict.message}</div>
              ))}
            </div>
          ) : null}
          <div className="dialog-actions" style={{ marginTop: 12 }}>
            <button
              type="button"
              className="btn primary"
              onClick={() => void createZip()}
              disabled={!preview.can_apply || creating || Boolean(zipJobId)}
              data-testid="export-create"
            >
              创建 ZIP 导出任务
            </button>
            {zipDownload ? (
              <a className="btn soft" href={zipDownload} data-testid="export-download" download>
                下载 ZIP
              </a>
            ) : null}
          </div>
          <JobStatus job={zipJob.data} />
        </>
      ) : null}

      <div className="divider" />
      <h3 style={{ fontSize: 14, marginBottom: 6 }}>A+ 双端长图</h3>
      <div className="dialog-actions">
        <button
          type="button"
          className="btn"
          onClick={() => void stitch("pc")}
          disabled={!canApPc || creating || Boolean(apJobId)}
          data-testid="ap-stitch-pc"
        >
          {canApPc ? "生成 A+ PC 长图" : "缺 PC 端，无法生成长图"}
        </button>
        <button
          type="button"
          className="btn"
          onClick={() => void stitch("mobile")}
          disabled={!canApMobile || creating || Boolean(apJobId)}
          data-testid="ap-stitch-mobile"
        >
          {canApMobile ? "生成 A+ Mobile 长图" : "缺 Mobile 端，无法生成长图"}
        </button>
        {apDownload ? (
          <a className="btn soft" href={apDownload} data-testid="ap-download" download>
            下载长图
          </a>
        ) : null}
      </div>
      <JobStatus job={apJob.data} />
      {actionError ? <div className="notice error" style={{ marginTop: 10 }}>操作失败：{errorMessage(actionError)}</div> : null}
    </Modal>
  );
}
