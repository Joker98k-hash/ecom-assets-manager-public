import { AssetLibraryView } from "../../components/AssetLibraryView";

/** /inbox：未归类素材（多选、打标、归类到 SKU/场景、设为参考图）。 */
export function InboxPage() {
  return (
    <AssetLibraryView
      title="未归类"
      kicker="INBOX"
      description="尚未归入场景/素材组的素材集中处理：多选后可批量打标、归类到指定 SKU/场景，或设为参考图。"
      lockedStatus="unclassified"
      allowClassify
      referenceAction="set"
      quickUpload="unclassified"
      quickUploadLabel="快速上传（不登记）"
    />
  );
}
