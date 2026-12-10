import { useState } from "react";
import { errorMessage } from "../api/client";
import { usePatchViewGroup } from "../api/hooks";
import type { ViewConfig, ViewDefaults } from "../api/types";
import { Modal } from "../components/Modal";
import { useToast } from "../components/Toast";

interface ViewSettingsPanelProps {
  viewDefaults: ViewDefaults;
  onClose: () => void;
}

function NumberField({
  label,
  value,
  testId,
  min = 1,
  max = 2000,
  onChange,
}: {
  label: string;
  value: number;
  testId: string;
  min?: number;
  max?: number;
  onChange: (value: number) => void;
}) {
  return (
    <label className="field compact">
      <span>{label}</span>
      <input
        type="number"
        min={min}
        max={max}
        value={value}
        data-testid={testId}
        onChange={(event) => onChange(Number(event.target.value))}
      />
    </label>
  );
}

function GroupEditor({
  group,
  label,
  config,
  onChange,
}: {
  group: "normal" | "ap";
  label: string;
  config: ViewConfig;
  onChange: (config: ViewConfig) => void;
}) {
  return (
    <fieldset className="fieldset">
      <legend>{label}</legend>
      <div className="form-row">
        <label className="field compact">
          <span>密度模式</span>
          <select
            value={config.mode}
            onChange={(event) => onChange({ ...config, mode: event.target.value as ViewConfig["mode"] })}
            data-testid={`${group}-mode`}
          >
            <option value="columns">固定列数</option>
            <option value="auto">自动密度</option>
          </select>
        </label>
        <NumberField
          label="列数"
          value={config.columns}
          min={1}
          max={20}
          testId={`${group}-columns`}
          onChange={(columns) => onChange({ ...config, columns })}
        />
        <NumberField
          label="目标宽度 px"
          value={config.target_width_px}
          testId={`${group}-target-width`}
          onChange={(target_width_px) => onChange({ ...config, target_width_px })}
        />
        <NumberField
          label="最小卡片 px"
          value={config.min_card_px}
          testId={`${group}-min-card`}
          onChange={(min_card_px) => onChange({ ...config, min_card_px })}
        />
        <NumberField
          label="间距 px"
          value={config.gap_px}
          testId={`${group}-gap`}
          onChange={(gap_px) => onChange({ ...config, gap_px })}
        />
      </div>
    </fieldset>
  );
}

/** 普通 / A+ 独立网格布局设置：保存到 GET/PATCH /settings 的 view_defaults，立即生效且重启恢复。 */
export function ViewSettingsPanel({ viewDefaults, onClose }: ViewSettingsPanelProps) {
  const [normal, setNormal] = useState<ViewConfig>({ ...viewDefaults.normal });
  const [ap, setAp] = useState<ViewConfig>({ ...viewDefaults.ap });
  const patch = usePatchViewGroup();
  const toast = useToast();
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      await patch.mutateAsync({ group: "normal", config: normal });
      await patch.mutateAsync({ group: "ap", config: ap });
      toast.push("布局设置已保存（普通与 A+ 独立生效）");
      onClose();
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      title="网格布局设置"
      subtitle="普通 / A+ 独立"
      onClose={onClose}
      wide
      testId="layout-settings"
      footer={
        <>
          <span className="small muted">唯一来源：/settings view_defaults；保存后立即生效，刷新/重启后恢复。</span>
          <span className="spacer" />
          <button type="button" className="btn" onClick={onClose} disabled={saving}>
            取消
          </button>
          <button type="button" className="btn primary" onClick={() => void save()} disabled={saving} data-testid="layout-save">
            {saving ? "保存中…" : "保存布局"}
          </button>
        </>
      }
    >
      <GroupEditor group="normal" label="普通图片网格" config={normal} onChange={setNormal} />
      <GroupEditor group="ap" label="A+ 模块网格" config={ap} onChange={setAp} />
      {error ? <div className="notice error" style={{ marginTop: 10 }}>保存失败：{error}</div> : null}
    </Modal>
  );
}
