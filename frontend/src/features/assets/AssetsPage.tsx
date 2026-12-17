import { AssetLibraryView } from "../../components/AssetLibraryView";

/** /assets：全库素材（四项组合筛选 + 类型/标签 AND-OR/状态 + 批量打标与状态）。 */
export function AssetsPage() {
  return (
    <AssetLibraryView
      title="全部素材"
      kicker="ASSET LIBRARY"
      description="全库素材统一浏览：四项组合筛选、类型/标签/状态、虚拟化网格与批量操作；使用位置可跳转工作台。"
      quickUpload="library"
      quickUploadLabel="快速上传"
    />
  );
}
