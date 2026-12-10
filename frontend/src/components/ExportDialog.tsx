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
  /** 该组当前关联的 ASIN，用于「指定 ASIN」导出。 */
  asins?: string[];
  /** 该端缺失的模块数，用于「仅部分模块有图」的提示与确认。 */
  apPcMissing?: number;
  apMobileMissing?: number;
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

type Device = "pc" | "mobile";

const DEVICE_LABEL: Record<Device, string> = { pc: "PC", mobile: "Mobile" };

/**
 * 导出预览 → 创建导出任务 → 轮询作业 → 下载。
 * A+ 两端各自独立管理任务、状态、下载与重试（任务 5 要求：同窗口完成两端下载，
 * 一端失败不影响另一端，且能只重试失败的一端）。
 */
export function ExportDialog({
  setId,
  setLabel,
  canApPc,
  canApMobile,
  asins = [],
  apPcMissing = 0,
  apMobileMissing = 0,
  onClose,
}: ExportDialogProps) {
  const [preview, setPreview] = useState<ExportPreview | null>(null);
  const [previewError, setPreviewError] = useState<unknown>(null);
  const [loadingPreview, setLoadingPreview] = useState(true);
  const [zipJobId, setZipJobId] = useState<string | null>(null);
  const [selectedAsin, setSelectedAsin] = useState("");
  const [apJobIds, setApJobIds] = useState<Record<Device, string | null>>({ pc: null, mobile: null });
  const [creating, setCreating] = useState(false);
  const [actionError, setActionError] = useState<unknown>(null);
  const zipJob = useJobPolling(zipJobId);
  const apPcJob = useJobPolling(apJobIds.pc);
  const apMobileJob = useJobPolling(apJobIds.mobile);
  const apJobs: Record<Device, Job | undefined> = { pc: apPcJob.data, mobile: apMobileJob.data };

  // 关闭窗口再打开同一素材组时，恢复本轮已创建的任务（按 setId 隔离，跨组不串）
  useEffect(() => {
    try {
      const raw = window.sessionStorage.getItem(`export-jobs:${setId}`);
      if (!raw) return;
      const saved = JSON.parse(raw) as { zip?: string | null; pc?: string | null; mobile?: string | null };
      setZipJobId(saved.zip ?? null);
      setApJobIds({ pc: saved.pc ?? null, mobile: saved.mobile ?? null });
    } catch {
      // 忽略损坏的会话数据
    }
  }, [setId]);

  useEffect(() => {
    try {
      window.sessionStorage.setItem(
        `export-jobs:${setId}`,
        JSON.stringify({ zip: zipJobId, pc: apJobIds.pc, mobile: apJobIds.mobile }),
      );
    } catch {
      // 会话存储不可用时忽略
    }
  }, [setId, zipJobId, apJobIds]);

  useEffect(() => {
    let cancelled = false;
    setLoadingPreview(true);
    void apiRequest<ExportPreview>("/api/v1/exports/preview", {
      method: "POST",
      json: { set_ids: [setId], format: "zip", ...(selectedAsin ? { asin: selectedAsin } : {}) },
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
  }, [setId, selectedAsin]);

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

  const stitch = async (device: Device) => {
    const missing = device === "pc" ? apPcMissing : apMobileMissing;
    const label = DEVICE_LABEL[device];
    if (missing > 0) {
      const ok = window.confirm(
        `该端有 ${missing} 个模块缺少${label}图。\n仅用现有模块生成预览长图？`,
      );
      if (!ok) return;
    }
    setCreating(true);
    setActionError(null);
    try {
      const job = await apiRequest<Job>("/api/v1/exports/ap-stitch", {
        method: "POST",
        json: { set_id: setId, device },
      });
      setApJobIds((current) => ({ ...current, [device]: job.id }));
    } catch (error) {
      setActionError(error);
    } finally {
      setCreating(false);
    }
  };

  const retry = async (device: Device) => {
    const jobId = apJobIds[device];
    if (!jobId) return;
    setCreating(true);
    setActionError(null);
    try {
      const job = await apiRequest<Job>(`/api/v1/exports/${jobId}/retry`, { method: "POST", json: {} });
      setApJobIds((current) => ({ ...current, [device]: job?.id ?? jobId }));
    } catch (error) {
      setActionError(error);
    } finally {
      setCreating(false);
    }
  };

  const zipDownload = zipJob.data?.status === "succeeded" ? `/api/v1/exports/${zipJob.data.id}/download` : null;
  const downloadOf = (device: Device) =>
    apJobs[device]?.status === "succeeded" ? `/api/v1/exports/${apJobs[device]?.id}/download` : null;
  const failed = (device: Device) => apJobs[device]?.status === "failed";
  const running = (device: Device) => Boolean(apJobIds[device]) && !isTerminalJobStatus(apJobs[device]?.status ?? "queued");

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
            {asins.length > 1 ? (
              <label className="small muted" data-testid="export-asin-scope">
                导出范围：
                <select
                  className="select"
                  value={selectedAsin}
                  onChange={(event) => {
                    setSelectedAsin(event.target.value);
                    setZipJobId(null);
                  }}
                  data-testid="export-asin-select"
                >
                  <option value="">整组（全部 ASIN）</option>
                  {asins.map((asin) => (
                    <option key={asin} value={asin}>
                      仅 {asin}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
            <span className="small muted" data-testid="export-target-asin">
              目标 ASIN：{preview.sets.map((set) => set.target_asin ?? "未关联/多ASIN").join("、") || "—"}
            </span>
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
      {!canApPc && !canApMobile ? (
        <div className="notice">该组没有 A+ 图片，无法生成长图。</div>
      ) : null}
      <div className="dialog-actions">
        <button
          type="button"
          className="btn"
          onClick={() => void stitch("pc")}
          disabled={!canApPc || creating || Boolean(apJobIds.pc)}
          data-testid="ap-stitch-pc"
        >
          {canApPc ? (apPcMissing > 0 ? `生成 A+ PC 长图（${apPcMissing} 个模块缺 PC）` : "生成 A+ PC 长图") : "缺 PC 端"}
        </button>
        <button
          type="button"
          className="btn"
          onClick={() => void stitch("mobile")}
          disabled={!canApMobile || creating || Boolean(apJobIds.mobile)}
          data-testid="ap-stitch-mobile"
        >
          {canApMobile ? (apMobileMissing > 0 ? `生成 A+ Mobile 长图（${apMobileMissing} 个模块缺 Mobile）` : "生成 A+ Mobile 长图") : "缺 Mobile 端"}
        </button>
        <button
          type="button"
          className="btn soft"
          onClick={() => {
            void stitch("pc").then(() => stitch("mobile"));
          }}
          disabled={!canApPc || !canApMobile || creating || Boolean(apJobIds.pc) || Boolean(apJobIds.mobile)}
          data-testid="ap-stitch-both"
        >
          生成两端
        </button>
      </div>

      <div className="ap-stitch-results">
        {(["pc", "mobile"] as Device[]).map((device) => {
          const job = apJobs[device];
          const download = downloadOf(device);
          return (
            <div key={device} className="ap-stitch-row" data-testid={`ap-result-${device}`}>
              <span className="tag">{DEVICE_LABEL[device]}</span>
              {job ? (
                <span className="small muted" data-testid={`ap-status-${device}`}>
                  状态 {job.status}
                  {job.error_code ? ` · ${job.error_code}` : ""}
                </span>
              ) : (
                <span className="small muted">未开始</span>
              )}
              {download ? (
                <a className="btn sm soft" href={download} data-testid={`ap-download-${device}`} download>
                  下载{DEVICE_LABEL[device]}长图
                </a>
              ) : null}
              {failed(device) ? (
                <button
                  type="button"
                  className="btn sm"
                  onClick={() => void retry(device)}
                  disabled={creating}
                  data-testid={`ap-retry-${device}`}
                >
                  重试{DEVICE_LABEL[device]}
                </button>
              ) : null}
              {running(device) ? <span className="small muted">生成中…</span> : null}
            </div>
          );
        })}
      </div>
      {actionError ? <div className="notice error" style={{ marginTop: 10 }}>操作失败：{errorMessage(actionError)}</div> : null}
    </Modal>
  );
}
