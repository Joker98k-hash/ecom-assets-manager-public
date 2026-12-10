import { useMemo, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { apiRequest, errorMessage } from "../../api/client";
import type { CommitResult, ImportBatch, ImportMode, Product } from "../../api/types";
import { useAuth } from "../../auth/AuthProvider";
import { OperationDialog } from "../../components/OperationDialog";
import { PreviewDialog } from "../../components/PreviewDialog";
import { SkuPicker } from "../../components/SkuPicker";
import { useToast } from "../../components/Toast";
import { parsePastedText } from "../../lib/paste";
import type { ProductField } from "../../lib/paste";
import {
  addEmptyRow,
  applyBulk,
  changedRowValues,
  collectPreviewRows,
  emptySheet,
  emptyValues,
  isNewRowKey,
  removeNewRow,
  undoSheet,
  updateRowValues,
  valuesFromProduct,
} from "../../lib/sheet";
import type { CellUpdate, RowValues, SheetState } from "../../lib/sheet";
import { ProductGrid } from "./ProductGrid";
import type { ActiveCell, GridRow } from "./ProductGrid";
import { CATEGORIES_QUERY_KEY, PRODUCTS_QUERY_KEY, useCategories, useProducts } from "./useProducts";

type SortField = "sku_code" | "product_name" | "category";
type SortDir = "asc" | "desc";

const SORT_OPTIONS: { value: string; label: string; field: SortField; dir: SortDir }[] = [
  { value: "sku_code:asc", label: "SKU 升序", field: "sku_code", dir: "asc" },
  { value: "sku_code:desc", label: "SKU 降序", field: "sku_code", dir: "desc" },
  { value: "product_name:asc", label: "产品名称升序", field: "product_name", dir: "asc" },
  { value: "product_name:desc", label: "产品名称降序", field: "product_name", dir: "desc" },
  { value: "category:asc", label: "品类升序", field: "category", dir: "asc" },
  { value: "category:desc", label: "品类降序", field: "category", dir: "desc" },
];

const IMPORT_MODE: ImportMode = "upsert";

export function ProductSheetPage() {
  const { status } = useAuth();
  const authenticated = status === "authenticated";
  const toast = useToast();
  const queryClient = useQueryClient();
  const productsQuery = useProducts(authenticated);
  const categoriesQuery = useCategories(authenticated);

  const products = productsQuery.data?.items ?? [];
  const total = productsQuery.data?.total ?? 0;
  const categories = categoriesQuery.data ?? [];

  const [sheet, setSheet] = useState<SheetState>(emptySheet);
  const [query, setQuery] = useState("");
  const [categoryId, setCategoryId] = useState("");
  const [sortField, setSortField] = useState<SortField>("sku_code");
  const [sortDir, setSortDir] = useState<SortDir>("asc");
  const [showExtra, setShowExtra] = useState(false);
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState<{ batch: ImportBatch; source: "file" | "table" } | null>(null);
  const [deleteProduct, setDeleteProduct] = useState<Product | null>(null);
  const [focusKey, setFocusKey] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const fields: ProductField[] = showExtra
    ? ["category", "product_name", "sku_code", "spec", "note"]
    : ["category", "product_name", "sku_code"];

  const draftRows = useMemo(() => collectPreviewRows(products, sheet), [products, sheet]);
  const draftCount = draftRows.length;

  const categoryName = categories.find((category) => category.id === categoryId)?.name ?? "";
  const term = query.trim().toLowerCase();

  const effectiveRows = useMemo(
    () => products.map((product) => ({ product, values: sheet.edits[product.id] ?? valuesFromProduct(product) })),
    [products, sheet.edits],
  );

  const filteredExisting = useMemo(() => {
    return effectiveRows.filter(({ values }) => {
      if (categoryId && values.category !== categoryName) return false;
      if (!term) return true;
      return `${values.sku_code} ${values.product_name} ${values.category}`.toLowerCase().includes(term);
    });
  }, [effectiveRows, categoryId, categoryName, term]);

  const sortedExisting = useMemo(() => {
    const copy = [...filteredExisting];
    copy.sort((left, right) => {
      const leftValue = left.values[sortField] ?? "";
      const rightValue = right.values[sortField] ?? "";
      const compared = leftValue.localeCompare(rightValue, "zh-CN", { numeric: true, sensitivity: "base" });
      return sortDir === "asc" ? compared : -compared;
    });
    return copy;
  }, [filteredExisting, sortField, sortDir]);

  const filteredNewRows = useMemo(() => {
    return sheet.newRows.filter((row) => {
      if (categoryId && row.values.category !== categoryName) return false;
      if (!term) return true;
      return `${row.values.sku_code} ${row.values.product_name} ${row.values.category}`.toLowerCase().includes(term);
    });
  }, [sheet.newRows, categoryId, categoryName, term]);

  const gridRows: GridRow[] = useMemo(() => {
    const result: GridRow[] = sortedExisting.map(({ product, values }, index) => ({
      key: product.id,
      product,
      values,
      status: changedRowValues(product, sheet) ? "edited" : null,
      displayNo: index + 1,
    }));
    filteredNewRows.forEach((row, index) => {
      result.push({
        key: row.key,
        product: null,
        values: row.values,
        status: "new",
        displayNo: sortedExisting.length + index + 1,
      });
    });
    return result;
  }, [sortedExisting, filteredNewRows, sheet]);

  const handleCellCommit = (rowKey: string, field: ProductField, value: string) => {
    setSheet((prev) => {
      if (isNewRowKey(rowKey)) {
        const row = prev.newRows.find((item) => item.key === rowKey);
        if (!row || row.values[field] === value) return prev;
        return updateRowValues(prev, rowKey, { ...row.values, [field]: value });
      }
      const product = products.find((item) => item.id === rowKey);
      if (!product) return prev;
      const base = prev.edits[product.id] ?? valuesFromProduct(product);
      if (base[field] === value) return prev;
      return updateRowValues(prev, rowKey, { ...base, [field]: value });
    });
  };

  const handlePaste = (text: string, active: ActiveCell | null) => {
    const parsed = parsePastedText(text);
    if (!parsed) return;

    if (parsed.singleColumn) {
      if (!active) {
        toast.push("请先选中一个单元格，再粘贴单列数据", "info");
        return;
      }
      if (parsed.singleValues.length === 1) {
        handleCellCommit(active.rowKey, active.field, parsed.singleValues[0]);
        toast.push("已粘贴到当前单元格（未保存）", "info");
        return;
      }
      const updates: CellUpdate[] = [];
      const appended: RowValues[] = [];
      const startIndex = gridRows.findIndex((row) => row.key === active.rowKey);
      parsed.singleValues.forEach((value, offset) => {
        const target = gridRows[(startIndex < 0 ? 0 : startIndex) + offset];
        if (target) {
          updates.push({ rowKey: target.key, values: { ...target.values, [active.field]: value } });
        } else {
          appended.push({ ...emptyValues(), [active.field]: value });
        }
      });
      setSheet((prev) => applyBulk(prev, updates, appended));
      toast.push(`已粘贴 ${parsed.singleValues.length} 行到「${active.field}」列（未保存）`, "info");
      return;
    }

    const newValues: RowValues[] = parsed.records.map((record) => ({ ...emptyValues(), ...record }));
    if (newValues.length === 0) return;
    setSheet((prev) => applyBulk(prev, [], newValues));
    if (parsed.conflicts > 0) {
      toast.push(`已粘贴 ${newValues.length} 行，待保存；批内 ${parsed.conflicts} 个重复且内容不同的 SKU，请核对`, "error");
    } else {
      toast.push(`已粘贴 ${newValues.length} 行，待保存`);
    }
  };

  const handleUndo = () => {
    if (sheet.history.length === 0) {
      toast.push("没有可撤销的未保存修改", "info");
      return;
    }
    setSheet((prev) => undoSheet(prev));
    toast.push("已撤销上一步未保存修改", "info");
  };

  const handleAddRow = () => {
    const next = addEmptyRow(sheet);
    setSheet(next);
    const created = next.newRows[next.newRows.length - 1];
    if (created) setFocusKey(created.key);
  };

  const handleRemoveNewRow = (rowKey: string) => {
    setSheet((prev) => removeNewRow(prev, rowKey));
  };

  const handleSave = async () => {
    if (draftCount === 0) {
      toast.push("没有待保存的变更", "info");
      return;
    }
    setBusy(true);
    try {
      const batch = await apiRequest<ImportBatch>("/api/v1/product-imports/preview-rows", {
        json: {
          rows: draftRows,
          mode: IMPORT_MODE,
          source_kind: "table_edit",
          source_name: "表格编辑",
        },
      });
      setPreview({ batch, source: "table" });
    } catch (error) {
      toast.push(errorMessage(error), "error");
    } finally {
      setBusy(false);
    }
  };

  const handleFileChange = async (file: File | undefined) => {
    if (!file) return;
    setBusy(true);
    try {
      const formData = new FormData();
      formData.append("file", file);
      formData.append("mode", IMPORT_MODE);
      const batch = await apiRequest<ImportBatch>("/api/v1/product-imports/preview-file", { formData });
      setPreview({ batch, source: "file" });
    } catch (error) {
      toast.push(errorMessage(error), "error");
    } finally {
      setBusy(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  const handleCommitted = (result: CommitResult) => {
    setPreview(null);
    setSheet(emptySheet());
    toast.push(`提交完成：新增 ${result.created}，更新 ${result.updated}，跳过 ${result.skipped}`);
    void queryClient.invalidateQueries({ queryKey: PRODUCTS_QUERY_KEY });
    void queryClient.invalidateQueries({ queryKey: CATEGORIES_QUERY_KEY });
  };

  const handleProductDeleted = (product: Product) => {
    setDeleteProduct(null);
    toast.push(`已删除产品资料 ${product.sku_code}`);
    void queryClient.invalidateQueries({ queryKey: PRODUCTS_QUERY_KEY });
    void queryClient.invalidateQueries({ queryKey: CATEGORIES_QUERY_KEY });
    void queryClient.invalidateQueries({ queryKey: ["filters"] });
    void queryClient.invalidateQueries({ queryKey: ["attach-scenes", product.id] });
    void queryClient.invalidateQueries({ queryKey: ["assets"] });
  };

  const resetFilters = () => {
    setQuery("");
    setCategoryId("");
    setSortField("sku_code");
    setSortDir("asc");
  };

  const sortValue = `${sortField}:${sortDir}`;
  const loadedLabel = productsQuery.isLoading ? "—" : `${products.length}/${total}`;

  return (
    <section data-testid="product-sheet-page">
      <div className="page-intro">
        <div>
          <div className="kicker">PRODUCT MASTER</div>
          <h1>产品资料</h1>
          <p>像电子表格一样直接编辑或粘贴「品类 / 产品名称 / SKU」；保存时按 SKU 校验并预览差异后再提交。</p>
        </div>
        <div className="page-actions">
          <button type="button" className="btn" onClick={handleAddRow} disabled={busy}>
            ＋ 新增空行
          </button>
          <button type="button" className="btn" onClick={() => fileInputRef.current?.click()} disabled={busy}>
            {busy ? "处理中…" : "导入 XLSX / CSV / TSV"}
          </button>
          <button type="button" className="btn" onClick={handleUndo} disabled={sheet.history.length === 0}>
            撤销未保存
          </button>
          <button
            type="button"
            className="btn primary"
            onClick={() => void handleSave()}
            disabled={busy || draftCount === 0}
            data-testid="save-button"
          >
            保存变更{draftCount > 0 ? `（${draftCount}）` : ""}
          </button>
          <input
            ref={fileInputRef}
            type="file"
            accept=".xlsx,.csv,.tsv"
            className="hidden"
            data-testid="file-input"
            onChange={(event) => void handleFileChange(event.target.files?.[0])}
          />
        </div>
      </div>

      <div className="info-cards">
        <div className="metric">
          <span>产品 SKU</span>
          <div className="metric-value">
            <b data-testid="product-total">{productsQuery.isLoading ? "—" : total}</b>
            <small>条（已加载 {loadedLabel}）</small>
          </div>
        </div>
        <div className="metric">
          <span>产品品类</span>
          <div className="metric-value">
            <b data-testid="category-total">{categoriesQuery.isLoading ? "—" : categories.length}</b>
            <small>类</small>
          </div>
        </div>
        <div className="metric">
          <span>待保存变更</span>
          <div className="metric-value">
            <b data-testid="draft-count">{draftCount}</b>
            <small>行（内存草稿，未写入服务端）</small>
          </div>
        </div>
      </div>

      <div className="banner">
        <span>
          粘贴提示：在 Excel / WPS 复制「品类、产品、SKU」列，点击表格后按 Ctrl+V 批量新增；双击单元格编辑，Esc 取消、Tab / Enter 移动、Ctrl+Z 撤销未保存修改。
        </span>
      </div>

      {productsQuery.isError ? (
        <div className="banner warn">
          <span>加载产品资料失败：{errorMessage(productsQuery.error)}</span>
          <button type="button" className="btn sm" onClick={() => void productsQuery.refetch()}>
            重试
          </button>
        </div>
      ) : null}

      {!productsQuery.isLoading && !productsQuery.isError && products.length === 0 ? (
        <div className="banner warn">
          <span>
            尚无产品资料：请上传真实产品资料文件（.xlsx / .csv / .tsv）或粘贴三列文本后再保存。系统不会自动导入任何示例数据。
          </span>
        </div>
      ) : null}

      <div className="toolbar">
        <div className="search-box">
          <input
            className="input"
            placeholder="搜索 SKU / 产品名"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            data-testid="product-search"
          />
        </div>
        <select
          className="select"
          value={categoryId}
          onChange={(event) => setCategoryId(event.target.value)}
          aria-label="品类筛选"
          data-testid="category-filter"
        >
          <option value="">全部品类</option>
          {categories.map((category) => (
            <option key={category.id} value={category.id}>
              {category.name}（{category.product_count}）
            </option>
          ))}
        </select>
        <select
          className="select"
          value={sortValue}
          onChange={(event) => {
            const option = SORT_OPTIONS.find((item) => item.value === event.target.value);
            if (!option) return;
            setSortField(option.field);
            setSortDir(option.dir);
          }}
          aria-label="排序"
          data-testid="sort-select"
        >
          {SORT_OPTIONS.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
        <label className="check">
          <input type="checkbox" checked={showExtra} onChange={(event) => setShowExtra(event.target.checked)} />
          显示规格 / 备注列
        </label>
        <button type="button" className="btn sm" onClick={resetFilters} data-testid="reset-filters">
          清空筛选
        </button>
        <span className="spacer" />
        <SkuPicker items={products} onSelect={(item) => setQuery(item.sku_code)} label="快速定位" />
        <span className="hint">
          显示 {gridRows.length} 行 · 已加载 {loadedLabel}
        </span>
      </div>

      <div className="section section-pad">
        <ProductGrid
          rows={gridRows}
          fields={fields}
          onCellCommit={handleCellCommit}
          onPaste={handlePaste}
          onUndo={handleUndo}
          onRemoveNewRow={handleRemoveNewRow}
          onRemoveProduct={(product) => {
            if (changedRowValues(product, sheet)) {
              toast.push("这行有未保存的修改，请先保存或撤销。", "info");
              return;
            }
            setDeleteProduct(product);
          }}
          focusKey={focusKey}
          onFocusHandled={() => setFocusKey(null)}
        />
        <div className="sheet-foot">
          <span>
            共 {productsQuery.isLoading ? "—" : total} 条 · 显示 {gridRows.length} 行 · 待保存 {draftCount} 行
          </span>
          <span className="spacer" />
          <span>写操作按数据库 ID（target_sku_id）锁定记录；SKU 全文本处理，前导零不会被丢弃。</span>
        </div>
      </div>

      {preview ? (
        <PreviewDialog
          batch={preview.batch}
          source={preview.source}
          onClose={() => setPreview(null)}
          onCommitted={handleCommitted}
        />
      ) : null}
      {deleteProduct ? (
        <OperationDialog
          title={`删除产品资料 · ${deleteProduct.sku_code}`}
          operation="product.delete"
          payload={{ sku_id: deleteProduct.id, expected_revision: deleteProduct.revision }}
          confirmLabel="删除产品资料"
          onClose={() => setDeleteProduct(null)}
          onCommitted={() => handleProductDeleted(deleteProduct)}
          testId="delete-product-dialog"
        />
      ) : null}
    </section>
  );
}
