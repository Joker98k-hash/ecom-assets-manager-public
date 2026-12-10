import { Navigate, Route, Routes } from "react-router-dom";
import { AppShell } from "./components/AppShell";
import { AssetsPage } from "./features/assets/AssetsPage";
import { AutomationPage } from "./features/automation/AutomationPage";
import { InboxPage } from "./features/inbox/InboxPage";
import { ProductSheetPage } from "./features/products/ProductSheetPage";
import { ReferencesPage } from "./features/references/ReferencesPage";
import { SettingsPage } from "./features/settings/SettingsPage";
import { SourcesPage } from "./features/sources/SourcesPage";
import { TagsPage } from "./features/tags/TagsPage";
import { TrashPage } from "./features/trash/TrashPage";
import { WorkspacePage } from "./features/workspace/WorkspacePage";

function NotFound() {
  return (
    <section className="placeholder">
      <div className="page-intro">
        <div>
          <div className="kicker">NOT FOUND</div>
          <h1>页面不存在</h1>
          <p>请从左侧导航进入，或检查地址是否正确。</p>
        </div>
      </div>
    </section>
  );
}

export default function App() {
  return (
    <Routes>
      <Route element={<AppShell />}>
        <Route index element={<Navigate to="/workspace" replace />} />
        <Route path="/workspace" element={<WorkspacePage />} />
        <Route path="/products" element={<ProductSheetPage />} />
        <Route path="/assets" element={<AssetsPage />} />
        <Route path="/inbox" element={<InboxPage />} />
        <Route path="/references" element={<ReferencesPage />} />
        <Route path="/tags" element={<TagsPage />} />
        <Route path="/trash" element={<TrashPage />} />
        <Route path="/sources" element={<SourcesPage />} />
        <Route path="/automation" element={<AutomationPage />} />
        <Route path="/settings" element={<SettingsPage />} />
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  );
}
