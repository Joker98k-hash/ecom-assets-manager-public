/** /automation：列出 assetctl 真实可用命令与说明（不是写死的假数据）。 */
const COMMAND_GROUPS: { title: string; description: string; commands: { command: string; note: string }[] }[] = [
  {
    title: "环境与服务",
    description: "检查本机环境、启动/停止本地服务，或直接用一次性 nonce 打开已认证浏览器。",
    commands: [
      { command: "uv run assetctl doctor --json", note: "检查数据目录、数据库迁移、认证与前端构建" },
      { command: "uv run assetctl serve", note: "启动本地服务（含迁移与后台 runner）" },
      { command: "uv run assetctl open", note: "生成一次性 nonce 并打开浏览器登录（免手动复制 token）" },
      { command: "uv run assetctl stop", note: "按数据目录单实例锁停止本机服务" },
      { command: "uv run assetctl version", note: "输出版本" },
    ],
  },
  {
    title: "产品资料",
    description: "与 Web「产品资料」页调用同一套导入预览/提交服务。",
    commands: [
      { command: "uv run assetctl products list --json", note: "查询产品/SKU（支持 --q）" },
      { command: "uv run assetctl products import --file reference/产品资料.xlsx --dry-run", note: "文件导入预演（不改数据）" },
      { command: "uv run assetctl products commit --batch-id <id>", note: "确认提交导入批次" },
    ],
  },
  {
    title: "素材与素材组",
    description: "上传、检索、组内排序/替换、ASIN 关联；写操作都先预演再确认。",
    commands: [
      { command: "uv run assetctl assets upload --file <图片> --status library", note: "上传原图（SHA-256 去重，--tag 可重复）" },
      { command: "uv run assetctl assets search --q <关键词>", note: "按文件名/别名检索素材" },
      { command: "uv run assetctl asset-sets list --sku <SKU> --asin <ASIN> --asin-state assigned", note: "按 SKU/场景/ASIN 查询素材组" },
      { command: "uv run assetctl asin assign --set-id <id> --asin <ASIN> --dry-run", note: "ASIN 关联预演（去掉 --dry-run 并加 --confirm 提交）" },
      { command: "uv run assetctl tags add --asset-id <id> --tag <标签>", note: "批量打标预演/确认" },
    ],
  },
  {
    title: "导出与备份",
    description: "ZIP / A+ 长图导出与一致性备份均可由 CLI 触发并等待任务结束。",
    commands: [
      { command: "uv run assetctl exports create --set-id <id> --asin <ASIN> --dry-run", note: "导出范围预演；--wait --confirm 提交并等待" },
      { command: "uv run assetctl exports ap-stitch --set-id <id> --device pc --wait", note: "生成 A+ PC/Mobile 长图" },
      { command: "uv run assetctl backup create --wait", note: "一致性备份（SQLite 快照 + 原图 + manifest）" },
      { command: "uv run assetctl jobs list --json", note: "查看任务队列与状态" },
    ],
  },
];

export function AutomationPage() {
  return (
    <section data-testid="automation-page">
      <div className="page-intro">
        <div>
          <div className="kicker">AUTOMATION</div>
          <h1>自动化任务</h1>
          <p>网页关闭不影响后台任务；以下命令均为已实现的 assetctl CLI 子命令（与 Web/API 共用同一服务）。</p>
        </div>
      </div>

      <div className="banner">
        所有写操作遵循「预演 → 确认」：带 <code>--dry-run</code> 只生成计划，去掉后加 <code>--confirm</code> 才提交；作业可用
        <code>uv run assetctl jobs list</code> 或本页/API <code>GET /api/v1/jobs</code> 查看。
      </div>

      {COMMAND_GROUPS.map((group) => (
        <div key={group.title} className="section section-pad" style={{ marginBottom: 12 }} data-testid="automation-group">
          <h2 className="panel-title">{group.title}</h2>
          <p className="small muted" style={{ marginBottom: 8 }}>{group.description}</p>
          <div className="cli-list">
            {group.commands.map((item) => (
              <div key={item.command} className="cli-item">
                <code className="cli-command">{item.command}</code>
                <span className="small muted">{item.note}</span>
              </div>
            ))}
          </div>
        </div>
      ))}
    </section>
  );
}
