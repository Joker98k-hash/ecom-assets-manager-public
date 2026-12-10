import { useState } from "react";
import { Modal } from "./Modal";

interface TextPromptDialogProps {
  title: string;
  label: string;
  initialValue?: string;
  placeholder?: string;
  confirmLabel?: string;
  hint?: string;
  testId?: string;
  multiline?: boolean;
  onCancel: () => void;
  onSubmit: (value: string) => void;
}

export function TextPromptDialog({
  title,
  label,
  initialValue = "",
  placeholder,
  confirmLabel = "继续",
  hint,
  testId = "text-prompt",
  multiline = false,
  onCancel,
  onSubmit,
}: TextPromptDialogProps) {
  const [value, setValue] = useState(initialValue);
  const disabled = value.trim() === "";
  return (
    <Modal
      title={title}
      onClose={onCancel}
      small
      testId={testId}
      footer={
        <>
          <span className="spacer" />
          <button type="button" className="btn" onClick={onCancel}>
            取消
          </button>
          <button type="button" className="btn primary" disabled={disabled} onClick={() => onSubmit(value.trim())}>
            {confirmLabel}
          </button>
        </>
      }
    >
      <label className="field">
        <span>{label}</span>
        {multiline ? (
          <textarea rows={3} value={value} placeholder={placeholder} onChange={(event) => setValue(event.target.value)} />
        ) : (
          <input value={value} placeholder={placeholder} autoFocus onChange={(event) => setValue(event.target.value)} />
        )}
      </label>
      {hint ? <p className="small muted" style={{ marginTop: 8 }}>{hint}</p> : null}
    </Modal>
  );
}
