import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { apiRequest, errorMessage } from "../../api/client";
import { patchTheme, SETTINGS_KEY, useJobPolling, useSettings, useTopHealth } from "../../api/hooks";
import type { Job, MaintenanceCheck, ViewConfig, ViewDefaults } from "../../api/types";
import { useAuth } from "../../auth/AuthProvider";
import { useToast } from "../../components/Toast";
import { mergedViewDefaults } from "../../lib/viewDefaults";
import { isTerminalJobStatus } from "../../lib/labels";

function GroupFields({
  group,
  title,
  config,
  onChange,
}: {
  group: "normal" | "ap";
  title: string;
  config: ViewConfig;
  onChange: (config: ViewConfig) => void;
}) {
  return (
    <fieldset className="fieldset">
      <legend>{title}</legend>
      <div className="form-row">
        <label className="field compact">
          <span>密度模式</span>
          <select
            value={config.mode}
            onChange={(event) => onChange({ ...config, mode: event.target.value as ViewConfig["mode"] })}
            data-testid={`settings-${group}-mode`}
          >
            <option value="columns">固定列数</option>
            <option value="auto">自动密度</option>
          </select>
        </label>
        <label className="field compact">
          <span>列数</span>
          <input
            type="number"
            min={1}
            max={20}
            value={config.columns}
            onChange={(event) => onChange({ ...config, columns: Number(event.target.value) })}
            data-testid={`settings-${group}-columns`}
          />
        </label>
        <label className="field compact">
          <span>目标宽度 px</span>
          <input
            type="number"
            min={1}
            max={2000}
            value={config.target_width_px}
            onChange={(event) => onChange({ ...config, target_width_px: Number(event.target.value) })}
            data-testid={`settings-${group}-target`}
          />
        </label>
        <label className="field compact">
          <span>最小卡片 px</span>
          <input
            type="number"
            min={1}
            max={2000}
            value={config.min_card_px}
            onChange={(event) => onChange({ ...config, min_card_px: Number(event.target.value) })}
            data-testid={`settings-${group}-min`}
          />
        </label>
        <label className="field compact">
          <span>间距 px</span>
          <input
            type="number"
            min={1}
            max={2000}
            value={config.gap_px}
            onChange={(event) => onChange({ ...config, gap_px: Number(event.target.value) })}
            data-testid={`settings-${group}-gap`}
          />
        </label>
      </div>
    </fieldset>
  );
}

/** /settings：网格默认配置、主题、数据目录/版本（/health）、备份任务与一致性检查。 */
export function SettingsPage() {
  const auth = useAuth();
  const authenticated = auth.status === "authenticated";
  const settingsQuery = useSettings(authenticated);
  const healthQuery = useTopHealth(authenticated);
  const toast = useToast();
  const queryClient = useQueryClient();

  const current: ViewDefaults = mergedViewDefaults(settingsQuery.data?.view_defaults);
  const [viewDefaults, setViewDefaults] = useState<ViewDefaults>(current);
  const [saving, setSaving] = useState(false);
  const [theme, setTheme] = useState("light");
  const [backupJobId, setBackupJobId] = useState<string | null>(null);
  const [backupError, setBackupError] = useState<string | null>(null);
  const [backupStarting, setBackupStarting] = useState(false);
  const [checkReport, setCheckReport] = useState<MaintenanceCheck | null>(null);
  const [checkError, setCheckError] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);
  const backupJob = useJobPolling(backupJobId);

  useEffect(() => {
    setViewDefaults(current);
    const storedTheme = settingsQuery.data?.settings?.theme;
    if (typeof storedTheme === "string") setTheme(storedTheme);
  }, [current.normal.columns, current.normal.mode, current.normal.target_width_px, current.normal.min_card_px, current.normal.gap_px, current.ap.columns, current.ap.mode, current.ap.target_width_px, current.ap.min_card_px, current.ap.gap_px, settingsQuery.data?.settings?.theme]);

  const saveLayout = async () => {
    setSaving(true);
    try {
      await apiRequest("/api/v1/settings", { method: "PATCH", json: { key: "view_defaults.normal", value: viewDefaults.normal } });
      await apiRequest("/api/v1/settings", { method: "PATCH", json: { key: "view_defaults.ap", value: viewDefaults.ap } });
      await queryClient.invalidateQueries({ queryKey: SETTINGS_KEY });
      toast.push("布局设置已保存（普通与 A+ 独立）");
    } catch (error) {
      toast.push(`保存失败：${errorMessage(error)}`, "error");
    } finally {
      setSaving(false);
    }
  };

  const saveTheme = async (next: string) => {
    setTheme(next);
    try {
      await patchTheme(next as "light" | "dark" | "system");
      await queryClient.invalidateQueries({ queryKey: SETTINGS_KEY });
      toast.push(`主题已保存：${next}`);
    } catch (error) {
      toast.push(`主题保存失败：${errorMessage(error)}`, "error");
    }
  };

  const startBackup = async () => {
    setBackupStarting(true);
    setBackupError(null);
    try {
      const job = await apiRequest<Job>("/api/v1/maintenance/backup", { method: "POST", json: { label: "web-backup" } });
      setBackupJobId(job.id);
      toast.push("备份任务已入队，正在轮询状态");
    } catch (error) {
      setBackupError(errorMessage(error));
    } finally {
      setBackupStarting(false);
    }
  };

  const runCheck = async () => {
    setChecking(true);
    setCheckError(null);
    try {
      const report = await apiRequest<MaintenanceCheck>("/api/v1/maintenance/check");
      setCheckReport(report);
    } catch (error) {
      setCheckError(errorMessage(error));
    } finally {
      setChecking(false);
    }
  };

  return (
    <section data-testid="settings-page">
      <div className="page-intro">
        <div>
          <div className="kicker">SETTINGS</div>
          <h1>设置</h1>
          <p>视图默认参数唯一来源是服务端 /settings；普通与 A+ 独立配置，保存后立即生效并重启恢复。</p>
        </div>
        <button type="button" className="btn" onClick={() => settingsQuery.refetch()}>
          刷新
        </button>
      </div>

      <div className="settings-grid">
        <div className="section section-pad">
          <h2 className="panel-title">网格布局默认值</h2>
          <GroupFields
            group="normal"
            title="普通图片网格"
            config={viewDefaults.normal}
            onChange={(config) => setViewDefaults((value) => ({ ...value, normal: config }))}
          />
          <GroupFields
            group="ap"
            title="A+ 模块网格"
            config={viewDefaults.ap}
            onChange={(config) => setViewDefaults((value) => ({ ...value, ap: config }))}
          />
          <div className="flex" style={{ marginTop: 10 }}>
            <button type="button" className="btn primary" onClick={() => void saveLayout()} disabled={saving} data-testid="settings-save-layout">
              {saving ? "保存中…" : "保存布局设置"}
            </button>
            <span className="small muted">普通列数 / A+ 列数各自独立，互不影响。</span>
          </div>
        </div>

        <div className="section section-pad">
          <h2 className="panel-title">外观与运行环境</h2>
          <label className="field">
            <span>主题</span>
            <select className="select" value={theme} onChange={(event) => void saveTheme(event.target.value)} data-testid="settings-theme">
              <option value="light">浅色</option>
              <option value="dark">深色</option>
              <option value="system">跟随系统</option>
            </select>
          </label>
          <div className="divider" />
          <h3 style={{ fontSize: 14, marginBottom: 6 }}>存储维护</h3>
          <div className="flex" style={{ gap: 8, marginBottom: 8 }}>
            <button
              type="button"
              className="btn sm"
              data-testid="scan-orphans"
              onClick={async () => {
                try {
                  const report = await apiRequest<{
                    originals: { count: number; bytes: number };
                    thumbnails: { count: number; bytes: number };
                  }>("/api/v1/maintenance/orphans");
                  toast.push(
                    `无引用文件：原图 ${report.originals.count} 个（${(report.originals.bytes / 1048576).toFixed(2)} MB），` +
                      `缩略图 ${report.thumbnails.count} 个（${(report.thumbnails.bytes / 1048576).toFixed(2)} MB）`,
                  );
                } catch (error) {
                  toast.push(`扫描失败：${errorMessage(error)}`, "error");
                }
              }}
            >
              扫描无引用文件
            </button>
            <button
              type="button"
              className="btn sm danger"
              data-testid="clean-orphans"
              onClick={async () => {
                if (!window.confirm("删除所有没有数据库记录的孤儿文件？此操作不可恢复（不会影响已登记的素材）。")) return;
                try {
                  const result = await apiRequest<{ deleted: number; bytes: number }>(
                    "/api/v1/maintenance/orphans/clean",
                    { method: "POST", json: { confirm: true } },
                  );
                  toast.push(`已清理 ${result.deleted} 个文件，释放 ${(result.bytes / 1048576).toFixed(2)} MB`);
                } catch (error) {
                  toast.push(`清理失败：${errorMessage(error)}`, "error");
                }
              }}
            >
              清理无引用文件
            </button>
          </div>
          <h3 style={{ fontSize: 14, marginBottom: 6 }}>本地服务</h3>
          <table className="data-table compact">
            <tbody>
              <tr>
                <td className="muted">健康状态</td>
                <td data-testid="settings-health">{healthQuery.isLoading ? "检查中…" : healthQuery.data?.status ?? "未知"}</td>
              </tr>
              <tr>
                <td className="muted">版本</td>
                <td className="mono" data-testid="settings-version">{healthQuery.data?.version ?? "—"}</td>
              </tr>
              <tr>
                <td className="muted">数据库</td>
                <td>{healthQuery.data?.db ?? "—"}</td>
              </tr>
              <tr>
                <td className="muted">数据目录</td>
                <td className="small">由服务端 ECOM_DATA_DIR 配置；API 不暴露绝对路径（P0 本地优先）</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div className="settings-grid" style={{ marginTop: 12 }}>
        <div className="section section-pad">
          <h2 className="panel-title">一致性备份</h2>
          <p className="small muted">备份通过 POST /maintenance/backup 触发异步作业，页面轮询 /jobs/&#123;id&#125; 显示状态。</p>
          <div className="flex" style={{ marginTop: 8 }}>
            <button type="button" className="btn primary" onClick={() => void startBackup()} disabled={backupStarting} data-testid="backup-trigger">
              {backupStarting ? "创建任务中…" : "立即备份"}
            </button>
            {backupJob.data?.status === "succeeded" ? <span className="badge green">备份完成</span> : null}
            {backupJob.data ? (
              <span className="small muted" data-testid="backup-job-status" data-status={backupJob.data.status}>
                状态 {backupJob.data.status}
                {backupJob.data.progress?.stage ? ` · ${String(backupJob.data.progress.stage)}` : ""}
                {backupJob.data.error_code ? ` · ${backupJob.data.error_code}` : ""}
              </span>
            ) : null}
          </div>
          {backupJob.data?.result ? (
            <pre className="code-block small" data-testid="backup-result">
              {JSON.stringify(backupJob.data.result, null, 2)}
            </pre>
          ) : null}
          {backupError ? <div className="notice error" style={{ marginTop: 8 }}>{backupError}</div> : null}
        </div>

        <div className="section section-pad">
          <h2 className="panel-title">一致性检查</h2>
          <p className="small muted">只读检查数据库完整性、外键、缺失/孤立文件；不修改任何数据。</p>
          <button type="button" className="btn" onClick={() => void runCheck()} disabled={checking} data-testid="consistency-check" style={{ marginTop: 8 }}>
            {checking ? "检查中…" : "运行一致性检查"}
          </button>
          {checkError ? <div className="notice error" style={{ marginTop: 8 }}>{checkError}</div> : null}
          {checkReport ? (
            <div style={{ marginTop: 10 }} data-testid="consistency-result" data-ok={String(checkReport.ok)}>
              <span className={`badge ${checkReport.ok ? "green" : "red"}`}>{checkReport.ok ? "通过" : "发现问题"}</span>
              <div className="small muted" style={{ marginTop: 6 }}>
                schema {checkReport.schema_revision ?? "—"} · 素材 {checkReport.assets_total} · 缺失文件{" "}
                {checkReport.assets_missing_files} · 孤立文件 {checkReport.orphan_files} · DB{" "}
                {(checkReport.db_size_bytes / 1024).toFixed(1)} KB
              </div>
              {checkReport.issues.length > 0 ? (
                <ul className="small" style={{ marginTop: 6, paddingLeft: 18 }}>
                  {checkReport.issues.map((issue) => (
                    <li key={issue.code}>
                      {issue.code}
                      {issue.count ? `（${issue.count}）` : ""}
                      {issue.detail ? `：${issue.detail}` : ""}
                    </li>
                  ))}
                </ul>
              ) : null}
            </div>
          ) : null}
        </div>
      </div>

      {backupJob.data && !isTerminalJobStatus(backupJob.data.status) ? (
        <p className="small muted" style={{ marginTop: 8 }}>
          备份任务运行中（{backupJob.data.status}），可稍后刷新查看结果。
        </p>
      ) : null}
    </section>
  );
}
