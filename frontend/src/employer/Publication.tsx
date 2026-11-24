import { useEffect, useState, type FormEvent } from 'react';
import { api, post, useResource } from '../resumes/model';
import './employer.css';

type Visibility = 'preserve' | 'employers';
type Placement = 'review' | 'about';
type Edit = { target: string; visibility: Visibility; placement: Placement };
type Field = 'title' | 'about';
type Plan = {
  plan_id: string; fingerprint: string; status: string; created_at: string;
  content_confirmation: string | null; visibility_confirmation: string | null;
  body: Edit & { fields: Partial<Record<Field, string>>; issues: string[];
    mapping: { entity_id: string; field: string; label: string; value: string; destination: string | null; limitation?: string }[] };
  result: { code: string; steps: { field: string; status: string }[] } | null;
};
type Session = { ready: boolean; message: string };

const visibilityLabels = { preserve: 'Сохранить текущую видимость', employers: 'Видно всем работодателям' };
const fieldLabels = { title: 'Желаемая должность', about: 'О себе', visibility: 'Видимость' };
const statusLabels: Record<string, string> = {
  draft: 'Предварительный план', superseded: 'Заменён новым планом', cancelled: 'Отменён', sending: 'Отправляется',
  unknown: 'Неопределённый исход', failed: 'Не подтверждена', succeeded: 'Подтверждена',
};
const resultLabels: Record<string, string> = {
  HH_REJECTED: 'hh отклонил изменение. Проверьте данные на площадке.',
  HH_RESPONSE_UNKNOWN: 'Проверьте сохранённые поля и видимость на hh перед повтором.',
  HH_READBACK_MATCH: 'Оператор сверил результат на hh. Значения совпали.',
  HH_READBACK_DIFFERS: 'Сверка выявила отличия. Для отправки подготовьте и подтвердите новый план.',
  HH_CONFIRMED: 'hh подтвердил обновление.',
};
const stepLabels: Record<string, string> = { confirmed: 'подтверждено', rejected: 'отклонено', unknown: 'требует сверки' };
const key = (value: Edit) => [value.target.trim().toLowerCase(), value.visibility, value.placement].join('/');
const pathFor = (id: string) => `/api/hh/publications/${id}`;
const external = (target: string) => 'https://hh.ru/resume/' + encodeURIComponent(target);

function Observations({ plan, disabled, submit }: { plan: Plan; disabled: boolean; submit: (value: object) => void }) {
  const [visibility, setVisibility] = useState('');
  const [fields, setFields] = useState<Partial<Record<Field, string>>>({});
  const names = Object.keys(plan.body.fields) as Field[];
  return <form onSubmit={event => {
    event.preventDefault();
    submit({ visibility, ...fields });
  }}>
    <p>Откройте <a href={external(plan.body.target)} target="_blank" rel="noreferrer">резюме на hh</a> и внесите фактические значения.</p>
    {names.map(field => <label key={field}>{fieldLabels[field]} на hh
      <textarea rows={field === 'title' ? 2 : 5} value={fields[field] ?? ''} onChange={event => setFields({ ...fields, [field]: event.target.value })} />
      {fields[field] === undefined && <button type="button" onClick={() => setFields({ ...fields, [field]: '' })}>Поле пустое</button>}
    </label>)}
    <label>Видимость на hh<select required value={visibility} onChange={event => setVisibility(event.target.value)}>
      <option value="">Выберите проверенную видимость</option>
      <option value="employers">Видно всем работодателям</option>
      <option value="other">Другая видимость</option>
    </select></label>
    <button type="submit" disabled={disabled || !visibility || names.some(field => fields[field] === undefined)}>Сохранить сверку</button>
  </form>;
}

export function PublicationPanel({ versionId }: { versionId: string }) {
  const url = `/api/versions/${versionId}/publications`;
  const [revision, refresh] = useState(0);
  const [selection, setSelection] = useState<Edit>();
  const [session, setSession] = useState<Session>();
  const [pending, setPending] = useState('');
  const [error, setError] = useState('');
  const history = useResource<{ history: Plan[] }>(url, revision);
  const plans = history.value?.history ?? [];
  const draft = plans.find(plan => plan.status === 'draft');
  const latest = plans[0];
  const active = plans.some(plan => plan.status === 'sending');
  const values = selection ?? draft?.body ?? latest?.body ?? { target: '', visibility: 'preserve', placement: 'review' };
  const draftCurrent = draft && key(draft.body) === key(values);
  const change = (edit: Partial<Edit>) => setSelection({ target: values.target, visibility: values.visibility, placement: values.placement, ...edit });

  useEffect(() => {
    if (!active) return;
    const timer = window.setInterval(() => refresh(value => value + 1), 1800);
    return () => window.clearInterval(timer);
  }, [active]);

  async function action(name: string, run: () => Promise<unknown>) {
    setPending(name);
    setError('');
    try { await run(); }
    catch (failure) { setError(failure instanceof Error ? failure.message : 'Действие не выполнено.'); }
    finally { setPending(''); refresh(value => value + 1); }
  }

  function prepare(event: FormEvent) {
    event.preventDefault();
    void action('plan', async () => {
      await post(url, { target: values.target, visibility: values.visibility, placement: values.placement });
      setSelection(undefined);
    });
  }

  function operate(plan: Plan, name: string, value: object = { fingerprint: plan.fingerprint }) {
    void action(name, () => post(`${pathFor(plan.plan_id)}/${name}`, value));
  }

  return <section className="employer-panel" aria-labelledby="hh-publication-heading">
    <h2 id="hh-publication-heading">Публикация на hh</h2>
    {(error || history.error) && <p className="notice error" role="alert">{error || history.error}</p>}
    <div className="employer-session">
      <button type="button" disabled={Boolean(pending)} onClick={() => void action('session', async () =>
        setSession(await api<Session>('/api/hh/session')))}>Проверить сессию hh</button>
      <p role="status">{pending === 'session' ? 'Проверяем сессию…' : session?.message ?? 'Готовность сессии ещё не проверена.'}</p>
      <details>
        <summary>Как подключить сессию</summary>
        <p>Выполните вход в открывшемся браузере, затем проверьте сессию здесь.</p>
        <pre><code>HH_SESSION_FILE=secrets/admin-runtime/hh_session.json make hh-login</code></pre>
      </details>
    </div>
    <form className="employer-form" onSubmit={prepare}>
      <fieldset disabled={Boolean(pending)}>
        <legend>Обновление существующего резюме</legend>
        <label>Идентификатор резюме hh<input required pattern="[a-fA-F0-9]{24,80}" value={values.target}
          onChange={event => change({ target: event.target.value })} aria-describedby="hh-target-help" /></label>
        <label>Видимость<select value={values.visibility} onChange={event => change({ visibility: event.target.value as Visibility })}>
          {Object.entries(visibilityLabels).map(([value, label]) => <option value={value} key={value}>{label}</option>)}
        </select></label>
        <label>Поля без прямого отображения<select value={values.placement} onChange={event => change({ placement: event.target.value as Placement })}>
          <option value="review">Показать ограничения</option>
          <option value="about">Перенести в «О себе»</option>
        </select></label>
      </fieldset>
      <p id="hh-target-help" className="muted">Возьмите идентификатор из ссылки на своё резюме после /resume/.</p>
      <button type="submit" disabled={Boolean(pending)}>{draft ? 'Пересобрать план' : 'Подготовить план'}</button>
    </form>
    {draft && !draftCurrent && <p className="notice" role="status">Параметры изменились. Пересоберите план и подтвердите его заново.</p>}
    {history.loading && !history.value && <p role="status">Загружаем публикации…</p>}
    {plans.map(plan => {
      const fields = Object.entries(plan.body.fields) as [Field, string][];
      const enabled = Boolean(draftCurrent) && !plan.body.issues.length && !pending;
      return <article className="employer-history" key={plan.plan_id}>
        <h3>{statusLabels[plan.status]}</h3>
        <p className="muted">{new Date(plan.created_at).toLocaleString('ru-RU')} · <a href={external(plan.body.target)}
          target="_blank" rel="noreferrer">Резюме на hh</a></p>
        <p>{visibilityLabels[plan.body.visibility]}</p>
        {plan.body.issues.length > 0 && <ul className="notice">{plan.body.issues.map(issue => <li key={issue}>{issue}</li>)}</ul>}
        <details open={plan.status === 'draft' || undefined}>
          <summary>Значения для отправки</summary>
          {fields.map(([field, value]) => <div key={field}><h4>{fieldLabels[field]}</h4><p className="employer-text">{value}</p></div>)}
          {plan.body.mapping.length > 0 && <details><summary>Отображение полей и ограничения</summary>
            <ul>{plan.body.mapping.map(row => <li key={row.entity_id + '.' + row.field}>
              <strong>{row.label}</strong> · {row.destination ?? 'Нужно решение'}{row.limitation && ` · ${row.limitation}`}
              <p className="employer-text">{row.value}</p>
            </li>)}</ul>
          </details>}
        </details>
        {plan.status === 'draft' && <div className="resume-actions">
          <button type="button" disabled={!enabled || Boolean(plan.content_confirmation)}
            onClick={() => operate(plan, 'confirm/content')}>{plan.content_confirmation ? 'Содержимое подтверждено' : 'Подтвердить содержимое'}</button>
          <button type="button" disabled={!enabled || Boolean(plan.visibility_confirmation)}
            onClick={() => operate(plan, 'confirm/visibility')}>{plan.visibility_confirmation ? 'Видимость подтверждена' : 'Подтвердить видимость'}</button>
          <button type="button" className="resume-primary"
            disabled={!enabled || !session?.ready || !plan.content_confirmation || !plan.visibility_confirmation}
            onClick={() => operate(plan, 'send')}>Отправить на hh</button>
          <button type="button" disabled={Boolean(pending)} onClick={() => operate(plan, 'cancel', {})}>Отменить план</button>
        </div>}
        {plan.result && <>
          <p role="status">{resultLabels[plan.result.code]}</p>
          {plan.result.steps.length > 0 && <ul>{plan.result.steps.map(step => <li key={step.field}>
            {fieldLabels[step.field as keyof typeof fieldLabels]} · {stepLabels[step.status]}
          </li>)}</ul>}
        </>}
        {plan.status === 'unknown' && <Observations plan={plan} disabled={Boolean(pending)} submit={value => operate(plan, 'review', value)} />}
      </article>;
    })}
  </section>;
}
