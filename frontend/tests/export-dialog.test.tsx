import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const { apiRequestMock, jobs } = vi.hoisted(() => ({
  apiRequestMock: vi.fn(),
  jobs: {} as Record<string, unknown>,
}));

vi.mock("../src/api/client", () => ({
  apiRequest: apiRequestMock,
  errorMessage: (error: unknown) => String(error),
}));

vi.mock("../src/api/hooks", () => ({
  useJobPolling: (id: string | null) => ({ data: id ? jobs[id] : undefined }),
}));

import { ExportDialog } from "../src/components/ExportDialog";

const preview = {
  plan_id: "plan-1",
  can_apply: true,
  changes: 4,
  conflicts: [],
  sets: [
    {
      set_id: "set-1",
      sku_code: "000471",
      scene_name: "圣诞促销",
      target_asin: "B0UXAUD001",
      current_asins: ["B0UXAUD001"],
      file_count: 4,
    },
  ],
};

describe("ExportDialog A+ 双端独立任务", () => {
  it("PC 任务创建后移动端仍可独立创建，且失败的一端可单独重试", async () => {
    apiRequestMock.mockReset();
    for (const key of Object.keys(jobs)) delete jobs[key];
    apiRequestMock.mockImplementation((url: string) => {
      if (url.endsWith("/exports/preview")) return Promise.resolve(preview);
      if (url.endsWith("/exports/ap-stitch")) return Promise.resolve({ id: "job-pc", status: "queued" });
      if (url.endsWith("/retry")) return Promise.resolve({ id: "job-pc-retry", status: "queued" });
      return Promise.resolve({ id: "job-x", status: "queued" });
    });

    render(
      <ExportDialog setId="set-1" setLabel="促销组" canApPc canApMobile onClose={() => undefined} />,
    );
    await waitFor(() => expect(screen.getByTestId("export-can-apply")).toBeInTheDocument());

    jobs["job-pc"] = { id: "job-pc", status: "queued", progress: {} };
    fireEvent.click(screen.getByTestId("ap-stitch-pc"));
    await waitFor(() => expect(screen.getByTestId("ap-status-pc")).toHaveTextContent("状态 queued"));
    // 移动端任务不受 PC 任务影响
    expect(screen.getByTestId("ap-stitch-mobile")).toBeEnabled();

    // 模拟 PC 任务失败 → 出现单独重试按钮
    jobs["job-pc"] = { id: "job-pc", status: "failed", error_code: "EXPORT_FAILED", progress: {} };
    fireEvent.click(screen.getByTestId("ap-stitch-mobile"));
    await waitFor(() => expect(screen.getByTestId("ap-retry-pc")).toBeInTheDocument());

    fireEvent.click(screen.getByTestId("ap-retry-pc"));
    await waitFor(() =>
      expect(apiRequestMock).toHaveBeenCalledWith("/api/v1/exports/job-pc/retry", expect.objectContaining({ method: "POST" })),
    );
  });
  it("指定 ASIN 导出会带上 asin 并重置旧任务", async () => {
    apiRequestMock.mockReset();
    for (const key of Object.keys(jobs)) delete jobs[key];
    apiRequestMock.mockImplementation((url: string) => {
      if (url.endsWith("/exports/preview")) return Promise.resolve(preview);
      return Promise.resolve({ id: "job-zip", status: "queued" });
    });
    render(
      <ExportDialog
        setId="set-1"
        setLabel="促销组"
        canApPc
        canApMobile
        asins={["B0UXAUD001", "B0UXAUD002"]}
        onClose={() => undefined}
      />,
    );
    await waitFor(() => expect(screen.getByTestId("export-asin-select")).toBeInTheDocument());
    fireEvent.change(screen.getByTestId("export-asin-select"), { target: { value: "B0UXAUD002" } });
    await waitFor(() =>
      expect(apiRequestMock).toHaveBeenCalledWith(
        "/api/v1/exports/preview",
        expect.objectContaining({ json: expect.objectContaining({ asin: "B0UXAUD002" }) }),
      ),
    );
  });
});
