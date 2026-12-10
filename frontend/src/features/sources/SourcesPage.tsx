import { useQuery } from "@tanstack/react-query";
import { apiRequest, errorMessage } from "../../api/client";
import type { Page, SourceItem } from "../../api/types";
import { useAuth } from "../../auth/AuthProvider";

/** /sources：WPS 数据源只读状态；真实授权/未配置时给出明确可操作提示（不伪造成功）。 */
export function SourcesPage() {
  const auth = useAuth();
  const authenticated = auth.status === "authenticated";
  const sourcesQuery = useQuery({
    queryKey: ["sources"],
    queryFn: () => apiRequest<Page<SourceItem>>("/api/v1/sources?limit=100"),
    enabled: authenticated,
    retry: 0,
  });

  const items = sourcesQuery.data?.items ?? [];
  const missingAuth = sourcesQuery.isError;

  return (
    <section data-testid="sources-page">
      <div className="page-intro">
        <div>
          <div className="kicker">SOURCES</div>
          <h1>数据源与同步</h1>
          <p>WPS 在线表格/多维表格只读同步与差异处理；真实授权缺失时如实显示 reauth_required，不伪造成功。</p>
        </div>
        <button type="button" className="btn" onClick={() => void sourcesQuery.refetch()}>
          刷新
        </button>
      </div>

      {missingAuth ? (
        <div className="banner warn" data-testid="sources-unavailable">
          <span>
            WPS 未授权 / 未配置（{errorMessage(sourcesQuery.error)}）。请设置 ECOM_WPS_CLIENT_ID / ECOM_WPS_CLIENT_SECRET /
            ECOM_WPS_REDIRECT_URI 并完成真实授权后再配置数据源；A09 处于真实授权阻塞状态，接口不会返回伪造同步结果。
          </span>
        </div>
      ) : null}

      {!missingAuth && !sourcesQuery.isLoading && items.length === 0 ? (
        <div className="empty-state" data-testid="sources-empty">
          <h3>尚未配置数据源</h3>
          <p>
            配置 WPS 只读数据源后，可在此查看授权状态、字段映射、手动/定时同步与冲突。真实 WPS 授权可用前，页面只显示「未配置 / 需重新授权」。
          </p>
          <button type="button" className="btn" onClick={() => void sourcesQuery.refetch()}>
            重新检查
          </button>
        </div>
      ) : null}

      {items.length > 0 ? (
        <div className="section section-pad">
          <table className="data-table" data-testid="sources-table">
            <thead>
              <tr>
                <th>名称</th>
                <th>提供方</th>
                <th>启用</th>
                <th>连接状态</th>
                <th>修订</th>
              </tr>
            </thead>
            <tbody>
              {items.map((source) => (
                <tr key={source.id} data-testid="source-row">
                  <td>{source.name}</td>
                  <td>{source.provider}</td>
                  <td>{source.enabled ? "是" : "否"}</td>
                  <td>
                    <span className={`badge ${source.connection_status === "ready" ? "green" : "orange"}`}>
                      {source.connection_status ?? "未知"}
                    </span>
                  </td>
                  <td className="mono">{source.revision}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="small muted" style={{ marginTop: 8 }}>
            同步/测试/冲突处理接口：POST /api/v1/sources/&#123;id&#125;/test、/schema、/sync、/conflicts；真实授权缺失时会返回
            reauth_required。最近同步历史：GET /api/v1/sources/&#123;id&#125;/runs。
          </p>
        </div>
      ) : null}

      {sourcesQuery.isLoading ? <p className="muted">正在检查数据源状态…</p> : null}

      <div className="section section-pad" style={{ marginTop: 12 }}>
        <h2 className="panel-title">关于真实授权</h2>
        <ul className="small" style={{ color: "#3d5a51", lineHeight: 1.9, paddingLeft: 20 }}>
          <li>凭据只保存在本机安全存储，API 响应不包含 token/secret，仅返回不透明的 credential_ref。</li>
          <li>未完成授权时，测试连接/读取 schema/同步会返回可操作的 reauth_required 或错误，不会写入虚假数据。</li>
          <li>手动同步与定时同步使用同一入队逻辑（jobs kind=sync，同源同时只允许一个活跃任务）。</li>
        </ul>
        <p className="small muted">相关 CLI：uv run assetctl sources list / test / sync（需真实授权时才有成功结果）。</p>
      </div>
    </section>
  );
}
