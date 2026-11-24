import { useState, type FormEvent } from 'react';
import type { SelectionSummary } from '../demand/model';
import { useResource } from '../resumes/model';
import { ActionButton, Feedback, FormField, SelectField } from '../ui/controls';

export type SearchSettings = {
  query: string; area: string; experience: string; period_days: number;
  selection_ids: string[]; connection_id: string | null;
};
export type JobDraft = {
  name: string; settings: SearchSettings; enabled: boolean; local_time: string; timezone: string; revision: number;
};

const experience = {
  noExperience: 'Без опыта', between1And3: 'От 1 года до 3 лет',
  between3And6: 'От 3 до 6 лет', moreThan6: 'Более 6 лет',
};
const initial: JobDraft = {
  name: '', enabled: false, local_time: '09:00', timezone: 'Europe/Moscow', revision: 0,
  settings: { query: '', area: '', experience: '', period_days: 30, selection_ids: [], connection_id: null },
};

export function CollectionForm({ job, once, busy, submit, close }: {
  job?: JobDraft; once: boolean; busy: boolean; submit: (value: JobDraft) => void; close: () => void;
}) {
  const [value, setValue] = useState(() => job ? { ...job, local_time: job.local_time.slice(0, 5) } : initial);
  const [catalogRevision, refreshCatalog] = useState(0);
  const selections = useResource<{ selections: SelectionSummary[] }>('/api/demand/selections', catalogRevision);
  const connections = useResource<{ connections: { connection_id: string; name: string; adapter_type: string }[] }>(
    value.settings.selection_ids.length ? '/api/connections' : undefined, catalogRevision);
  const setJob = (update: Partial<JobDraft>) => setValue(current => ({ ...current, ...update }));
  const setSettings = (update: Partial<SearchSettings>) => setValue(current =>
    ({ ...current, settings: { ...current.settings, ...update } }));
  const { settings } = value;
  const directions = selections.value?.selections.filter(item => item.auto_extract || settings.selection_ids.includes(item.selection_id));
  const models = connections.value?.connections.filter(item => item.adapter_type === 'openai_compatible_chat');
  const catalogError = selections.error || connections.error;

  function save(event: FormEvent) {
    event.preventDefault();
    submit({ ...value, name: value.name.trim(), settings: { ...settings, query: settings.query.trim() } });
  }

  return <form className="collection-form" onSubmit={save}>
    {!once && <FormField required label="Название задания" value={value.name}
      onChange={event => setJob({ name: event.target.value })} slotProps={{ htmlInput: { maxLength: 100 } }} />}
    <FormField required label="Поисковый запрос hh.ru" value={settings.query}
      onChange={event => setSettings({ query: event.target.value })} slotProps={{ htmlInput: { maxLength: 500 } }} />
    <FormField label="Код региона hh.ru" value={settings.area} helperText="Пустое поле означает все регионы"
      onChange={event => setSettings({ area: event.target.value })}
      slotProps={{ htmlInput: { pattern: '[0-9]{0,10}', inputMode: 'numeric' } }} />
    <SelectField label="Опыт" value={settings.experience} onChange={event => setSettings({ experience: event.target.value })}>
      <option value="">Любой</option>
      {Object.entries(experience).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
    </SelectField>
    <FormField required label="Период публикации, дней" type="number" value={settings.period_days || ''}
      onChange={event => setSettings({ period_days: Number(event.target.value) })}
      slotProps={{ htmlInput: { min: 1, max: 30 } }} />
    {!once && <fieldset>
      <legend>Ежедневное расписание</legend>
      <label className="checkbox"><input type="checkbox" checked={value.enabled}
        onChange={event => setJob({ enabled: event.target.checked })} />Включить расписание</label>
      <div className="collection-fields">
        <FormField required label="Местное время" type="time" value={value.local_time}
          onChange={event => setJob({ local_time: event.target.value })} slotProps={{ inputLabel: { shrink: true } }} />
        <FormField required label="Часовой пояс IANA" value={value.timezone}
          onChange={event => setJob({ timezone: event.target.value })} slotProps={{ htmlInput: { maxLength: 100 } }} />
      </div>
    </fieldset>}
    <fieldset>
      <legend>Авторазбор по направлениям</legend>
      {selections.loading && !selections.value && <p role="status">Загружаем настройки отбора…</p>}
      {catalogError && <Feedback error retry={() => refreshCatalog(current => current + 1)}>{catalogError}</Feedback>}
      {!directions?.length && selections.value && <p>Включите авторазбор в <a href="/demand">настройках отбора</a>.</p>}
      {directions?.map(item => <label key={item.selection_id} className="checkbox">
        <input type="checkbox" checked={settings.selection_ids.includes(item.selection_id)}
          onChange={event => setSettings({ selection_ids: event.target.checked
            ? [...settings.selection_ids, item.selection_id] : settings.selection_ids.filter(id => id !== item.selection_id) })} />
        {item.name}{!item.auto_extract && ' (авторазбор выключен)'}
      </label>)}
      {!!settings.selection_ids.length && <SelectField required fullWidth label="Подключение модели"
        value={settings.connection_id ?? ''} onChange={event => setSettings({ connection_id: event.target.value || null })}>
        <option value="">Выберите подключение</option>
        {settings.connection_id && !models?.some(item => item.connection_id === settings.connection_id)
          && <option value={settings.connection_id}>Сохранённое подключение</option>}
        {models?.map(item => <option key={item.connection_id} value={item.connection_id}>{item.name}</option>)}
      </SelectField>}
    </fieldset>
    <div className="collection-actions">
      <ActionButton onClick={close} disabled={busy}>Отмена</ActionButton>
      <ActionButton type="submit" variant="contained" disabled={busy}>{once ? 'Запустить сбор' : 'Сохранить задание'}</ActionButton>
    </div>
  </form>;
}
