import { useMemo, useState } from "react";

export interface SkuPickerItem {
  id: string;
  sku_code: string;
  product_name: string;
}

interface SkuPickerProps {
  items: SkuPickerItem[];
  onSelect: (item: SkuPickerItem) => void;
  label?: string;
  placeholder?: string;
  maxResults?: number;
  /** 已选 SKU 的展示文案（例：「E2E001 · E2E产品甲」），配合 onClear 使用。 */
  selectedLabel?: string | null;
  onClear?: () => void;
  inputTestId?: string;
  wrapTestId?: string;
}

/**
 * SKU 选择器：SKU 与产品名称合并展示、同一输入框搜索（对应业务不变量 2）。
 * 供产品资料页、工作台与全库筛选复用。
 *
 * 交互约定（依据用户实测反馈）：
 * - 未选中时只有一个输入框（label 为空时不再渲染标题行，避免「文案 + 输入框」重复）；
 * - 选中后输入框收起，只显示已选标签，点 ✕ 清空并重新展开输入；
 * - 未输入关键字时列出全部候选（可滚动），不再默认只给 8 条。
 */
export function SkuPicker({
  items,
  onSelect,
  label = "",
  placeholder = "输入 SKU 或产品名定位",
  maxResults = 200,
  selectedLabel,
  onClear,
  inputTestId = "sku-picker-input",
  wrapTestId = "sku-picker",
}: SkuPickerProps) {
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState(false);
  const [highlight, setHighlight] = useState(0);

  const collapsible = typeof onClear === "function";

  const { results, truncated, matched } = useMemo(() => {
    const term = query.trim().toLowerCase();
    const filtered = term
      ? items.filter((item) =>
          `${item.sku_code} ${item.product_name}`.toLowerCase().includes(term),
        )
      : items;
    return {
      results: filtered.slice(0, maxResults),
      truncated: filtered.length > maxResults,
      matched: filtered.length,
    };
  }, [items, query, maxResults]);

  const choose = (item: SkuPickerItem) => {
    onSelect(item);
    setQuery("");
    setOpen(false);
    setEditing(false);
  };

  const activeIndex = Math.min(highlight, Math.max(results.length - 1, 0));
  const showInput = !collapsible || !selectedLabel || editing;

  return (
    <div className="sku-picker" data-testid={wrapTestId}>
      {label ? (
        <label className="sku-picker-label" htmlFor={`${wrapTestId}-input`}>
          {label}
        </label>
      ) : null}
      <div className="sku-picker-box">
        {selectedLabel && !editing ? (
          <span className="sku-selected" data-testid="sku-selected">
            <span className="mono">{selectedLabel}</span>
            <button
              type="button"
              className="sku-selected-clear"
              onClick={() => {
                onClear?.();
                setEditing(true);
              }}
              aria-label="清除已选 SKU"
            >
              ✕
            </button>
          </span>
        ) : null}
        {showInput ? (
          <input
            id={`${wrapTestId}-input`}
            data-testid={inputTestId}
            className="input"
            placeholder={placeholder}
            value={query}
            autoComplete="off"
            onChange={(event) => {
              setQuery(event.target.value);
              setHighlight(0);
              setOpen(true);
            }}
            onFocus={() => setOpen(true)}
            onBlur={() => {
              window.setTimeout(() => setOpen(false), 120);
            }}
            onKeyDown={(event) => {
              if (event.key === "ArrowDown") {
                event.preventDefault();
                setHighlight((current) => Math.min(current + 1, results.length - 1));
              } else if (event.key === "ArrowUp") {
                event.preventDefault();
                setHighlight((current) => Math.max(current - 1, 0));
              } else if (event.key === "Enter" && results[activeIndex]) {
                event.preventDefault();
                choose(results[activeIndex]);
              } else if (event.key === "Escape") {
                setOpen(false);
                if (selectedLabel) setEditing(false);
              }
            }}
          />
        ) : null}
        {open ? (
          <ul className="sku-picker-list" role="listbox" aria-label="SKU 候选">
            {results.length === 0 ? (
              <li className="sku-picker-empty">没有匹配的 SKU</li>
            ) : (
              results.map((item, index) => (
                <li key={item.id}>
                  <button
                    type="button"
                    role="option"
                    aria-selected={index === activeIndex}
                    className={`sku-picker-option${index === activeIndex ? " active" : ""}`}
                    onMouseDown={(event) => event.preventDefault()}
                    onClick={() => choose(item)}
                  >
                    <span className="mono">{item.sku_code}</span>
                    <span className="sku-picker-name">{item.product_name}</span>
                  </button>
                </li>
              ))
            )}
            {truncated ? (
              <li className="sku-picker-empty">
                共 {matched} 项，仅显示前 {maxResults} 项，请输入关键字缩小范围
              </li>
            ) : null}
          </ul>
        ) : null}
      </div>
    </div>
  );
}
