import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ClipboardEvent as ReactClipboardEvent, KeyboardEvent as ReactKeyboardEvent } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import type { Product } from "../../api/types";
import type { ProductField } from "../../lib/paste";
import { FIELD_LABELS, REQUIRED_FIELDS } from "../../lib/sheet";
import type { RowValues } from "../../lib/sheet";

export interface GridRow {
  key: string;
  product: Product | null;
  values: RowValues;
  status: "edited" | "new" | null;
  displayNo: number;
}

export interface ActiveCell {
  rowKey: string;
  field: ProductField;
}

const ROW_HEIGHT = 40;

const COLUMN_WIDTHS: Record<ProductField, string> = {
  category: "160px",
  product_name: "minmax(220px, 1fr)",
  sku_code: "150px",
  spec: "110px",
  note: "180px",
};

interface ProductGridProps {
  rows: GridRow[];
  fields: ProductField[];
  onCellCommit: (rowKey: string, field: ProductField, value: string) => void;
  onPaste: (text: string, active: ActiveCell | null) => void;
  onUndo: () => void;
  onRemoveNewRow: (rowKey: string) => void;
  onRemoveProduct: (product: Product) => void;
  focusKey: string | null;
  onFocusHandled: () => void;
}

/**
 * 虚拟化可编辑表格（TanStack Virtual，支持 1000+ 行）：
 * - 单击选中单元格，再次单击/双击/回车进入编辑；Tab/Enter/方向键移动，Esc 取消；
 * - Ctrl+V 多行多列粘贴由上层解析后追加；Ctrl+Z 撤销内存中的未保存修改；
 * - 行号仅用于显示，写操作始终使用 row.product.id（target_sku_id）。
 */
export function ProductGrid({
  rows,
  fields,
  onCellCommit,
  onPaste,
  onUndo,
  onRemoveNewRow,
  onRemoveProduct,
  focusKey,
  onFocusHandled,
}: ProductGridProps) {
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const editingRef = useRef<ActiveCell | null>(null);
  const editValueRef = useRef("");
  const activeRef = useRef<ActiveCell | null>(null);
  const rowsRef = useRef(rows);
  rowsRef.current = rows;
  const fieldsRef = useRef(fields);
  fieldsRef.current = fields;

  const [active, setActive] = useState<ActiveCell | null>(null);
  const [editing, setEditing] = useState<ActiveCell | null>(null);
  const [editValue, setEditValue] = useState("");
  activeRef.current = active;

  const virtualizer = useVirtualizer({
    count: rows.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => ROW_HEIGHT,
    overscan: 12,
  });

  const setEditingCell = useCallback((cell: ActiveCell | null) => {
    editingRef.current = cell;
    setEditing(cell);
  }, []);

  useEffect(() => {
    if (editing && inputRef.current) {
      inputRef.current.focus();
      inputRef.current.select();
    }
  }, [editing]);

  const gridTemplate = useMemo(
    () => ["52px", ...fields.map((field) => COLUMN_WIDTHS[field]), "132px"].join(" "),
    [fields],
  );

  const moveTo = useCallback(
    (rowKey: string, field: ProductField) => {
      setActive({ rowKey, field });
      const index = rowsRef.current.findIndex((row) => row.key === rowKey);
      if (index >= 0) virtualizer.scrollToIndex(index, { align: "auto" });
    },
    [virtualizer],
  );

  const moveActive = useCallback(
    (cell: ActiveCell, direction: "up" | "down" | "left" | "right") => {
      const currentRows = rowsRef.current;
      const currentFields = fieldsRef.current;
      let rowIndex = currentRows.findIndex((row) => row.key === cell.rowKey);
      let fieldIndex = currentFields.indexOf(cell.field);
      if (rowIndex < 0 || fieldIndex < 0) return;
      if (direction === "up") {
        rowIndex = Math.max(rowIndex - 1, 0);
      } else if (direction === "down") {
        rowIndex = Math.min(rowIndex + 1, currentRows.length - 1);
      } else if (direction === "right") {
        fieldIndex += 1;
        if (fieldIndex >= currentFields.length) {
          fieldIndex = 0;
          rowIndex = Math.min(rowIndex + 1, currentRows.length - 1);
        }
      } else {
        fieldIndex -= 1;
        if (fieldIndex < 0) {
          fieldIndex = currentFields.length - 1;
          rowIndex = Math.max(rowIndex - 1, 0);
        }
      }
      const targetRow = currentRows[rowIndex];
      const targetField = currentFields[fieldIndex];
      if (targetRow && targetField) moveTo(targetRow.key, targetField);
    },
    [moveTo],
  );

  const commitEditing = useCallback(
    (move: "down" | "up" | "left" | "right" | "none") => {
      const cell = editingRef.current;
      if (!cell) return;
      const value = editValueRef.current;
      const row = rowsRef.current.find((item) => item.key === cell.rowKey);
      setEditingCell(null);
      if (row && row.values[cell.field] !== value) onCellCommit(cell.rowKey, cell.field, value);
      if (move !== "none") moveActive(cell, move);
      scrollRef.current?.focus();
    },
    [moveActive, onCellCommit, setEditingCell],
  );

  const startEdit = useCallback(
    (rowKey: string, field: ProductField) => {
      const row = rowsRef.current.find((item) => item.key === rowKey);
      if (!row) return;
      setActive({ rowKey, field });
      editValueRef.current = row.values[field];
      setEditValue(row.values[field]);
      setEditingCell({ rowKey, field });
    },
    [setEditingCell],
  );

  useEffect(() => {
    if (!focusKey) return;
    const index = rowsRef.current.findIndex((row) => row.key === focusKey);
    const field = fieldsRef.current[0] ?? "category";
    if (index >= 0) {
      setActive({ rowKey: focusKey, field });
      virtualizer.scrollToIndex(index, { align: "center" });
    }
    onFocusHandled();
  }, [focusKey, onFocusHandled, virtualizer]);

  useEffect(() => {
    if (active && !rows.some((row) => row.key === active.rowKey)) setActive(null);
  }, [active, rows]);

  const handleKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (editingRef.current) return;
    const isModifier = event.ctrlKey || event.metaKey;
    if (isModifier && event.key.toLowerCase() === "z") {
      event.preventDefault();
      onUndo();
      return;
    }
    if (isModifier) return;
    const currentRows = rowsRef.current;
    const currentFields = fieldsRef.current;
    if (currentRows.length === 0) return;
    const cell = activeRef.current;
    if (!cell) {
      const firstRow = currentRows[0];
      const firstField = currentFields[0];
      if (firstRow && firstField) {
        event.preventDefault();
        moveTo(firstRow.key, firstField);
      }
      return;
    }
    const key = event.key;
    if (key === "ArrowDown") {
      event.preventDefault();
      moveActive(cell, "down");
    } else if (key === "ArrowUp") {
      event.preventDefault();
      moveActive(cell, "up");
    } else if (key === "ArrowRight") {
      event.preventDefault();
      moveActive(cell, "right");
    } else if (key === "ArrowLeft") {
      event.preventDefault();
      moveActive(cell, "left");
    } else if (key === "Tab") {
      event.preventDefault();
      moveActive(cell, event.shiftKey ? "left" : "right");
    } else if (key === "Enter" || key === "F2") {
      event.preventDefault();
      startEdit(cell.rowKey, cell.field);
    } else if (key === "Escape") {
      setActive(null);
    } else if (key === "Delete" || key === "Backspace") {
      event.preventDefault();
      onCellCommit(cell.rowKey, cell.field, "");
    }
  };

  const handlePaste = (event: ReactClipboardEvent<HTMLDivElement>) => {
    const text = event.clipboardData?.getData("text/plain") ?? "";
    if (!text) return;
    const editingCell = editingRef.current;
    if (editingCell && !/[\t\n\r,]/.test(text)) return; // 单值粘贴交给输入框原生行为
    event.preventDefault();
    const activeCell = editingCell ?? activeRef.current;
    if (editingCell) {
      const row = rowsRef.current.find((item) => item.key === editingCell.rowKey);
      if (row && row.values[editingCell.field] !== editValueRef.current) {
        onCellCommit(editingCell.rowKey, editingCell.field, editValueRef.current);
      }
      setEditingCell(null);
    }
    onPaste(text, activeCell);
  };

  const handleCellClick = (rowKey: string, field: ProductField) => {
    scrollRef.current?.focus();
    if (active?.rowKey === rowKey && active.field === field) startEdit(rowKey, field);
    else setActive({ rowKey, field });
  };

  const virtualItems = virtualizer.getVirtualItems();

  return (
    <div
      className="sheet-wrap"
      ref={scrollRef}
      tabIndex={0}
      role="grid"
      aria-label="产品资料表格"
      data-testid="product-grid"
      onKeyDown={handleKeyDown}
      onPaste={handlePaste}
    >
      <div className="sheet-inner">
        <div className="sheet-headrow" style={{ gridTemplateColumns: gridTemplate }}>
          <div className="sheet-headcell">#</div>
          {fields.map((field) => (
            <div key={field} className="sheet-headcell">
              {FIELD_LABELS[field]}
              {REQUIRED_FIELDS.includes(field) ? <span className="req">✱</span> : null}
            </div>
          ))}
          <div className="sheet-headcell">状态</div>
        </div>

        {rows.length === 0 ? (
          <div className="sheet-empty">
            暂无数据。可点击右上角「导入 XLSX / CSV / TSV」上传产品资料，或点击表格后按 Ctrl+V 粘贴「品类 / 产品名称 / SKU」三列。
          </div>
        ) : (
          <div style={{ height: virtualizer.getTotalSize(), position: "relative" }}>
            {virtualItems.map((virtualRow) => {
              const row = rows[virtualRow.index];
              if (!row) return null;
              return (
                <div
                  key={row.key}
                  className={`sheet-row${row.status === "edited" ? " edited" : ""}${row.status === "new" ? " is-new" : ""}`}
                  data-row-key={row.key}
                  style={{
                    position: "absolute",
                    top: 0,
                    left: 0,
                    width: "100%",
                    height: virtualRow.size,
                    transform: `translateY(${virtualRow.start}px)`,
                    gridTemplateColumns: gridTemplate,
                  }}
                >
                  <div className="sheet-cell rowno" title="显示行号（不参与数据库写入）">
                    {row.displayNo}
                  </div>
                  {fields.map((field) => {
                    const isActive = active?.rowKey === row.key && active.field === field;
                    const isEditing = editing?.rowKey === row.key && editing.field === field;
                    return (
                      <div
                        key={field}
                        role="gridcell"
                        data-cell={`${row.key}:${field}`}
                        className={`sheet-cell${field === "sku_code" ? " sku" : ""}${isActive ? " selected" : ""}${isEditing ? " editing" : ""}`}
                        onClick={() => handleCellClick(row.key, field)}
                        onDoubleClick={() => startEdit(row.key, field)}
                      >
                        {isEditing ? (
                          <input
                            ref={inputRef}
                            className="cell-input"
                            data-testid="cell-editor"
                            value={editValue}
                            onChange={(event) => {
                              editValueRef.current = event.target.value;
                              setEditValue(event.target.value);
                            }}
                            onBlur={() => commitEditing("none")}
                            onKeyDown={(event) => {
                              // 阻止冒泡：提交后 editingRef 立即清空，若事件继续冒泡会被容器当成「开始编辑下一个单元格」。
                              if (event.key === "Escape") {
                                event.preventDefault();
                                event.stopPropagation();
                                setEditingCell(null);
                                scrollRef.current?.focus();
                              } else if (event.key === "Enter") {
                                event.preventDefault();
                                event.stopPropagation();
                                commitEditing("down");
                              } else if (event.key === "Tab") {
                                event.preventDefault();
                                event.stopPropagation();
                                commitEditing(event.shiftKey ? "left" : "right");
                              }
                            }}
                          />
                        ) : row.values[field] ? (
                          <span className="cell-text">{row.values[field]}</span>
                        ) : (
                          <span className="cell-text cell-placeholder">—</span>
                        )}
                      </div>
                    );
                  })}
                  <div className="sheet-cell status">
                    {row.status === "new" ? <span className="tag hot">新增</span> : null}
                    {row.status === "edited" ? <span className="tag blue">已修改</span> : null}
                    {row.product ? (
                      <button type="button" className="btn sm danger" data-testid="product-delete"
                        aria-label={`删除产品资料 ${row.product.sku_code}`}
                        onClick={() => { if (row.product) onRemoveProduct(row.product); }}>
                        删除
                      </button>
                    ) : null}
                    {row.status === "new" ? (
                      <button
                        type="button"
                        className="btn sm ghost"
                        title="移除该新增行"
                        onClick={(event) => {
                          event.stopPropagation();
                          onRemoveNewRow(row.key);
                        }}
                      >
                        移除
                      </button>
                    ) : null}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
