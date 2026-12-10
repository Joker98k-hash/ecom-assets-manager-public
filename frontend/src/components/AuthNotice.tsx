import { useAuth } from "../auth/AuthProvider";

/**
 * 未认证（401/无会话）时的可操作提示，而不是空白页。
 * 307 之外不展示任何业务数据。
 */
export function AuthNotice() {
  const { status, bootstrapError, recheck } = useAuth();

  return (
    <section className="auth-notice" data-testid="auth-notice">
      <div className="kicker">LOCAL SESSION</div>
      <h2>需要打开本地会话</h2>
      <p>
        当前浏览器没有有效的本地会话（未登录或已过期）。本系统只监听 <code>127.0.0.1</code>，
        请通过以下方式重新打开：
      </p>
      <ol>
        <li>
          在项目根目录运行 <code>uv run assetctl open</code>，由 CLI 生成一次性链接并自动打开浏览器登录。
        </li>
        <li>
          或使用 <code>assetctl</code> 获取一次性会话链接，在浏览器打开形如
          <code>http://127.0.0.1:8765/#nonce=...</code> 的地址（nonce 2 分钟内有效且只能用一次）。
        </li>
      </ol>
      {bootstrapError ? (
        <div className="banner warn">一次性会话交换失败：{bootstrapError}（nonce 可能已使用或已过期，请重新运行 assetctl open）</div>
      ) : null}
      <div className="flex">
        <button type="button" className="btn primary" onClick={() => void recheck()} disabled={status === "checking"}>
          {status === "checking" ? "正在检查会话…" : "重新检查会话"}
        </button>
      </div>
      <p className="muted small" style={{ marginTop: 14 }}>
        说明：未认证状态下前端不会请求或展示产品资料等业务数据；会话 cookie 失效后刷新即可重新检查。
      </p>
    </section>
  );
}
