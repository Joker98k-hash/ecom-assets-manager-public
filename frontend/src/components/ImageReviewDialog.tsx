import { useEffect, useState } from "react";
import { formatDimensions } from "../lib/labels";

export interface ReviewAsset {
  id: string;
  display_width: number;
  display_height: number;
}

export interface ReviewItem {
  id: string;
  asset: ReviewAsset;
  title: string;
  subtitle?: string;
}

interface ImageReviewDialogProps {
  items: ReviewItem[];
  index: number;
  onIndexChange: (next: number) => void;
  onClose: () => void;
  /** 替换前后的并排对比（可选）。 */
  compare?: ReviewAsset | null;
}

/**
 * 审图模式（任务 4）：
 * - 点击卡片进入，按实际像素或适合窗口查看；
 * - 左右键切换、Esc 关闭；关闭后由调用方把焦点还给原卡片；
 * - 可选的「新旧图并排」用于替换前后对照。
 */
export function ImageReviewDialog({ items, index, onIndexChange, onClose, compare }: ImageReviewDialogProps) {
  const [mode, setMode] = useState<"fit" | "actual">("fit");
  const current = items[index];

  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
      } else if (event.key === "ArrowLeft" && index > 0) {
        event.preventDefault();
        onIndexChange(index - 1);
      } else if (event.key === "ArrowRight" && index < items.length - 1) {
        event.preventDefault();
        onIndexChange(index + 1);
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [index, items.length, onClose, onIndexChange]);

  if (!current) return null;

  return (
    <div className="modal-backdrop" role="presentation">
      <div className="modal wide review-dialog" role="dialog" aria-modal="true" aria-label="审图" data-testid="review-dialog">
        <div className="modal-head">
          <h2>{current.title}</h2>
          <span className="badge mono" data-testid="review-counter">
            {index + 1} / {items.length}
          </span>
          <span className="small muted">{formatDimensions(current.asset.display_width, current.asset.display_height)}</span>
          <button type="button" className="btn sm ghost" onClick={onClose} aria-label="关闭审图" data-testid="review-close">
            ✕
          </button>
        </div>
        <div className={`review-stage${mode === "actual" ? " is-actual" : ""}`} data-testid="review-stage">
          <img
            src={`/api/v1/assets/${current.asset.id}/file`}
            alt={current.title}
            data-testid="review-image"
            className="review-image"
          />
          {compare ? (
            <figure className="review-compare">
              <img src={`/api/v1/assets/${compare.id}/file`} alt="替换前" data-testid="review-compare-image" />
              <figcaption className="small muted">替换前</figcaption>
            </figure>
          ) : null}
        </div>
        <div className="modal-foot">
          <button
            type="button"
            className="btn sm"
            onClick={() => setMode(mode === "fit" ? "actual" : "fit")}
            data-testid="review-toggle-mode"
          >
            {mode === "fit" ? "实际大小" : "适合窗口"}
          </button>
          <span className="spacer" />
          <button
            type="button"
            className="btn sm"
            disabled={index === 0}
            onClick={() => onIndexChange(index - 1)}
            data-testid="review-prev"
          >
            ← 上一张
          </button>
          <button
            type="button"
            className="btn sm"
            disabled={index >= items.length - 1}
            onClick={() => onIndexChange(index + 1)}
            data-testid="review-next"
          >
            下一张 →
          </button>
          <button type="button" className="btn" onClick={onClose}>
            关闭
          </button>
        </div>
      </div>
    </div>
  );
}
