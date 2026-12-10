import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const { previewMock } = vi.hoisted(() => ({ previewMock: vi.fn() }));

vi.mock("../src/api/hooks", () => ({
  previewOperation: previewMock,
  commitOperation: vi.fn(),
}));

import { OperationDialog } from "../src/components/OperationDialog";

function makePreview(overrides: Record<string, unknown> = {}) {
  return {
    plan_id: "plan-1",
    operation: "asset_set.replace",
    expires_at: "2099-01-01T00:00:00Z",
    can_apply: true,
    changes: 1,
    affected_asins: ["B0UXAUD001"],
    other_asins_unchanged: ["B0UXAUD002"],
    conflicts: [],
    split_required: true,
    ...overrides,
  };
}

function renderDialog() {
  return render(
    <OperationDialog
      title="共享组换图"
      operation="asset_set.replace"
      payload={{ set_id: "set-1", item_id: "item-1", new_asset_id: "asset-2", type: "main" }}
      sharedScope={{ asins: ["B0UXAUD001", "B0UXAUD002"], setLabel: "促销组" }}
      onClose={() => undefined}
      onCommitted={() => undefined}
    />,
  );
}

describe("OperationDialog 共享范围与预览绑定", () => {
  it("未明确范围时不允许预演与提交", () => {
    previewMock.mockReset();
    renderDialog();
    expect(screen.getByTestId("shared-scope")).toBeInTheDocument();
    expect(screen.getByTestId("op-preview-button")).toBeDisabled();
    expect(screen.getByTestId("op-commit-button")).toBeDisabled();
    expect(previewMock).not.toHaveBeenCalled();
  });

  it("选定范围并预演后可提交，改选后旧预览作废并禁用提交", async () => {
    previewMock.mockReset();
    previewMock.mockResolvedValue(makePreview());
    renderDialog();

    fireEvent.click(screen.getByTestId("shared-policy-split"));
    fireEvent.click(screen.getByTestId("shared-asin-B0UXAUD001"));
    fireEvent.click(screen.getByTestId("op-preview-button"));

    await waitFor(() => expect(screen.getByTestId("op-can-apply")).toHaveTextContent("可以提交"));
    expect(screen.getByTestId("op-commit-button")).toBeEnabled();
    expect(screen.getByTestId("op-commit-button")).toHaveTextContent("仅替换 1 个 ASIN 的主图");

    // 改选范围：旧预览必须立即作废
    fireEvent.click(screen.getByTestId("shared-asin-B0UXAUD002"));
    await waitFor(() => expect(screen.queryByTestId("op-preview")).not.toBeInTheDocument());
    expect(screen.getByTestId("op-commit-button")).toBeDisabled();
    expect(screen.getByTestId("op-preview-button")).toBeDisabled();
  });

  it("范围非法（全选）时不发起预演", () => {
    previewMock.mockReset();
    renderDialog();
    fireEvent.click(screen.getByTestId("shared-policy-split"));
    fireEvent.click(screen.getByTestId("shared-asin-B0UXAUD001"));
    fireEvent.click(screen.getByTestId("shared-asin-B0UXAUD002"));
    expect(screen.getByTestId("op-scope-hint")).toHaveTextContent("至少选择 1 个 ASIN");
    expect(screen.getByTestId("op-preview-button")).toBeDisabled();
  });
});
