import { useState } from "react";
import { useAssetsPage } from "../api/hooks";
import type { Asset } from "../api/types";
import { formatDimensions } from "../lib/labels";
import { AspectImage } from "./AspectImage";
import { Modal } from "./Modal";

interface AssetPickerDialogProps {
  title?: string;
  status?: string;
  onClose: () => void;
  onSelect: (asset: Asset) => void;
}

/** 从素材库选择一张图片（替换组内图片 / A+ 端图片时使用）。 */
export function AssetPickerDialog({ title = "选择素材", status = "library", onClose, onSelect }: AssetPickerDialogProps) {
  const [q, setQ] = useState("");
  const params = new URLSearchParams();
  params.set("status", status);
  params.set("limit", "100");
  if (q.trim()) params.set("q", q.trim());
  const assets = useAssetsPage(params.toString());

  return (
    <Modal title={title} onClose={onClose} wide testId="asset-picker">
      <div className="toolbar" style={{ marginBottom: 8 }}>
        <div className="search-box">
          <input
            className="input"
            placeholder="按文件名 / 别名 / 标签搜索"
            value={q}
            onChange={(event) => setQ(event.target.value)}
            data-testid="asset-picker-search"
          />
        </div>
        <span className="hint">共 {assets.data?.total ?? "—"} 张 · 缩略图懒加载</span>
      </div>
      {assets.isLoading ? <p className="muted">正在加载素材…</p> : null}
      {assets.data && assets.data.items.length === 0 ? <p className="muted">没有可用素材，请先在工作台上传图片。</p> : null}
      <div className="picker-grid">
        {(assets.data?.items ?? []).map((asset) => (
          <button
            key={asset.id}
            type="button"
            className="picker-card"
            onClick={() => onSelect(asset)}
            data-testid="asset-pick"
            data-asset-id={asset.id}
          >
            <AspectImage asset={asset} testId="asset-pick-image" />
            <span className="picker-name">{asset.original_name}</span>
            <span className="picker-meta mono">{formatDimensions(asset.display_width, asset.display_height)}</span>
          </button>
        ))}
      </div>
    </Modal>
  );
}
