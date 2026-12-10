import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { apiRequest, errorMessage } from "../../api/client";
import type { OperationCommit, Page, TrashEntry } from "../../api/types";
import { useAuth } from "../../auth/AuthProvider";
import { Modal } from "../../components/Modal";
import { OperationDialog } from "../../components/OperationDialog";
import { useToast } from "../../components/Toast";
import { ENTITY_TYPE_LABELS, formatTime } from "../../lib/labels";

interface PendingOp {
  title: string;
  operation: string;
  payload: Record<string, unknown>;
}

interface PurgeResult {
  deleted: { asset_id: string }[];
  skipped: { asset_id: string; message: string }[];
}

function contextText(entry: TrashEntry): string {
  const context = entry.context as {
    original_name?: string;
    display_width?: number;
    display_height?: number;
    sku_code?: string;
    product_name?: string;
    scene_name?: string;
  };
  if (entry.entity_type === "asset") {
    return `${context.original_name ?? "素材"}${context.display_width ? ` · ${context.display_width}×${context.display_height}` : ""}`;
  }
  if (entry.entity_type === "ap_module") {
    return `A+ 模块 · ${context.sku_code ?? ""} ${context.scene_name ?? ""}`.trim();
  }
  return `${context.sku_code ?? ""} · ${context.product_name ?? ""} · ${context.scene_name ?? ""}`;
}

/** /trash：回收站列表（类型、移除时间、来源位置），恢复统一预演/确认并给出可读的引用保护错误。 */
export function TrashPage() {
  const auth = useAuth();
  const authenticated = auth.status === "authenticated";
  const toast = useToast();
  const queryClient = useQueryClient();
  const [entityType, setEntityType] = useState("");
  const [offset, setOffset] = useState(0);
  const [pendingOp, setPendingOp] = useState<PendingOp | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [pendingPurge, setPendingPurge] = useState<TrashEntry[] | null>(null);
  const [purging, setPurging] = useState(false);
  const [purgeErrors, setPurgeErrors] = useState<string[]>([]);
  const limit = 50;

  const trashQuery = useQuery({
    queryKey: ["trash", entityType, offset],
    queryFn: () =>
      apiRequest<Page<TrashEntry>>(
        `/api/v1/trash?limit=${limit}&offset=${offset}${entityType ? `&entity_type=${entityType}` : ""}`,
      ),
    enabled: authenticated,
    staleTime: 3_000,
  });

  const entries = trashQuery.data?.items ?? [];
  const total = trashQuery.data?.total ?? 0;
  const assetsOnPage = entries.filter((entry) => entry.entity_type === "asset");
  const picked = assetsOnPage.filter((entry) => selected.has(entry.entity_id));

  const changePage = (next: number) => {
    setSelected(new Set());
    setPurgeErrors([]);
    setOffset(next);
  };

  const confirmPurge = async () => {
    if (!pendingPurge || purging) return;
    setPurging(true);
    setPurgeErrors([]);
    try {
      const result = await apiRequest<PurgeResult>("/api/v1/assets/purge", {
        method: "POST",
        json: { asset_ids: pendingPurge.map((entry) => entry.entity_id) },
      });
      const names = new Map(pendingPurge.map((entry) => [entry.entity_id, contextText(entry)]));
      const deleted = new Set(result.deleted.map((item) => item.asset_id));
      setSelected((current) => new Set([...current].filter((id) => !deleted.has(id))));
      setPendingPurge(null);
      setPurgeErrors(result.skipped.map((item) => `${names.get(item.asset_id) ?? "素材"} · ${item.message}`));
      toast.push(`已删除 ${deleted.size} 条素材记录${result.skipped.length ? `，跳过 ${result.skipped.length} 条` : ""}`);
      if (offset > 0 && total - deleted.size <= offset) {
        setOffset(Math.max(0, offset - limit));
        setSelected(new Set());
      }
      await queryClient.invalidateQueries({ queryKey: ["trash"] });
      void queryClient.invalidateQueries({ queryKey: ["assets"] });
    } catch (error) {
      setPurgeErrors([errorMessage(error)]);
    } finally {
      setPurging(false);
    }
  };

  /** 回收站里的组内图片 / A+ 模块：直接永久清理（素材走 assets/purge 以连原图一起删）。 */
  const purgeEntry = async (entry: TrashEntry) => {
    const label = ENTITY_TYPE_LABELS[entry.entity_type] ?? entry.entity_type;
    if (!window.confirm(`永久删除该${label}？此操作不可恢复。`)) return;
    try {
      const result = await apiRequest<{ deleted: { entity_id: string }[]; skipped: { code: string; message: string }[] }>(
        "/api/v1/trash/purge",
        {
          method: "POST",
          json: { entries: [{ entity_type: entry.entity_type, entity_id: entry.entity_id }] },
        },
      );
      if (result.deleted.length === 0) {
        toast.push(result.skipped[0]?.message ?? "未能删除", "error");
      } else {
        toast.push(`已永久删除${label}`);
      }
      void trashQuery.refetch();
    } catch (error) {
      toast.push(`删除失败：${errorMessage(error)}`, "error");
    }
  };

  const openPurge = (items: TrashEntry[]) => {
    setPurgeErrors([]);
    setPendingPurge(items);
  };

  const handleCommitted = (commit: OperationCommit) => {
    toast.push(`恢复已提交（${(commit.result as { count?: number }).count ?? 0} 项）`);
    setPendingOp(null);
    void queryClient.invalidateQueries({ queryKey: ["trash"] });
    void queryClient.invalidateQueries({ queryKey: ["assets"] });
    void queryClient.invalidateQueries({ queryKey: ["image-sets"] });
    void queryClient.invalidateQueries({ queryKey: ["image-set-detail"] });
  };

  const restore = (entry: TrashEntry) => {
    setPendingOp({
      title: `恢复${ENTITY_TYPE_LABELS[entry.entity_type] ?? entry.entity_type}`,
      operation: "trash.restore",
      payload:
        entry.id !== null
          ? { trash_entry_ids: [entry.id] }
          : { asset_ids: [entry.entity_id] },
    });
  };

  return (
    <section data-testid="trash-page">
      <div className="page-intro">
        <div>
          <div className="kicker">TRASH</div>
          <h1>回收站</h1>
          <p>软删对象可恢复；有引用原图的素材不允许直接删除。恢复前的冲突会显示可读原因。</p>
        </div>
        <div className="page-actions">
          <select
            className="select"
            value={entityType}
            onChange={(event) => {
              setEntityType(event.target.value);
              changePage(0);
            }}
            data-testid="trash-type"
            aria-label="回收站类型筛选"
          >
            <option value="">全部类型</option>
            <option value="asset">素材</option>
            <option value="item">组内图片</option>
            <option value="ap_module">A+ 模块</option>
          </select>
          <button type="button" className="btn" onClick={() => void trashQuery.refetch()}>
            刷新
          </button>
        </div>
      </div>

      <div className="section section-pad">
        <div className="gallery-head">
          <span className="small muted">
            共 {trashQuery.isLoading ? "—" : total} 项{entityType ? `（${ENTITY_TYPE_LABELS[entityType]}）` : ""}
          </span>
          <div className="page-actions">
            {assetsOnPage.length > 0 ? (
              <button type="button" className="btn sm danger" disabled={picked.length === 0}
                onClick={() => openPurge(picked)} data-testid="trash-bulk-purge">
                批量永久删除{picked.length > 0 ? `（${picked.length}）` : ""}
              </button>
            ) : null}
            <button type="button" className="btn sm" disabled={offset === 0} onClick={() => changePage(Math.max(0, offset - limit))}>
              上一页
            </button>
            <button type="button" className="btn sm" disabled={offset + limit >= total} onClick={() => changePage(offset + limit)}>
              下一页
            </button>
          </div>
        </div>

        {trashQuery.isError ? (
          <div className="banner warn">
            加载回收站失败：{errorMessage(trashQuery.error)}
            <button type="button" className="btn sm" onClick={() => void trashQuery.refetch()}>
              重试
            </button>
          </div>
        ) : null}
        {!trashQuery.isLoading && entries.length === 0 ? (
          <div className="empty-state">
            <h3>回收站为空</h3>
            <p>移入回收站的素材、组内图片与 A+ 模块会出现在这里。</p>
          </div>
        ) : null}
        {!pendingPurge && purgeErrors.length > 0 ? (
          <ul className="notice warn" role="status">{purgeErrors.map((message, index) => <li key={index}>{message}</li>)}</ul>
        ) : null}

        <table className="data-table" data-testid="trash-table">
          <thead>
            <tr>
              <th>
                {assetsOnPage.length ? <input type="checkbox" aria-label="全选本页可删除素材"
                  data-testid="trash-select-page" checked={picked.length === assetsOnPage.length}
                  onChange={(event) => setSelected(new Set(event.target.checked ? assetsOnPage.map((entry) => entry.entity_id) : []))} /> : null}
              </th>
              <th>类型</th>
              <th>来源 / 内容</th>
              <th>移除时间</th>
              <th style={{ width: 160 }}>操作</th>
            </tr>
          </thead>
          <tbody>
            {entries.map((entry) => (
              <tr key={`${entry.entity_type}-${entry.id ?? entry.entity_id}`} data-testid="trash-row">
                <td>{entry.entity_type === "asset" ? <input type="checkbox" checked={selected.has(entry.entity_id)}
                  aria-label={`选择 ${contextText(entry)}`} onChange={(event) => {
                    setSelected((current) => {
                      const next = new Set(current);
                      if (event.target.checked) next.add(entry.entity_id);
                      else next.delete(entry.entity_id);
                      return next;
                    });
                  }} /> : null}</td>
                <td>
                  <span className="tag">{ENTITY_TYPE_LABELS[entry.entity_type] ?? entry.entity_type}</span>
                </td>
                <td className="small">
                  <div className="flex" style={{ alignItems: "center", gap: 8 }}>
                    {entry.entity_type === "asset" ? (
                      <img
                        src={`/api/v1/assets/${entry.entity_id}/thumbnail`}
                        alt={contextText(entry)}
                        data-testid="trash-thumb"
                        style={{ width: 56, height: 56, objectFit: "cover", borderRadius: 6, background: "#f3f5f2" }}
                      />
                    ) : null}
                    <span>{contextText(entry)}</span>
                  </div>
                </td>                <td className="small muted">{formatTime(entry.removed_at)}</td>
                <td>
                  <button type="button" className="btn sm primary" onClick={() => restore(entry)} data-testid="trash-restore">
                    恢复
                  </button>
                  {entry.entity_type === "asset" ? (
                    <button
                      type="button"
                      className="btn sm danger"
                      style={{ marginLeft: 6 }}
                      data-testid="trash-purge"
                      onClick={() => openPurge([entry])}
                    >
                      永久删除
                    </button>
                  ) : (
                    <button
                      type="button"
                      className="btn sm danger"
                      style={{ marginLeft: 6 }}
                      data-testid="trash-purge-entry"
                      onClick={() => void purgeEntry(entry)}
                    >
                      永久删除
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {pendingPurge ? (
        <Modal title={`永久删除 ${pendingPurge.length} 条素材记录？`} onClose={() => { if (!purging) setPendingPurge(null); }}
          footer={<>
            <button type="button" className="btn" disabled={purging} onClick={() => setPendingPurge(null)}>取消</button>
            <button type="button" className="btn danger" disabled={purging} onClick={() => void confirmPurge()}
              data-testid="trash-purge-confirm">{purging ? "删除中…" : "永久删除记录"}</button>
          </>}
        >
          <p>删除后无法在应用内恢复这些记录。原图文件会保留在磁盘上。</p>
          <ul>{pendingPurge.map((entry) => <li key={entry.entity_id}>{contextText(entry)}</li>)}</ul>
          {purgeErrors.length ? <div className="notice error" role="alert">{purgeErrors.join("、")}</div> : null}
        </Modal>
      ) : null}

      {pendingOp ? (
        <OperationDialog
          title={pendingOp.title}
          operation={pendingOp.operation}
          payload={pendingOp.payload}
          onClose={() => setPendingOp(null)}
          onCommitted={handleCommitted}
          testId="trash-op-dialog"
        />
      ) : null}
    </section>
  );
}
