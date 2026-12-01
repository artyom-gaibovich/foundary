import { useMemo } from 'react';
import Autocomplete, { createFilterOptions } from '@mui/material/Autocomplete';
import { FormField } from '../ui/controls';

export type ResumeVersion = {
  version_id: string; title: string | null; direction: string | null; accepted_at: string;
  kind: 'source' | 'niche' | 'point' | 'unknown' | null; target_label: string | null;
  archived: boolean | null; missing_links: string[] | null;
};

const dateFormat = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'short', timeStyle: 'short' });
const kindLabels = { source: 'Исходник', niche: 'Нишевая адаптация', point: 'Точечная адаптация',
  unknown: 'Тип версии не определён' };

type Option = { id: string; title: string; details: string };
const filter = createFilterOptions<Option>({ stringify: item => `${item.title} ${item.details}` });

function versionOptions(versions: ResumeVersion[]): Option[] {
  const counts = new Map<string, number>();
  const options = versions.map(item => {
    const title = item.title || item.target_label || 'Резюме без названия';
    const date = new Date(item.accepted_at.replace(' ', 'T'));
    const details = [kindLabels[item.kind ?? 'unknown'], item.direction !== title && item.direction,
      item.kind !== 'source' && item.target_label !== title && item.target_label,
      Number.isNaN(date.getTime()) ? 'Дата принятия неизвестна' : dateFormat.format(date),
      item.archived && 'В архиве', Boolean(item.missing_links?.length) && 'Связи версии неполные',
    ].filter(Boolean).join(' · ');
    const label = `${title}\n${details}`;
    counts.set(label, (counts.get(label) ?? 0) + 1);
    return { id: item.version_id, title, details, label };
  });
  return options.map(({ id, title, details, label }) => ({
    id, title, details: (counts.get(label) ?? 0) > 1 ? `${details} · ${id}` : details,
  }));
}

export function ResumeVersionPicker({ versions, value, onChange, disabled }: {
  versions: ResumeVersion[]; value: string; onChange: (id: string) => void; disabled: boolean;
}) {
  const options = useMemo(() => versionOptions(versions), [versions]);
  const selected = options.find(item => item.id === value) ?? null;
  return <Autocomplete fullWidth size="small" className="cover-letter-version-picker"
    options={options} value={selected} disabled={disabled || !options.length}
    disableClearable={options.length === 1 && Boolean(selected)} openOnFocus
    getOptionKey={item => item.id} getOptionLabel={item => item.title}
    isOptionEqualToValue={(item, current) => item.id === current.id} filterOptions={filter}
    onChange={(_, item) => onChange(item?.id ?? '')}
    noOptionsText="Подходящих версий нет" openText="Показать версии" closeText="Скрыть версии" clearText="Очистить выбор"
    slotProps={{ paper: { className: 'cover-letter-version-menu' } }}
    renderOption={({ key, ...props }, item) => <li key={key} {...props}>
      <span className="cover-letter-version-option">
        <strong>{item.title}</strong><span>{item.details}</span>
      </span>
    </li>}
    renderInput={params => <FormField {...params} label="Принятая версия резюме" required
      placeholder="Название резюме или цель" helperText={selected?.details} slotProps={{ inputLabel: { shrink: true } }} />}
  />;
}
