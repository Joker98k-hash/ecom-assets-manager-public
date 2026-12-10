export interface PlaceholderPageDef {
  path: string;
  title: string;
  kicker: string;
  description: string;
  planned: string[];
}

/**
 * 未实现页面的统一「建设中」占位。只说明将实现的正式能力，不出现上架链接/素材版本/定稿等已取消功能。
 */
export const PLACEHOLDER_PAGES: PlaceholderPageDef[] = [
  {
    path: "/workspace",
    title: "素材工作台",
    kicker: "WORKSPACE",
    description: "面向单个 SKU 的素材编排视图，展示真实宽高比图片与 A+ 双端独立布局。",
    planned: [
      "四项可选组合筛选：品类｜SKU·产品名称｜使用场景｜当前使用 ASIN（不强制联动）",
      "场景与素材组管理、组内引用与顺序、替换/导入图片",
      "普通与 A+ 独立列数与尺寸布局，真实宽高比渲染",
    ],
  },
  {
    path: "/assets",
    title: "全部素材",
    kicker: "ASSET LIBRARY",
    description: "全库素材浏览入口，按标签、场景、ASIN 等组合筛选。",
    planned: ["全库组合筛选与 AND/OR 条件", "多图打标、批量增删标签", "去重原图与引用关系查看"],
  },
  {
    path: "/inbox",
    title: "未归类",
    kicker: "INBOX",
    description: "尚未归入场景/素材组的素材集中处理区。",
    planned: ["未归类素材列表与预览", "批量归类到场景或素材组", "引用与删除保护校验"],
  },
  {
    path: "/references",
    title: "参考图",
    kicker: "REFERENCES",
    description: "参考图素材的独立管理与复用。",
    planned: ["参考图上传与去重", "标签与检索", "被引用关系提示"],
  },
  {
    path: "/tags",
    title: "标签管理",
    kicker: "TAGS",
    description: "标签的新建、重命名与合并。",
    planned: ["标签 CRUD 与合并", "共享影响范围提示", "按标签筛选素材"],
  },
  {
    path: "/trash",
    title: "回收站",
    kicker: "TRASH",
    description: "已删除素材的恢复与清理（有引用原图禁止直接删除）。",
    planned: ["回收站列表与恢复", "引用冲突提示", "清理前的安全检查"],
  },
  {
    path: "/sources",
    title: "数据源与同步",
    kicker: "SOURCES",
    description: "WPS 在线表格/多维表格只读同步与差异处理。",
    planned: ["数据源配置与只读授权状态", "手动/定时同步与差异预览", "冲突与失败记录（真实 WPS 授权缺失时如实标记阻塞）"],
  },
  {
    path: "/automation",
    title: "自动化任务",
    kicker: "AUTOMATION",
    description: "后台任务（同步、缩略图、导出）的状态查看与重试。",
    planned: ["任务队列与运行状态", "失败重试与超时中断标记", "网页关闭后任务继续运行的进度查看"],
  },
  {
    path: "/settings",
    title: "设置",
    kicker: "SETTINGS",
    description: "视图默认参数与本地环境设置。",
    planned: ["普通/A+ 视图默认列数与尺寸", "主题与界面偏好", "本地数据目录与安全说明"],
  },
];

export function PlaceholderPage({ page }: { page: PlaceholderPageDef }) {
  return (
    <section className="placeholder" data-testid="placeholder-page">
      <div className="page-intro">
        <div>
          <div className="kicker">{page.kicker}</div>
          <h1>{page.title}</h1>
          <p>{page.description}</p>
        </div>
        <span className="badge orange">建设中</span>
      </div>
      <div className="section section-pad">
        <h2 style={{ fontSize: 16, marginBottom: 4 }}>将实现的能力</h2>
        <ul>
          {page.planned.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
        <p className="muted small" style={{ marginTop: 14 }}>
          本页尚未实现；当前版本先交付前端基座与「产品资料」页（导入、编辑、粘贴、预览提交）。
        </p>
      </div>
    </section>
  );
}
