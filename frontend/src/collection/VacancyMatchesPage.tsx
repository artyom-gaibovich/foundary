import { useState, type FormEvent } from 'react';
import { api, post, useResource, versionName, type Connection, type Version } from '../resumes/model';
import { ActionButton, Feedback, FormField, SelectField } from '../ui/controls';
import { VacancyPush } from './VacancyPush';
import '../employer/cover-letter.css';

type Match = {
  hh_id: string;
  card: { title: string; employer: string; url: string };
  skipped: boolean;
  versions: { version_id: string; name: string; result: {
    score: number; reason: string; matches: { vacancy: string; resume: string }[]; gaps: string[];
  } }[] | null;
};
type Subscription = {
  id: string; revision: number; name: string; goal: string; version_id: string; selection_id: string;
  connection_id: string; required_terms: string[]; enabled: boolean;
};
type Selection = { selection_id: string; name: string };
const blank = { id: '', revision: 0, name: '', goal: '', version_id: '', selection_id: '',
  connection_id: '', required_terms: [], enabled: true };
const matchId = new URLSearchParams(location.search).get('match');
const endpoint = '/api/vacancy-match-subscriptions';

export function VacancyMatchesPage({ versions }: { versions: Version[] }) {
  const [revision, reload] = useState(0);
  const [offset, setOffset] = useState(0);
  const [editing, edit] = useState<Subscription | null>(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const list = useResource<{ matches: Match[] }>('/api/vacancy-matches?offset=' + offset, revision);
  const highlighted = useResource<Match>(matchId ? '/api/vacancy-matches/' + encodeURIComponent(matchId) : undefined, revision);
  const subscriptions = useResource<{ subscriptions: Subscription[] }>(endpoint, revision);
  const selections = useResource<{ selections: Selection[] }>('/api/demand/selections', revision);
  const connections = useResource<{ connections: (Connection & { adapter_type: string })[] }>('/api/connections', revision);
  const refresh = () => reload(value => value + 1);

  async function run(action: () => Promise<unknown>) {
    setPending(true); setError('');
    try { await action(); refresh(); }
    catch (failure) { setError(failure instanceof Error ? failure.message : 'Действие не удалось.'); }
    finally { setPending(false); }
  }

  const rows = (list.value?.matches ?? []).filter(item => item.hh_id !== highlighted.value?.hh_id);
  return <div className="cover-letter-page">
    <h1>Совпадения с вакансиями</h1>
    <div className="cover-letter-flow">
      <VacancyPush />
      <section className="cover-letter-section" aria-labelledby="match-feed-heading">
        <h2 id="match-feed-heading">Лента</h2>
        <ActionButton onClick={refresh} disabled={list.loading}>Обновить</ActionButton>
        {list.loading && !list.value && <p role="status">Загружаем совпадения…</p>}
        {(highlighted.error || list.error) && <Feedback error retry={refresh}>{highlighted.error || list.error}</Feedback>}
        {!list.loading && list.value && !rows.length && !highlighted.value && <p>Совпадений пока нет.</p>}
        {error && <Feedback error>{error}</Feedback>}
        {[...(highlighted.value ? [highlighted.value] : []), ...rows].map(item => <article className="cover-letter-vacancy" key={item.hh_id}>
          <h3>{item.card.title}</h3>
          <p className="muted">{item.card.employer}{item.skipped ? ' · Пропущена' : ''}</p>
          <div className="cover-letter-actions">
            <a href={item.card.url} target="_blank" rel="noreferrer">Открыть на hh.ru</a>
            {!item.skipped && <ActionButton disabled={pending} onClick={() => void run(() => post('/api/vacancy-matches/' + item.hh_id + '/skip', {}))}>Пропустить</ActionButton>}
          </div>
          {item.versions?.map((version, index) => <details key={version.version_id} open={index === 0}>
            <summary>{index === 0 ? 'Рекомендуемая версия' : 'Альтернативная версия'} · {version.name} · {version.result.score}/100</summary>
            <p>{version.result.reason}</p>
            {version.result.matches.map((pair, index) => <p key={index}>Вакансия: «{pair.vacancy}» · Резюме: «{pair.resume}»</p>)}
            {version.result.gaps.length > 0 && <p>Пробелы: {version.result.gaps.join(' · ')}</p>}
            <a href={'/cover-letter?' + new URLSearchParams({ match_id: item.hh_id, version_id: version.version_id })}>Подготовить письмо</a>
          </details>)}
        </article>)}
        <div className="cover-letter-actions">
          {offset > 0 && <ActionButton onClick={() => setOffset(offset - 50)}>Назад</ActionButton>}
          {list.value?.matches.length === 50 && <ActionButton onClick={() => setOffset(offset + 50)}>Дальше</ActionButton>}
        </div>
      </section>
      <section className="cover-letter-section" aria-labelledby="subscriptions-heading">
        <h2 id="subscriptions-heading">Подписки</h2>
        {(subscriptions.error || selections.error || connections.error) && <Feedback error retry={refresh}>{subscriptions.error || selections.error || connections.error}</Feedback>}
        {subscriptions.value?.subscriptions.map(item => <div className="cover-letter-actions" key={item.id}>
          <span>{item.name} · {item.enabled ? 'Активна' : 'Приостановлена'}</span>
          <ActionButton onClick={() => edit(item)} disabled={pending}>Редактировать</ActionButton>
          <ActionButton disabled={pending} onClick={() => void run(() => saveSubscription({ ...item, enabled: !item.enabled }))}>
            {item.enabled ? 'Приостановить' : 'Возобновить'}
          </ActionButton>
        </div>)}
        {!editing && <ActionButton onClick={() => edit(blank)}>Новая подписка</ActionButton>}
        {editing && <SubscriptionForm key={editing.id} item={editing} versions={versions}
          selections={selections.value?.selections ?? []}
          connections={(connections.value?.connections ?? []).filter(item => item.adapter_type === 'openai_compatible_chat')}
          pending={pending} close={() => edit(null)} save={value => void run(async () => { await saveSubscription(value); edit(null); })} />}
      </section>
    </div>
  </div>;
}

function saveSubscription(value: Subscription) {
  const { id, ...body } = value;
  return id ? api(endpoint + '/' + id, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    : post(endpoint, body);
}

function SubscriptionForm({ item, versions, selections, connections, pending, close, save }: {
  item: Subscription; versions: Version[]; selections: Selection[]; connections: Connection[];
  pending: boolean; close: () => void; save: (value: Subscription) => void;
}) {
  const [form, setForm] = useState(item);
  const [terms, setTerms] = useState(item.required_terms.join(', '));
  const assign = (field: string, value: string) => setForm(previous => ({ ...previous, [field]: value }));
  function submit(event: FormEvent) {
    event.preventDefault();
    save({ ...form, required_terms: terms.split(',').map(term => term.trim()).filter(Boolean) });
  }
  return <form className="cover-letter-flow" onSubmit={submit}>
    <FormField label="Название" required value={form.name} onChange={event => assign('name', event.target.value)} />
    <FormField label="Карьерная цель" required value={form.goal} onChange={event => assign('goal', event.target.value)} />
    <SelectField label="Версия резюме" required value={form.version_id} onChange={event => assign('version_id', event.target.value)}>
      <option value="">Выберите версию</option>
      {versions.map(value => <option key={value.version_id} value={value.version_id}>{versionName(value)}</option>)}
    </SelectField>
    <SelectField label="Настройка отбора" required value={form.selection_id} onChange={event => assign('selection_id', event.target.value)}>
      <option value="">Выберите настройку</option>
      {selections.map(value => <option key={value.selection_id} value={value.selection_id}>{value.name}</option>)}
    </SelectField>
    <SelectField label="Модель оценки" required value={form.connection_id} onChange={event => assign('connection_id', event.target.value)}>
      <option value="">Выберите подключение</option>
      {connections.map(value => <option key={value.connection_id} value={value.connection_id}>{value.name}</option>)}
    </SelectField>
    <FormField label="Обязательные навыки через запятую" value={terms} onChange={event => setTerms(event.target.value)} />
    <div className="cover-letter-actions">
      <ActionButton type="submit" variant="contained" disabled={pending}>Сохранить</ActionButton>
      <ActionButton type="button" disabled={pending} onClick={close}>Отмена</ActionButton>
    </div>
  </form>;
}
