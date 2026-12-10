import type { ReactNode } from "react";

interface ModalProps {
  title: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
  onClose: () => void;
  wide?: boolean;
  small?: boolean;
  testId?: string;
  subtitle?: ReactNode;
}

/** 统一弹窗外壳（与产品页 PreviewDialog 视觉一致）。 */
export function Modal({ title, children, footer, onClose, wide, small, testId, subtitle }: ModalProps) {
  return (
    <div className="modal-backdrop" role="presentation">
      <div
        className={`modal${wide ? " wide" : ""}${small ? " small" : ""}`}
        role="dialog"
        aria-modal="true"
        aria-label={typeof title === "string" ? title : undefined}
        data-testid={testId}
      >
        <div className="modal-head">
          <h2>{title}</h2>
          {subtitle ? <span className="badge">{subtitle}</span> : null}
          <button type="button" className="btn sm ghost" onClick={onClose} aria-label="关闭">
            ✕
          </button>
        </div>
        <div className="modal-body">{children}</div>
        {footer ? <div className="modal-foot">{footer}</div> : null}
      </div>
    </div>
  );
}
