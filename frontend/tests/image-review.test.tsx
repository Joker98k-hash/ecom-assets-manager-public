import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ImageReviewDialog, type ReviewItem } from "../src/components/ImageReviewDialog";

const items: ReviewItem[] = [1, 2, 3].map((n) => ({
  id: `item-${n}`,
  asset: { id: `asset-${n}`, display_width: 900, display_height: 600 },
  title: `图片 ${n}`,
}));

describe("ImageReviewDialog 审图模式", () => {
  it("显示序号与尺寸，按钮可切换上下张", () => {
    const onIndexChange = vi.fn();
    render(<ImageReviewDialog items={items} index={0} onIndexChange={onIndexChange} onClose={() => undefined} />);
    expect(screen.getByTestId("review-counter")).toHaveTextContent("1 / 3");
    expect(screen.getByTestId("review-prev")).toBeDisabled();
    fireEvent.click(screen.getByTestId("review-next"));
    expect(onIndexChange).toHaveBeenCalledWith(1);
  });

  it("键盘左右切换与 Esc 关闭", () => {
    const onIndexChange = vi.fn();
    const onClose = vi.fn();
    render(<ImageReviewDialog items={items} index={1} onIndexChange={onIndexChange} onClose={onClose} />);
    fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(onIndexChange).toHaveBeenCalledWith(2);
    fireEvent.keyDown(window, { key: "ArrowLeft" });
    expect(onIndexChange).toHaveBeenCalledWith(0);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalled();
  });

  it("可在适合窗口与实际大小之间切换", () => {
    render(<ImageReviewDialog items={items} index={0} onIndexChange={() => undefined} onClose={() => undefined} />);
    expect(screen.getByTestId("review-stage")).not.toHaveClass("is-actual");
    fireEvent.click(screen.getByTestId("review-toggle-mode"));
    expect(screen.getByTestId("review-stage")).toHaveClass("is-actual");
    fireEvent.click(screen.getByTestId("review-toggle-mode"));
    expect(screen.getByTestId("review-stage")).not.toHaveClass("is-actual");
  });
});
