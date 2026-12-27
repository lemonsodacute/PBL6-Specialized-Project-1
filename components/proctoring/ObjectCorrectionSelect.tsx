import { Select } from '@/components/ui';
import { objectCorrections, type ObjectCorrection } from '@/lib/proctoring';

export function ObjectCorrectionSelect({ eventType, value, onChange, disabled }: {
  eventType: string; value: ObjectCorrection | ''; onChange: (value: ObjectCorrection | '') => void; disabled: boolean;
}) {
  return <label>Vật thể thực tế trong vùng AI đánh dấu
    <Select value={value} disabled={disabled} onChange={event => onChange(event.target.value as ObjectCorrection | '')}>
      <option value="">Chọn kết quả đối chiếu</option>
      {Object.entries(objectCorrections).filter(([key]) => eventType !== `object_${key}`).map(([key, label]) =>
        <option key={key} value={key}>{label}</option>)}
    </Select>
  </label>;
}
