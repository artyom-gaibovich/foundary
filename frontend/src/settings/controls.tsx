import { useEffect, useRef, type ReactNode } from 'react';
import { SettingsError } from './model';

type Choice = readonly [string, string];

export function Text({ label, value, change, area, hint, disabled, placeholder }: {
  label: string; value: string; change: (value: string) => void; area?: boolean; hint?: string; disabled?: boolean; placeholder?: string;
}) {
  return <label className="settings-field">{label}
    {area
      ? <textarea rows={3} value={value} disabled={disabled} placeholder={placeholder} onChange={event => change(event.target.value)} />
      : <input value={value} disabled={disabled} placeholder={placeholder} onChange={event => change(event.target.value)} />}
    {hint && <small>{hint}</small>}
  </label>;
}

export function Select({ label, value, options, change, disabled }: {
  label: string; value: string; options: readonly Choice[]; change: (value: string) => void; disabled?: boolean;
}) {
  return <label className="settings-field">{label}
    <select value={value} disabled={disabled} onChange={event => change(event.target.value)}>
      {options.map(([key, name]) => <option key={key} value={key}>{name}</option>)}
    </select>
  </label>;
}

export function Check({ label, checked, change }: { label: string; checked: boolean; change: (checked: boolean) => void }) {
  return <label className="checkbox settings-check"><input type="checkbox" checked={checked} onChange={event => change(event.target.checked)} />{label}</label>;
}

export function NumberField({ label, value, change }: { label: string; value: number | undefined; change: (value: number | undefined) => void }) {
  return <label className="settings-field">{label}<input type="number" value={value ?? ''} onChange={event => change(event.target.value === '' ? undefined : event.target.valueAsNumber)} /></label>;
}

export function ErrorNotice({ error, retry }: { error: Error; retry?: () => void }) {
  return <div role="alert" className="settings-message settings-error">
    <strong>{error.message}</strong>
    {error instanceof SettingsError && error.details.length > 0 && error.code !== 'REVISION_CONFLICT' &&
      <ul>{error.details.map(({ path, reason }, index) => <li key={index}>{reason} <small>{path}</small></li>)}</ul>}
    {retry && <button type="button" onClick={retry}>Повторить</button>}
  </div>;
}

export function Dialog({ title, children, close }: { title: string; children: ReactNode; close: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    dialog?.showModal();
    return () => dialog?.close();
  }, []);
  return <dialog ref={ref} className="settings-dialog" aria-label={title} onCancel={event => { event.preventDefault(); close(); }}>
    <h2>{title}</h2>{children}
  </dialog>;
}

export function withItem<T>(items: T[], index: number, value: T): T[] {
  return items.map((item, current) => current === index ? value : item);
}

export const lines = (value: string) => value.split('\n').map(item => item.trim()).filter(Boolean);
export const separated = (value: string) => value.split(',').map(item => item.trim()).filter(Boolean);
