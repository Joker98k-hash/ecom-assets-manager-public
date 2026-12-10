import { useState } from "react";
import type { AssetSummary } from "../api/types";
import { formatDimensions } from "../lib/labels";

type ImageAsset = Pick<AssetSummary, "id" | "display_width" | "display_height" | "thumbnail_state" | "original_name"> & {
  original_name?: string;
};

interface AspectImageProps {
  asset: ImageAsset;
  alt?: string;
  testId?: string;
  className?: string;
  /** 强制使用原图（例如缩略图失败时）。 */
  preferOriginal?: boolean;
}

/**
 * 真实宽高比图片：容器按 display_width/display_height 设置 aspect-ratio，
 * 图片 width:100% height:100% + object-fit:contain，绝不 cover 裁切、不强制 1:1。
 * 标题/标签由调用方放在图片外的独立区域，不压缩图像。
 */
export function AspectImage({ asset, alt, testId = "aspect-image", className = "", preferOriginal = false }: AspectImageProps) {
  const [failed, setFailed] = useState(false);
  const useOriginal = failed || preferOriginal || asset.thumbnail_state !== "ready";
  const src = useOriginal ? `/api/v1/assets/${asset.id}/file` : `/api/v1/assets/${asset.id}/thumbnail`;
  const ratio =
    asset.display_width && asset.display_height
      ? `${asset.display_width} / ${asset.display_height}`
      : undefined;
  return (
    <div
      className={`aspect-image ${className}`}
      style={{ aspectRatio: ratio }}
      data-testid={testId}
      data-asset-id={asset.id}
      data-display-ratio={ratio ?? ""}
    >
      <img
        src={src}
        alt={alt ?? asset.original_name ?? "素材图片"}
        loading="lazy"
        draggable={false}
        style={{ objectFit: "contain" }}
        onError={() => {
          if (!useOriginal) setFailed(true);
        }}
        data-testid={`${testId}-img`}
      />
      <span className="aspect-dim tiny mono">{formatDimensions(asset.display_width, asset.display_height)}</span>
    </div>
  );
}
