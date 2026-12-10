import { useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { apiRequest, errorMessage } from "../../api/client";
import { TAGS_KEY, useTags } from "../../api/hooks";
import type { OperationCommit, Tag } from "../../api/types";
import { useAuth } from "../../auth/AuthProvider";
import { Modal } from "../../components/Modal";
import { OperationDialog } from "../../components/OperationDialog";
import { TextPromptDialog } from "../../components/TextPromptDialog";
import { useToast } from "../../components/Toast";
import { formatTime } from "../../lib/labels";

interface PendingOp {
  title: string;
  operation: string;
  payload: Record<string, unknown>;
}

/** /tags：标签列表（数量）、创建、改名、合并、删除；写操作统一预演/确认并显示影响资产数。 */
export function TagsPage() {
  const auth = useAuth();
  const authenticated = auth.status === "authenticated";
  const tagsQuery = useTags(authenticated);
  const tags = tagsQuery.data ?? [];
  const toast = useToast();
  const queryClient = useQueryClient();

  const [creating, setCreating] = useState(false);
  const [renaming, setRenaming] = useState<Tag | null>(null);
  const [merging, setMerging] = useState<Tag | null>(null);
  const [mergeTarget, setMergeTarget] = useState("");
  const [pendingOp, setPendingOp] = useState<PendingOp | null>(null);

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: TAGS_KEY });
    void queryClient.invalidateQueries({ queryKey: ["assets"] });
    void queryClient.invalidateQueries({ queryKey: ["filters"] });
  };

  const handleCommitted = (commit: OperationCommit) => {
    toast.push(`标签操作已提交（${commit.operation}）`);
    setPendingOp(null);
    refresh();
  };

  const create = async (name: string) => {
    setCreating(false);
    try {
      const created = await apiRequest<Tag & { reused?: boolean }>("/api/v1/tags", { method: "POST", json: { name } });
      toast.push(created.reused ? `标签「${created.name}」已存在，直接复用` : `已创建标签「${created.name}」`);
      refresh();
    } catch (error) {
      toast.push(`创建标签失败：${errorMessage(error)}`, "error");
    }
  };

  const totalAssets = useMemo(() => tags.reduce((sum, tag) => sum + tag.asset_count, 0), [tags]);

  return (
    <section data-testid="tags-page">
      <div className="page-intro">
        <div>
          <div className="kicker">TAGS</div>
          <h1>标签管理</h1>
          <p>标签词典与批量打标入口；改名/合并/删除会显示影响的资产数量并需要预演确认。</p>
        </div>
        <div className="page-actions">
          <button type="button" className="btn primary" onClick={() => setCreating(true)} data-testid="tag-create">
            ＋ 新建标签
          </button>
          <button type="button" className="btn" onClick={() => void tagsQuery.refetch()}>
            刷新
          </button>
        </div>
      </div>

      <div className="info-cards">
        <div className="metric">
          <span>标签总数</span>
          <div className="metric-value">
            <b data-testid="tags-total">{tags.length}</b>
            <small>个</small>
          </div>
        </div>
        <div className="metric">
          <span>打标关系</span>
          <div className="metric-value">
            <b>{totalAssets}</b>
            <small>次（资产×标签）</small>
          </div>
        </div>
      </div>

      <div className="section section-pad">
        {tagsQuery.isLoading ? <p className="muted">正在加载标签…</p> : null}
        {!tagsQuery.isLoading && tags.length === 0 ? (
          <div className="empty-state">
            <h3>还没有标签</h3>
            <p>新建标签后，可在素材库/未归类中批量打标。</p>
          </div>
        ) : null}
        <table className="data-table" data-testid="tags-table">
          <thead>
            <tr>
              <th>标签</th>
              <th>关联资产数</th>
              <th>创建时间</th>
              <th style={{ width: 300 }}>操作</th>
            </tr>
          </thead>
          <tbody>
            {tags.map((tag) => (
              <tr key={tag.id} data-testid="tag-row" data-tag-id={tag.id}>
                <td>
                  <span className="tag green">{tag.name}</span>
                </td>
                <td className="mono" data-testid="tag-asset-count">
                  {tag.asset_count}
                </td>
                <td className="small muted">{formatTime(tag.created_at)}</td>
                <td>
                  <div className="flex">
                    <button type="button" className="btn sm" onClick={() => setRenaming(tag)} data-testid="tag-rename">
                      改名
                    </button>
                    <button
                      type="button"
                      className="btn sm"
                      onClick={() => {
                        setMerging(tag);
                        setMergeTarget("");
                      }}
                      data-testid="tag-merge"
                    >
                      合并到…
                    </button>
                    <button
                      type="button"
                      className="btn sm danger"
                      onClick={() =>
                        setPendingOp({
                          title: `删除标签「${tag.name}」`,
                          operation: "tags.delete",
                          payload: { tag_id: tag.id },
                        })
                      }
                      data-testid="tag-delete"
                    >
                      删除
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {creating ? (
        <TextPromptDialog
          title="新建标签"
          label="标签名称"
          placeholder="例如：厨房 / 主图 / 夏季"
          confirmLabel="创建"
          testId="tag-create-dialog"
          onCancel={() => setCreating(false)}
          onSubmit={(name) => void create(name)}
        />
      ) : null}

      {renaming ? (
        <TextPromptDialog
          title="标签改名"
          label="新的标签名称"
          initialValue={renaming.name}
          confirmLabel="预演并确认"
          testId="tag-rename-dialog"
          onCancel={() => setRenaming(null)}
          onSubmit={(newName) => {
            const tag = renaming;
            setRenaming(null);
            setPendingOp({
              title: `标签改名「${tag.name}」→「${newName}」`,
              operation: "tags.rename",
              payload: { tag_id: tag.id, new_name: newName },
            });
          }}
        />
      ) : null}

      {merging ? (
        <Modal
          title={`合并标签「${merging.name}」`}
          onClose={() => setMerging(null)}
          small
          testId="tag-merge-dialog"
          footer={
            <>
              <span className="spacer" />
              <button type="button" className="btn" onClick={() => setMerging(null)}>
                取消
              </button>
              <button
                type="button"
                className="btn primary"
                disabled={!mergeTarget}
                onClick={() => {
                  const source = merging;
                  setMerging(null);
                  setPendingOp({
                    title: `合并标签「${source.name}」`,
                    operation: "tags.merge",
                    payload: { tag_id: source.id, target_tag_id: mergeTarget },
                  });
                }}
                data-testid="tag-merge-submit"
              >
                预演并确认
              </button>
            </>
          }
        >
          <p className="small muted">合并后源标签的资产关联会转移到目标标签，源标签被删除；预演会显示影响的资产数。</p>
          <label className="field" style={{ marginTop: 8 }}>
            <span>目标标签</span>
            <select className="select" value={mergeTarget} onChange={(event) => setMergeTarget(event.target.value)} data-testid="tag-merge-target">
              <option value="">请选择目标标签</option>
              {tags
                .filter((tag) => tag.id !== merging.id)
                .map((tag) => (
                  <option key={tag.id} value={tag.id}>
                    {tag.name}（{tag.asset_count}）
                  </option>
                ))}
            </select>
          </label>
        </Modal>
      ) : null}

      {pendingOp ? (
        <OperationDialog
          title={pendingOp.title}
          operation={pendingOp.operation}
          payload={pendingOp.payload}
          onClose={() => setPendingOp(null)}
          onCommitted={handleCommitted}
          testId="tag-op-dialog"
        />
      ) : null}
    </section>
  );
}
