import { useMemo, useState, type FormEvent } from 'react';
import Autocomplete from '@mui/material/Autocomplete';
import { api, post, ResumeRequestError, useResource, type Connection } from '../resumes/model';
import { ActionButton, ConfirmAction, Feedback, FormField, SelectField, StatusBadge } from '../ui/controls';

type Subscription = {
  id: string; revision: number; name: string; goal: string; version_id: string; selection_id: string;
  connection_id: string; required_terms: string[]; enabled: boolean;
};
type Version = {
  version_id: string; title: string | null; direction: string | null; accepted_at: string;
  kind: 'source' | 'niche' | 'point' | 'unknown' | null; target_label: string | null;
  archived: boolean | null; missing_links: string[] | null;
};
type Option = { id: string; label: string };
type Options = { versions: Option[]; selections: Option[]; connections: Option[] };
type Failure = { message: string; stale: boolean };
const blank: Subscription = { id: '', revision: 0, name: '', goal: '', version_id: '', selection_id: '',
  connection_id: '', required_terms: [], enabled: true };
const endpoint = '/api/vacancy-match-subscriptions';
const dateFormat = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'short', timeStyle: 'short' });
const kindLabels = { source: 'Исходник', niche: 'Нишевая адаптация', point: 'Точечная адаптация',
  unknown: 'Тип версии не определён' };

function versionOptions(items: Version[]): Option[] {
  const labels = new Map<string, string[]>();
  for (const item of items) {
    const label = [item.title || 'Резюме без названия', item.direction || 'Направление не определено',
      kindLabels[item.kind ?? 'unknown'], item.kind !== 'source' && (item.target_label || 'Цель не определена'),
      dateFormat.format(new Date(item.accepted_at)), item.archived && 'В архиве',
      item.missing_links?.length && 'Связи версии неполные'].filter(Boolean).join(' · ');
    const group = labels.get(label) ?? [];
    group.push(item.version_id);
    labels.set(label, group);
  }
  return [...labels].flatMap(([label, ids]) => ids.map(id => {
    const prefix = id.slice(0, 8);
    const suffix = ids.some(other => other !== id && other.startsWith(prefix)) ? id : prefix;
    return { id, label: ids.length > 1 ? `${label} · ${suffix}` : label };
  }));
}

function optionLabel(options: Option[], id: string, unavailable: string) {
  return options.find(option => option.id === id)?.label ?? `${unavailable} · ${id}`;
}

function saveSubscription(value: Subscription) {
  const { id, version_id, selection_id, connection_id, name, goal, required_terms, enabled, revision } = value;
  const body = { version_id, selection_id, connection_id, name, goal, required_terms, enabled, revision };
  return id ? api(endpoint + '/' + id, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    : post(endpoint, body);
}

function CommandFailure({ failure, pending, reload }: { failure: Failure; pending: boolean; reload: () => void }) {
  return <Feedback error><p>{failure.message}</p>{failure.stale &&
    <ActionButton size="small" disabled={pending} onClick={reload}>Загрузить актуальную редакцию</ActionButton>}</Feedback>;
}

export function VacancySubscriptions() {
  const [revision, setRevision] = useState(0);
  const [editing, setEditing] = useState<Subscription>();
  const [removal, setRemoval] = useState<Subscription>();
  const [pending, setPending] = useState(false);
  const [formFailure, setFormFailure] = useState<Failure>();
  const [deleteFailure, setDeleteFailure] = useState<Failure>();
  const [rowFailure, setRowFailure] = useState<{ id: string; failure: Failure }>();
  const [notice, setNotice] = useState('');
  const subscriptions = useResource<{ subscriptions: Subscription[] }>(endpoint, revision);
  const selections = useResource<{ selections: { selection_id: string; name: string }[] }>('/api/demand/selections', revision);
  const connections = useResource<{ connections: (Connection & { adapter_type: string })[] }>('/api/connections', revision);
  const versions = useResource<{ items: Version[] }>('/api/resume-workspace/versions', revision);
  const options: Options = {
    versions: useMemo(() => versionOptions(versions.value?.items ?? []), [versions.value]),
    selections: (selections.value?.selections ?? []).map(item => ({ id: item.selection_id, label: item.name })),
    connections: (connections.value?.connections ?? []).filter(item => item.adapter_type === 'openai_compatible_chat')
      .map(item => ({ id: item.connection_id, label: item.name })),
  };
  const refresh = () => setRevision(value => value + 1);
  const listError = subscriptions.error || versions.error || selections.error || connections.error;

  async function run(action: () => Promise<void>, fail: (failure?: Failure) => void) {
    setPending(true);
    setNotice('');
    fail();
    try {
      await action();
    } catch (error) {
      const code = error instanceof ResumeRequestError ? error.code : undefined;
      if (code === 'VACANCY_SUBSCRIPTION_NOT_FOUND') refresh();
      fail({ message: error instanceof Error ? error.message : 'Действие не удалось.',
        stale: code === 'VACANCY_SUBSCRIPTION_CONFLICT' });
    } finally {
      setPending(false);
    }
  }

  async function reloadCurrent(id: string) {
    const { subscriptions: items } = await api<{ subscriptions: Subscription[] }>(endpoint);
    const item = items.find(value => value.id === id);
    if (!item) throw new ResumeRequestError('Подписка уже недоступна.', 404, 'VACANCY_SUBSCRIPTION_NOT_FOUND');
    refresh();
    return item;
  }

  function edit(item?: Subscription) {
    setFormFailure(undefined);
    setEditing(item);
  }

  function remove(item?: Subscription) {
    setDeleteFailure(undefined);
    setRemoval(item);
  }

  return <section className="cover-letter-section" aria-labelledby="subscriptions-heading">
    <h2 id="subscriptions-heading">Подписки</h2>
    {listError && <Feedback error retry={refresh}>{listError}</Feedback>}
    {notice && <Feedback>{notice}</Feedback>}
    {subscriptions.loading && !subscriptions.value && <p role="status">Загружаем подписки…</p>}
    {subscriptions.value?.subscriptions.length === 0 && <p className="muted">Подписок пока нет.</p>}
    {subscriptions.value?.subscriptions.map(item => <article className="cover-letter-section" key={item.id}>
      <div className="cover-letter-actions">
        <h3>{item.name}</h3>
        <StatusBadge tone={item.enabled ? 'success' : 'default'}>{item.enabled ? 'Активна' : 'Приостановлена'}</StatusBadge>
      </div>
      <p className="muted">{optionLabel(options.versions, item.version_id, 'Версия недоступна')}</p>
      <div className="cover-letter-actions">
        <ActionButton onClick={() => edit(item)} disabled={pending || Boolean(editing)}>Редактировать</ActionButton>
        <ActionButton disabled={pending || subscriptions.loading || rowFailure?.id === item.id && rowFailure.failure.stale}
          onClick={() => void run(async () => {
            await saveSubscription({ ...item, enabled: !item.enabled });
            refresh();
          }, failure => setRowFailure(failure && { id: item.id, failure }))}>
          {item.enabled ? 'Приостановить' : 'Возобновить'}
        </ActionButton>
        <ActionButton color="error" onClick={() => remove(item)} disabled={pending || subscriptions.loading}>Удалить</ActionButton>
      </div>
      {rowFailure?.id === item.id && <CommandFailure failure={rowFailure.failure} pending={pending}
        reload={() => void run(async () => { await reloadCurrent(item.id); },
          failure => setRowFailure(failure && { id: item.id, failure }))} />}
    </article>)}
    {!editing && <div><ActionButton onClick={() => edit(blank)} disabled={pending || versions.loading}>Новая подписка</ActionButton></div>}
    {editing && <SubscriptionForm key={editing.id} item={editing} options={options} pending={pending}
      failure={formFailure} close={() => edit()}
      reload={() => void run(async () => setEditing(await reloadCurrent(editing.id)), setFormFailure)}
      save={value => void run(async () => { await saveSubscription(value); edit(); refresh(); }, setFormFailure)} />}
    {removal && <ConfirmAction title="Удалить подписку?" label="Удалить подписку" danger pending={pending}
      confirmDisabled={deleteFailure?.stale} onClose={() => remove()}
      onConfirm={() => void run(async () => {
        await api(`${endpoint}/${removal.id}?revision=${removal.revision}`, { method: 'DELETE' });
        if (editing?.id === removal.id) edit();
        remove();
        refresh();
        setNotice('Подписка удалена.');
      }, setDeleteFailure)}>
      <p>«{removal.name}» исчезнет из списка. Уже найденные совпадения останутся в ленте.</p>
      {deleteFailure && <CommandFailure failure={deleteFailure} pending={pending}
        reload={() => void run(async () => setRemoval(await reloadCurrent(removal.id)), setDeleteFailure)} />}
    </ConfirmAction>}
  </section>;
}

function OptionField({ label, value, options, onChange }: {
  label: string; value: string; options: Option[]; onChange: (value: string) => void;
}) {
  return <SelectField fullWidth label={label} required value={value} onChange={event => onChange(event.target.value)}>
    <option value="">Выберите из списка</option>
    {value && !options.some(option => option.id === value) && <option value={value}>Недоступно · {value}</option>}
    {options.map(option => <option key={option.id} value={option.id}>{option.label}</option>)}
  </SelectField>;
}

function VersionField({ value, options, onChange }: {
  value: string; options: Option[]; onChange: (value: string) => void;
}) {
  const selected = options.find(option => option.id === value)
    ?? (value ? { id: value, label: `Версия недоступна · ${value}` } : null);
  return <>
    <Autocomplete fullWidth options={options} value={selected}
      getOptionKey={option => option.id} isOptionEqualToValue={(option, current) => option.id === current.id}
      onChange={(_, option) => onChange(option?.id ?? '')}
      openText="Показать версии" closeText="Скрыть версии" clearText="Сбросить выбор" noOptionsText="Версии не найдены"
      slotProps={{ listbox: { sx: { '& .MuiAutocomplete-option': { overflowWrap: 'anywhere' } } } }}
      renderInput={params => <FormField {...params} label="Версия резюме" placeholder="Введите название или цель" required />} />
    {selected && <p className="muted">{selected.label}</p>}
  </>;
}

function SubscriptionForm({ item, options, pending, failure, close, reload, save }: {
  item: Subscription; options: Options; pending: boolean; failure?: Failure; close: () => void; reload: () => void;
  save: (value: Subscription) => void;
}) {
  const [form, setForm] = useState(item);
  const [terms, setTerms] = useState(item.required_terms.join(', '));
  const assign = (field: string, value: string) => setForm(previous => ({ ...previous, [field]: value }));
  function submit(event: FormEvent) {
    event.preventDefault();
    if (pending || failure?.stale || !form.version_id) return;
    save({ ...form, enabled: item.enabled, revision: item.revision,
      required_terms: terms.split(',').map(term => term.trim()).filter(Boolean) });
  }
  return <form className="cover-letter-flow" onSubmit={submit} aria-busy={pending}>
    <h3>{item.id ? 'Редактирование подписки' : 'Новая подписка'}</h3>
    <FormField label="Название" required autoFocus value={form.name} onChange={event => assign('name', event.target.value)} />
    <FormField label="Карьерная цель" required value={form.goal} onChange={event => assign('goal', event.target.value)} />
    <VersionField value={form.version_id} options={options.versions} onChange={value => assign('version_id', value)} />
    <OptionField label="Настройка отбора" value={form.selection_id} options={options.selections} onChange={value => assign('selection_id', value)} />
    <OptionField label="Модель оценки" value={form.connection_id} options={options.connections} onChange={value => assign('connection_id', value)} />
    <FormField label="Обязательные навыки через запятую" value={terms} onChange={event => setTerms(event.target.value)} />
    {item.revision !== form.revision && <Feedback>
      <p>Загружена актуальная редакция. Сравните её со своими правками перед сохранением.</p>
      <dl>
        <dt>Название</dt><dd>{item.name}</dd>
        <dt>Карьерная цель</dt><dd>{item.goal}</dd>
        <dt>Версия резюме</dt><dd>{optionLabel(options.versions, item.version_id, 'Версия недоступна')}</dd>
        <dt>Настройка отбора</dt><dd>{optionLabel(options.selections, item.selection_id, 'Настройка недоступна')}</dd>
        <dt>Модель оценки</dt><dd>{optionLabel(options.connections, item.connection_id, 'Модель недоступна')}</dd>
        <dt>Обязательные навыки</dt><dd>{item.required_terms.join(', ') || 'Нет'}</dd>
      </dl>
    </Feedback>}
    {failure && <CommandFailure failure={failure} pending={pending} reload={reload} />}
    <div className="cover-letter-actions">
      <ActionButton type="submit" variant="contained" disabled={pending || failure?.stale || !form.version_id}>Сохранить</ActionButton>
      <ActionButton type="button" disabled={pending} onClick={close}>Отмена</ActionButton>
    </div>
  </form>;
}
