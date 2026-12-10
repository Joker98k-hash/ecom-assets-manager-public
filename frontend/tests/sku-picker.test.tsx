import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { SkuPicker } from "../src/components/SkuPicker";

const items = [
  { id: "p1", sku_code: "001234", product_name: "不锈钢锅" },
  { id: "p2", sku_code: "001235", product_name: "硅胶铲" },
];

describe("SkuPicker", () => {
  it("SKU 与产品名称在同一选择器中合并展示", () => {
    render(<SkuPicker items={items} onSelect={() => undefined} />);
    const input = screen.getByPlaceholderText("输入 SKU 或产品名定位");
    fireEvent.focus(input);
    expect(screen.getByText("001234")).toBeInTheDocument();
    expect(screen.getByText("不锈钢锅")).toBeInTheDocument();
    expect(screen.getByText("001235")).toBeInTheDocument();
  });

  it("按 SKU 或产品名搜索并选择", () => {
    const onSelect = vi.fn();
    render(<SkuPicker items={items} onSelect={onSelect} />);
    const input = screen.getByPlaceholderText("输入 SKU 或产品名定位");
    fireEvent.focus(input);
    fireEvent.change(input, { target: { value: "001235" } });
    expect(screen.queryByText("不锈钢锅")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("option", { name: /001235/ }));
    expect(onSelect).toHaveBeenCalledWith(items[1]);
  });

  it("保留候选第 205 项和完整的长产品名称", () => {
    const longName = "车库用带侧围栏五层储物架（加厚黑色钢架，带调节脚和全部固定配件）";
    const many = Array.from({ length: 205 }, (_, index) => ({
      id: String(index),
      sku_code: String(index).padStart(6, "0"),
      product_name: index === 204 ? longName : `产品 ${index}`,
    }));
    const onSelect = vi.fn();
    render(<SkuPicker items={many} onSelect={onSelect} inline />);
    const input = screen.getByRole("combobox");
    fireEvent.focus(input);
    expect(screen.getAllByRole("option")).toHaveLength(205);
    fireEvent.change(input, { target: { value: "全部固定配件" } });
    expect(screen.getByRole("option")).toHaveTextContent(longName);
    fireEvent.keyDown(input, { key: "Enter" });
    expect(onSelect).toHaveBeenCalledWith(many[204]);
  });
});
