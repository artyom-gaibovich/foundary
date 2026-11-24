import { type ReactNode } from 'react';
import { ActionButton, Feedback, FormDialog, FormField, SelectField } from '../ui/controls';
import { SettingsError } from './model';

type Choice = readonly [string, string];

export function Text({ label, value, change, area, hint, disabled, placeholder }: {
  label: string; value: string; change: (value: string) => void; area?: boolean; hint?: string; disabled?: boolean; placeholder?: string;
}) {
  return <FormField fullWidth label={label} value={value} disabled={disabled} placeholder={placeholder}
    multiline={area} minRows={area ? 3 : undefined} helperText={hint}
    onChange={event => change(event.target.value)} />;
}

export function Select({ label, value, options, change, disabled }: {
  label: string; value: string; options: readonly Choice[]; change: (value: string) => void; disabled?: boolean;
}) {
  return <SelectField fullWidth label={label} value={value} disabled={disabled} onChange={event => change(event.target.value)}>
    {options.map(([key, name]) => <option key={key} value={key}>{name}</option>)}
  </SelectField>;
}

export function Check({ label, checked, change }: { label: string; checked: boolean; change: (checked: boolean) => void }) {
  return <label className="checkbox settings-check"><input type="checkbox" checked={checked} onChange={event => change(event.target.checked)} />{label}</label>;
}

export function NumberField({ label, value, change }: { label: string; value: number | undefined; change: (value: number | undefined) => void }) {
  return <FormField fullWidth label={label} type="number" value={value ?? ''}
    onChange={event => change(event.target.value === '' ? undefined : Number(event.target.value))} />;
}

export function ErrorNotice({ error, retry }: { error: Error; retry?: () => void }) {
  return <Feedback error>
    <strong>{error.message}</strong>
    {error instanceof SettingsError && error.details.length > 0 && error.code !== 'REVISION_CONFLICT' &&
      <ul>{error.details.map(({ path, reason }, index) => <li key={index}>{reason} <small>{path}</small></li>)}</ul>}
    {retry && <div className="settings-error-actions"><ActionButton onClick={retry}>Повторить</ActionButton></div>}
  </Feedback>;
}

export function Dialog({ title, children, close }: { title: string; children: ReactNode; close: () => void }) {
  return <FormDialog title={title} onClose={close}><div className="settings-dialog-content">{children}</div></FormDialog>;
}

export function withItem<T>(items: T[], index: number, value: T): T[] {
  return items.map((item, current) => current === index ? value : item);
}

export const lines = (value: string) => value.split('\n').map(item => item.trim()).filter(Boolean);
export const separated = (value: string) => value.split(',').map(item => item.trim()).filter(Boolean);
