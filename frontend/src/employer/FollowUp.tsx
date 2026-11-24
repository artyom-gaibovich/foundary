import { useEffect, useState, type FormEvent } from 'react';
import { api, post, running, useResource, type Connection, type OperationDetail } from '../resumes/model';
import { originalVacancyLink, saveLetter, type VacancyCard } from './letter';
import './employer.css';

type Kind = 'cover_letter' | 'rejection_analysis';
type Vacancy = { key: string; title: string | null };
type Demand = { snapshot_id: string; label: string | null; created_at: string; vacancies: Vacancy[] };
type Entry = {
  operation_id: string; demand_id: string | null; kind: Kind; status: string; vacancy: VacancyCard;
  created_at: string; model: string; result_id: string | null; message: string | null;
  error_message: string | null; letter: string | null; letter_revision: number;
  result: { text?: string; quotes?: string[]; gaps?: string[]; hypotheses?: { text: string; basis: string }[] } | null;
};

const titles: Record<Kind, string> = { cover_letter: 'Сопроводительное письмо', rejection_analysis: 'Анализ отказа' };
const statuses: Record<string, string> = {
  queued: 'В очереди', running: 'Готовит исполнитель', waiting_decision: 'Готово к просмотру',
  succeeded: 'Завершено', failed: 'Ошибка выполнения', cancelled: 'Отменено', cancel_requested: 'Отменяется',
};
const date = (value: string) => new Date(value).toLocaleString('ru-RU');
const vacancyName = (value: Vacancy) => value.title || (value.key === 'text' ? 'Вакансия из текста' : value.key);

function Rejection({ entry }: { entry: Entry }) {
  const result = entry.result;
  return <>
    <details><summary>Исходное сообщение работодателя</summary><blockquote>{entry.message}</blockquote></details>
    {result && <div className="employer-findings">
      <h4>Причина в сообщении работодателя</h4>
      {result.quotes?.length ? result.quotes.map((quote, index) => <blockquote key={index}>{quote}</blockquote>)
        : <p>Причина в сообщении не указана.</p>}
      <h4>Разрывы между резюме и вакансией</h4>
      {result.gaps?.length ? <ul>{result.gaps.map((gap, index) => <li key={index}>{gap}</li>)}</ul>
        : <p>Исполнитель не указал разрывов.</p>}
      <h4>Гипотезы модели</h4>
      {result.hypotheses?.length ? <ul>{result.hypotheses.map(({ text, basis }, index) =>
        <li key={index}>{text}<p className="muted">{basis}</p></li>)}</ul> : <p>Гипотез нет.</p>}
    </div>}
  </>;
}

export function FollowUpPanel({ versionId, preferredDemand, preferredConnection, onDirty }: {
  versionId: string; preferredDemand?: string; preferredConnection?: string; onDirty?: (dirty: boolean) => void;
}) {
  const url = `/api/versions/${versionId}/employer`;
  const [revision, refresh] = useState(0);
  const [demand, setDemand] = useState(preferredDemand ?? '');
  const [vacancy, setVacancy] = useState('');
  const [connection, setConnection] = useState(preferredConnection ?? '');
  const [kind, setKind] = useState<Kind>('cover_letter');
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const [editor, edit] = useState<{ id: string; text: string; revision: number }>();
  const [request, remember] = useState<{ body: string; id: string }>();
  const history = useResource<{ history: Entry[] }>(url, revision);
  const snapshots = useResource<{ snapshots: Demand[] }>('/api/employer/vacancies', revision);
  const connections = useResource<{ connections: Connection[] }>('/api/connections', 0);
  const options = snapshots.value?.snapshots.find(item => item.snapshot_id === demand)?.vacancies ?? [];
  const choice = vacancy || (options.length === 1 ? options[0].key : '');
  const active = history.value?.history.some(item => running(item.status));

  useEffect(() => {
    if (!active) return;
    const timer = window.setInterval(() => refresh(value => value + 1), 1600);
    return () => window.clearInterval(timer);
  }, [active]);

  async function action(run: () => Promise<unknown>) {
    setError('');
    setPending(true);
    try { await run(); refresh(value => value + 1); }
    catch (failure) { setError(failure instanceof Error ? failure.message : 'Действие не выполнено.'); }
    finally { setPending(false); }
  }

  function start(event: FormEvent) {
    event.preventDefault();
    const body = { demand_id: demand, vacancy_key: choice, connection_id: connection, kind,
      message: kind === 'rejection_analysis' ? message : null };
    const key = JSON.stringify(body);
    const id = request?.body === key ? request.id : crypto.randomUUID();
    remember({ body: key, id });
    void action(async () => {
      await post(url, { ...body, request_id: id });
      remember(undefined);
      setMessage('');
    });
  }

  function operate(entry: Entry, command: 'cancel' | 'retry' | 'accept') {
    void action(async () => {
      const path = `/api/operations/${entry.operation_id}`;
      const audit = { actor: 'local_operator', reason: 'Решение оператора по работе с работодателем' };
      if (command !== 'accept') { await post(`${path}/${command}`, audit); return; }
      const current = await api<OperationDetail>(path);
      if (current.decision_target) await post(`${path}/decisions`, { ...audit, ...current.decision_target,
        decision_id: crypto.randomUUID(), action: 'accept' });
    });
  }

  const problem = error || history.error || snapshots.error || connections.error;
  return <section className="employer-panel" aria-labelledby="follow-up-heading">
    <h2 id="follow-up-heading">Работа с работодателем</h2>
    {problem && <p className="notice error" role="alert">{problem}</p>}
    <form className="employer-form" onSubmit={start}>
      <fieldset disabled={pending}>
        <legend>Действие для принятой версии</legend>
        <label>Действие<select value={kind} onChange={event => setKind(event.target.value as Kind)}>
          {Object.entries(titles).map(([value, title]) => <option key={value} value={value}>{title}</option>)}
        </select></label>
        <label>Снимок спроса<select required value={demand} onChange={event => { setDemand(event.target.value); setVacancy(''); }}>
          <option value="">Выберите сохранённый снимок</option>
          {snapshots.value?.snapshots.map(item => <option key={item.snapshot_id} value={item.snapshot_id}>{item.label ?? 'Вакансия'} · {date(item.created_at)}</option>)}
        </select></label>
        <label>Вакансия<select required value={choice} disabled={!options.length} onChange={event => setVacancy(event.target.value)}>
          <option value="">Выберите вакансию</option>
          {options.map(item => <option key={item.key} value={item.key}>{vacancyName(item)}</option>)}
        </select></label>
        <label>Исполнитель<select required value={connection} onChange={event => setConnection(event.target.value)}>
          <option value="">Выберите подключение</option>
          {connections.value?.connections.map(item => <option key={item.connection_id} value={item.connection_id}>{item.name} · {item.model}</option>)}
        </select></label>
      </fieldset>
      {snapshots.value?.snapshots.length === 0 && <p>Сохраните <a href="/demand">снимок спроса</a> с нужной вакансией.</p>}
      {connections.value?.connections.length === 0 && <p>Добавьте <a href="/connections">подключение исполнителя</a>.</p>}
      {kind === 'rejection_analysis' && <label>Сообщение работодателя<textarea required maxLength={20000} rows={5}
        value={message} onChange={event => setMessage(event.target.value)} /></label>}
      <button type="submit" className="resume-primary" disabled={pending || !demand || !choice || !connection
        || kind === 'rejection_analysis' && !message.trim()}>{kind === 'cover_letter' ? 'Подготовить письмо' : 'Разобрать отказ'}</button>
    </form>
    <h3>История по версии</h3>
    {history.loading && !history.value && <p role="status">Загружаем историю…</p>}
    {history.value?.history.length === 0 && <p className="muted">Писем и анализов пока нет.</p>}
    {history.value?.history.map(entry => {
      const letter = entry.letter ?? entry.result?.text;
      const link = originalVacancyLink(entry.vacancy.url);
      const current = editor?.id === entry.operation_id ? editor : undefined;
      const close = () => { edit(undefined); onDirty?.(false); };
      return <article key={entry.operation_id} className="employer-history">
        <h4>{titles[entry.kind]} · {vacancyName(entry.vacancy)}</h4>
        <p className="muted">{date(entry.created_at)} · {entry.model} · {statuses[entry.status] ?? entry.status}</p>
        {entry.error_message && <p className="notice error" role="alert">{entry.error_message}</p>}
        {entry.kind === 'rejection_analysis' && <Rejection entry={entry} />}
        {letter && (current ? <form onSubmit={event => {
          event.preventDefault();
          void action(async () => {
            if (!entry.result_id) return;
            await saveLetter(entry.operation_id, entry.result_id, current.revision, current.text);
            close();
          });
        }}>
          <label>Текст письма<textarea required value={current.text} rows={8} maxLength={12000} onChange={event => {
            edit({ ...current, text: event.target.value }); onDirty?.(event.target.value !== letter);
          }} /></label>
          <div className="resume-actions">
            <button type="submit" className="resume-primary" disabled={pending || !current.text.trim()}>Сохранить письмо</button>
            <button type="button" disabled={pending} onClick={close}>Закрыть редактор</button>
          </div>
        </form> : <><p className="employer-text">{letter}</p>
          <p className="muted">{entry.letter_revision ? `Сохранённая редакция №${entry.letter_revision}` : 'Черновик письма'}</p>
          <button type="button" disabled={pending || Boolean(editor)} onClick={() =>
            edit({ id: entry.operation_id, text: letter, revision: entry.letter_revision })}>Открыть редактор письма</button>
        </>)}
        <div className="resume-actions">
          {entry.kind === 'rejection_analysis' && entry.status === 'waiting_decision' && <button type="button" disabled={pending}
            onClick={() => operate(entry, 'accept')}>Подтвердить просмотр</button>}
          {entry.status === 'failed' && <button type="button" disabled={pending} onClick={() => operate(entry, 'retry')}>Повторить</button>}
          {['queued', 'running', 'waiting_decision', 'failed'].includes(entry.status) && <button type="button" disabled={pending || Boolean(current)}
            onClick={() => operate(entry, 'cancel')}>Отменить операцию</button>}
          {entry.demand_id && <a href={'/demand?snapshot=' + entry.demand_id}>Снимок вакансии</a>}
          {!entry.demand_id && <a href={'/cover-letter?operation=' + entry.operation_id}>Открыть письмо</a>}
          {!entry.demand_id && link && <a href={link} target="_blank" rel="noopener noreferrer">Открыть вакансию</a>}
        </div>
      </article>;
    })}
  </section>;
}
