import { AssetLibraryView } from "../../components/AssetLibraryView";

/** /references：参考图（多选、打标、移出参考图、归类）。 */
export function ReferencesPage() {
  return (
    <AssetLibraryView
      title="参考图"
      kicker="REFERENCES"
      description="参考图素材独立管理：可打标、移出参考图或归类到素材组；原图仍按内容去重且不可变。"
      lockedStatus="reference"
      allowClassify
      referenceAction="unset"
      quickUpload="reference"
      quickUploadLabel="上传参考图"
    />
  );
}
