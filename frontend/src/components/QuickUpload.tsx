import { useRef, useState } from "react";
import { uploadAssets } from "../api/hooks";
import { errorMessage } from "../api/client";
import { useToast } from "./Toast";

const STATUS_LABEL: Record<string, string> = {
  unclassified: "待归类",
  library: "素材库",
  reference: "参考图",
};

interface QuickUploadProps {
  /** 上传后直接进入的素材状态：不需要选择 SKU、场景或目标组。 */
  initialStatus: "unclassified" | "library" | "reference";
  label?: string;
  testId?: string;
  onUploaded?: () => void;
}

/**
 * 快速上传：选图即入库，不要求先登记 SKU / 场景 / 素材组。
 * 上传后可在列表里打标、批量归类；参考图则直接进入参考图库。
 */
export function QuickUpload({ initialStatus, label, testId = "quick-upload", onUploaded }: QuickUploadProps) {
  const toast = useToast();
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [busy, setBusy] = useState(false);

  const handleFiles = async (fileList: FileList | null) => {
    const files = Array.from(fileList ?? []);
    if (files.length === 0) return;
    setBusy(true);
    try {
      const result = await uploadAssets(files, initialStatus);
      const ok = result.items.length;
      const failed = result.failed.length;
      if (failed === 0) {
        toast.push(`已上传 ${ok} 张到${STATUS_LABEL[initialStatus] ?? initialStatus}`);
      } else {
        toast.push(
          `已上传 ${ok} 张，${failed} 张失败：${result.failed
            .slice(0, 3)
            .map((item) => `${item.file_name}（${item.message}）`)
            .join("；")}`,
          "error",
        );
      }
      if (ok > 0) onUploaded?.();
    } catch (error) {
      toast.push(`上传失败：${errorMessage(error)}`, "error");
    } finally {
      setBusy(false);
      if (inputRef.current) inputRef.current.value = "";
    }
  };

  return (
    <>
      <input
        ref={inputRef}
        type="file"
        accept="image/*"
        multiple
        style={{ display: "none" }}
        onChange={(event) => void handleFiles(event.target.files)}
        data-testid={`${testId}-input`}
      />
      <button
        type="button"
        className="btn primary"
        disabled={busy}
        onClick={() => inputRef.current?.click()}
        data-testid={testId}
      >
        {busy ? "上传中…" : (label ?? `上传到${STATUS_LABEL[initialStatus] ?? initialStatus}`)}
      </button>
    </>
  );
}
