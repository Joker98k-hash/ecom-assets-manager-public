import { useQuery } from "@tanstack/react-query";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import { apiRequest } from "../api/client";
import type { HealthInfo } from "../api/types";
import { useAuth } from "../auth/AuthProvider";
import { AuthNotice } from "./AuthNotice";

interface NavItem {
  path: string;
  label: string;
  icon: string;
}

interface NavGroup {
  title: string;
  items: NavItem[];
}

export const NAV_GROUPS: NavGroup[] = [
  {
    title: "工作空间",
    items: [
      { path: "/workspace", label: "素材工作台", icon: "▦" },
      { path: "/products", label: "产品资料", icon: "▤" },
      { path: "/assets", label: "全部素材", icon: "▣" },
      { path: "/inbox", label: "未归类", icon: "◫" },
      { path: "/references", label: "参考图", icon: "◇" },
      { path: "/tags", label: "标签管理", icon: "◈" },
      { path: "/trash", label: "回收站", icon: "◌" },
    ],
  },
  {
    title: "集成与设置",
    items: [
      { path: "/sources", label: "数据源与同步", icon: "⇄" },
      { path: "/automation", label: "自动化任务", icon: "◔" },
      { path: "/settings", label: "设置", icon: "⚙" },
    ],
  },
];

const NAV_INDEX = new Map<string, { group: string; item: NavItem }>(
  NAV_GROUPS.flatMap((group) => group.items.map((item) => [item.path, { group: group.title, item }] as [string, { group: string; item: NavItem }])),
);

export function AppShell() {
  const { status, via } = useAuth();
  const location = useLocation();
  const current = NAV_INDEX.get(location.pathname);

  const health = useQuery({
    queryKey: ["health"],
    queryFn: () => apiRequest<HealthInfo>("/health"),
    refetchInterval: 30_000,
    retry: 0,
  });

  const healthOk = health.data?.status === "ok";
  const healthLabel = health.isPending ? "检查服务…" : healthOk ? "服务正常" : "服务异常";
  const authLabel = status === "authenticated" ? "已认证" : status === "checking" ? "检查会话…" : "未认证";

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark">▤</div>
          <div>
            <b>电商素材管理</b>
            <small>ECOM ASSET WORKSPACE</small>
          </div>
        </div>
        {NAV_GROUPS.map((group) => (
          <div key={group.title}>
            <div className="side-section">{group.title}</div>
            <nav className="nav">
              {group.items.map((item) => (
                <NavLink
                  key={item.path}
                  to={item.path}
                  className={({ isActive }) => `nav-btn${isActive ? " active" : ""}`}
                  data-testid={`nav-${item.path.slice(1)}`}
                >
                  <span className="nav-ico" aria-hidden="true">
                    {item.icon}
                  </span>
                  <span className="nav-label">{item.label}</span>
                </NavLink>
              ))}
            </nav>
          </div>
        ))}
        <div className="side-foot">
          <div className="market">
            <strong>Amazon US</strong>
            <small>仅美国站 · 本地 127.0.0.1</small>
          </div>
          <p>数据只保存在本机；未认证不加载业务数据。</p>
        </div>
      </aside>

      <div className="main">
        <header className="topbar">
          <div className="crumb">
            <span>{current?.group ?? "工作空间"}</span>
            <span>/</span>
            <strong>{current?.item.label ?? "产品资料"}</strong>
          </div>
          <div className="spacer" />
          <span className={`status-chip ${health.isPending ? "" : healthOk ? "ok" : "bad"}`} data-testid="health-status">
            <span className="dot" />
            {healthLabel}
          </span>
          <span className={`status-chip ${status === "authenticated" ? "ok" : "bad"}`} data-testid="auth-status">
            <span className="dot" />
            {authLabel}
          {status === "authenticated" && via ? <span className="tiny muted">（{via === "cookie" ? "浏览器会话" : via}）</span> : null}
        </span>
      </header>

        <main className="content">
          {status === "authenticated" ? (
            <Outlet />
          ) : status === "checking" ? (
            <div className="section section-pad">
              <p className="muted">正在检查本地会话与后端服务…</p>
            </div>
          ) : (
            <AuthNotice />
          )}
        </main>
      </div>
    </div>
  );
}
