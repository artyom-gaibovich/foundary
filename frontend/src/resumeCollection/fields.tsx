import { useState, type ReactNode } from 'react';
import { ActionButton, FormField } from '../ui/controls';
import type { Filters } from './model';
import './resumeCollection.css';

export type Options = Record<string, string>;
export const experience = {
  noExperience: 'Нет опыта', between1And3: 'От 1 до 3 лет', between3And6: 'От 3 до 6 лет', moreThan6: 'Более 6 лет',
};
export const formats = {
  REMOTE: 'Удалённо', HYBRID: 'Гибрид', ON_SITE: 'На месте работодателя',
  FIELD_WORK: 'Разъездная работа', FLY_IN_FLY_OUT: 'Вахта',
};
export const statuses = {
  active_search: 'Активно ищет работу', looking_for_offers: 'Рассматривает предложения',
  not_looking_for_job: 'Не ищет работу', has_job_offer: 'Предложили работу, решает',
  accepted_job_offer: 'Вышел на новое место', unknown: 'Без статуса поиска',
};

type FieldProps = { label: string; value?: string; change: (value: string) => void; options: Options };
export function Select({ label, value = '', change, options }: FieldProps) {
  return <FormField select label={label} value={value || ''} onChange={event => change(event.target.value)}
    slotProps={{ select: { native: true, inputProps: { 'aria-label': label } }, inputLabel: { shrink: true } }}>
    {value && !Object.hasOwn(options, value) && <option value={value}>{value}</option>}
    {Object.entries(options).map(([key, text]) => <option value={key} key={key}>{text}</option>)}
  </FormField>;
}

function decodeCode(text: string, field: string) {
  try {
    const url = new URL(text);
    return url.searchParams.getAll(field).join(', ') || text;
  } catch {
    return text;
  }
}

export function Dictionary({ field, ...props }: FieldProps & { field: string }) {
  const [custom, setCustom] = useState(Boolean(props.value && !Object.hasOwn(props.options, props.value)));
  return <>
    <Select {...props} options={{ ...props.options, custom: 'Код из ссылки hh.ru' }} value={custom ? 'custom' : props.value}
      change={key => { setCustom(key === 'custom'); props.change(key === 'custom' ? '' : key); }} />
    {custom && <FormField label={'Код ' + field} value={props.value ?? ''} placeholder="Код или ссылка hh.ru"
      onChange={event => props.change(decodeCode(event.target.value, field))} />}
  </>;
}

export function Codes({ label, field, values, change, hint }: {
  label: string; field?: string; values?: string[]; change: (values: string[]) => void; hint: string;
}) {
  const [text, setText] = useState(values?.join(', ') ?? '');
  return <FormField label={label} value={text} helperText={hint} onChange={event => {
    const next = field ? decodeCode(event.target.value, field) : event.target.value;
    setText(next);
    change([...new Set(next.split(',').map(s => s.trim()).filter(Boolean))]);
  }} />;
}

export function Check({ label, checked, onChange, disabled, radio }: {
  label: string; checked?: boolean; onChange: (value: boolean) => void; disabled?: boolean; radio?: string;
}) {
  return <label className="rc-check"><input type={radio ? 'radio' : 'checkbox'} name={radio} checked={!!checked}
    disabled={disabled} onChange={event => onChange(event.target.checked)} />{label}</label>;
}

export function Choices({ label, options, values = [], change, local }: {
  label: string; options: Options; values?: string[]; change: (values: string[]) => void; local?: boolean;
}) {
  return <fieldset className="rc-options"><legend>{label}</legend><div className="rc-row">
    {Object.entries(options).map(([code, text]) => {
      const key = local ? text : code;
      return <Check key={key} label={text} checked={values.includes(key)} onChange={checked =>
        change(checked ? [...values, key] : values.filter(item => item !== key))} />;
    })}
  </div></fieldset>;
}

export function Salary({ value, update, unit }: { value: Filters; update: (patch: Filters) => void; unit: string }) {
  return <div className="rc-grid">
    {(['salary_from', 'salary_to'] as const).map(key =>
      <FormField key={key} type="number" label={`Доход ${key === 'salary_from' ? 'от' : 'до'}, ${unit}`}
        value={value[key] ?? ''} slotProps={{ htmlInput: { min: 0 } }}
        onChange={event => update({ [key]: event.target.value === '' ? null : Number(event.target.value) })} />)}
  </div>;
}

export function Tabs({ labels, active, change }: { labels: string[]; active: number; change: (tab: number) => void }) {
  return <div className="rc-tabs">{labels.map((label, index) =>
    <button key={index} aria-pressed={index === active} onClick={() => change(index)}>{label}</button>)}</div>;
}

export function Table({ headings, rows, empty }: { headings: string[]; rows: { key: string; cells: ReactNode[] }[]; empty: string }) {
  return <div className="rc-sheet"><table className="rc-table rc-responsive">
    <thead><tr>{headings.map(text => <th key={text}>{text}</th>)}</tr></thead>
    <tbody>{rows.map(({ key, cells }) => <tr key={key}>{cells.map((content, index) =>
      <td key={headings[index]} data-label={headings[index]}><div>{content}</div></td>)}</tr>)}</tbody>
  </table>{!rows.length && <div className="rc-gap muted" role="status">{empty}</div>}</div>;
}

export function DialogButtons({ close, busy, blocked, label, action }: {
  close: () => void; busy: boolean; blocked?: boolean; label: string; action: () => void;
}) {
  return <div className="rc-row rc-end"><ActionButton onClick={close} disabled={busy}>Отмена</ActionButton>
    <ActionButton variant="contained" disabled={busy || blocked} onClick={action}>{label}</ActionButton>
  </div>;
}
