import { useRef, useState, type FormEvent } from 'react';
import { post, useResource, versionName, type Connection, type Version } from '../resumes/model';
import { ActionButton, Feedback, FormField, SelectField } from '../ui/controls';
import { CoverLetterResult } from './CoverLetterResult';
import { originalVacancyLink, type VacancyCard } from './letter';
import './cover-letter.css';

type LinkVacancy = {
  source: 'url';
  title: string | null;
  employer: string | null;
  url: string;
  description: string;
  key_skills: string | null;
  experience: string | null;
};
type NotificationMatch = { id: string; versionId: string };
type Match = { demandId: string; vacancyKey: string; versionId: string };
type VersionState = { versions: Version[]; loading: boolean; error?: string; refresh: () => void };
type Snapshot = { body: { vacancies: VacancyCard[] } };

const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
const acceptedDate = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'short', timeStyle: 'short' });

function readMatch(params: URLSearchParams): Match | null {
  const demandId = params.get('demand_id') ?? '';
  const vacancyKey = params.get('vacancy_key') ?? '';
  const versionId = params.get('version_id') ?? '';
  return uuid.test(demandId) && uuid.test(versionId) && vacancyKey && vacancyKey.length <= 2048
    ? { demandId, vacancyKey, versionId } : null;
}

export function CoverLetterPage({ versions }: { versions: VersionState }) {
  const [params, setParams] = useState(() => new URLSearchParams(location.search));
  const operation = params.get('operation');
  const notificationId = params.get('match_id') ?? '';
  const versionId = params.get('version_id') ?? '';
  const notification = /^[0-9]{1,20}$/.test(notificationId) && uuid.test(versionId)
    ? { id: notificationId, versionId } : undefined;
  const hasMatch = ['demand_id', 'vacancy_key', 'version_id'].some(key => params.has(key));
  const match = hasMatch ? readMatch(params) : null;

  function open(operationId?: string) {
    const next = new URLSearchParams();
    if (operationId) next.set('operation', operationId);
    history.replaceState(null, '', location.pathname + (operationId ? '?' + next : ''));
    setParams(next);
  }

  return <div className="cover-letter-page">
    <h1>Письмо по ссылке</h1>
    {operation && uuid.test(operation) ? <CoverLetterResult operationId={operation} onReset={() => open()} />
      : <>
        {(operation || hasMatch && !match && !notification) && <Feedback error>Ссылка на письмо или совпадение неполная. Можно начать по ссылке на вакансию.</Feedback>}
        <CoverLetterForm key={params.toString()} match={match} notification={notification} versions={versions} onStarted={open} />
      </>}
  </div>;
}

function CoverLetterForm({ match, notification, versions, onStarted }: {
  match: Match | null; notification?: NotificationMatch; versions: VersionState; onStarted: (id: string) => void;
}) {
  const [source, setSource] = useState<'link' | 'text' | 'match' | 'notification'>(notification ? 'notification' : match ? 'match' : 'link');
  const [url, setUrl] = useState('');
  const [description, setDescription] = useState('');
  const [vacancy, setVacancy] = useState<LinkVacancy>();
  const [versionId, setVersion] = useState(notification?.versionId ?? match?.versionId ?? '');
  const [connectionId, setConnection] = useState('');
  const [pending, setPending] = useState<'preview' | 'launch'>();
  const [linkError, setLinkError] = useState('');
  const [error, setError] = useState('');
  const [revision, refresh] = useState(0);
  const request = useRef<{ key: string; id: string }>();
  const connections = useResource<{ connections: Connection[] }>('/api/connections', revision);
  const snapshot = useResource<Snapshot>(source === 'match' && match
    ? `/api/demand/snapshots/${match.demandId}` : undefined, revision);
  const notified = useResource<{ card: LinkVacancy }>(source === 'notification' && notification
    ? '/api/vacancy-matches/' + notification.id : undefined, revision);
  const matched = snapshot.value?.body.vacancies.find(item => item.key === match?.vacancyKey);
  const selectedVersion = versions.versions.find(item => item.version_id === versionId)
    ?? (!versionId && versions.versions.length === 1 ? versions.versions[0] : undefined);
  const options = connections.value?.connections ?? [];
  const selectedConnection = options.find(item => item.connection_id === connectionId)
    ?? (!connectionId && options.length === 1 ? options[0] : undefined);
  const ready = source === 'notification' ? Boolean(notified.value?.card) : source === 'match' ? Boolean(matched) : source === 'text'
    ? Boolean(description.trim()) : Boolean(vacancy);

  async function loadVacancy() {
    setPending('preview');
    setLinkError('');
    setError('');
    setVacancy(undefined);
    try {
      const result = await post<{ vacancy: LinkVacancy }>('/api/employer/cover-letter/preview', { url: url.trim() });
      setVacancy(result.vacancy);
    } catch (failure) {
      setLinkError(failure instanceof Error ? failure.message : 'Не удалось загрузить вакансию.');
      setSource('text');
    } finally {
      setPending(undefined);
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (pending) return;
    if (source === 'link' && !vacancy && url.trim()) {
      await loadVacancy();
      return;
    }
    if (!ready || !selectedVersion || !selectedConnection) return;
    const connection_id = selectedConnection.connection_id;
    const saved = source === 'match' && match;
    const body = saved
      ? { demand_id: saved.demandId, vacancy_key: saved.vacancyKey, connection_id, kind: 'cover_letter' }
      : { connection_id, vacancy: source === 'text'
        ? { source: 'text', description: description.trim(), url: originalVacancyLink(url) }
        : source === 'notification' ? notified.value?.card : vacancy };
    const path = `/api/versions/${selectedVersion.version_id}/employer${saved ? '' : '/cover-letter'}`;
    const key = path + JSON.stringify(body);
    const id = request.current?.key === key ? request.current.id : crypto.randomUUID();
    request.current = { key, id };
    setPending('launch');
    setError('');
    try {
      const result = await post<{ operation_id: string }>(path, { ...body, request_id: id });
      onStarted(result.operation_id);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Не удалось запустить подготовку письма.');
    } finally {
      setPending(undefined);
    }
  }

  function changeSource(next: 'link' | 'text') {
    setLinkError('');
    setError('');
    setSource(next);
  }

  return <form className="cover-letter-flow" onSubmit={submit} noValidate>
    <section className="cover-letter-section" aria-labelledby="letter-vacancy-heading">
      <h2 id="letter-vacancy-heading">Вакансия</h2>
      {(source === 'link' || source === 'text') && <FormField fullWidth type="url" label="Ссылка на вакансию hh.ru"
        placeholder="https://hh.ru/vacancy/…" value={url} disabled={Boolean(pending)}
        slotProps={{ htmlInput: { maxLength: 2048, autoCapitalize: 'none', inputMode: 'url' } }}
        onChange={event => { setUrl(event.target.value); setVacancy(undefined); setLinkError(''); }} />}
      {linkError && <Feedback error>{linkError}</Feedback>}
      {source === 'link' && <div className="cover-letter-actions">
        <ActionButton type={vacancy ? 'button' : 'submit'} variant={vacancy ? 'outlined' : 'contained'}
          disabled={!url.trim() || Boolean(pending)} onClick={vacancy ? () => void loadVacancy() : undefined}>
          {pending === 'preview' ? 'Загружаем…' : vacancy ? 'Обновить карточку' : 'Загрузить карточку'}
        </ActionButton>
        <ActionButton variant="text" disabled={Boolean(pending)} onClick={() => changeSource('text')}>Вставить описание</ActionButton>
      </div>}
      {source === 'text' && <>
        <FormField fullWidth multiline minRows={5} maxRows={12} label="Описание вакансии"
          required value={description} slotProps={{ htmlInput: { maxLength: 100_000 } }}
          disabled={Boolean(pending)} onChange={event => setDescription(event.target.value)} />
        <ActionButton variant="text" disabled={Boolean(pending)} onClick={() => changeSource('link')}>Загрузить по ссылке</ActionButton>
      </>}
      {source === 'link' && vacancy && <VacancyPreview title={vacancy.title} employer={vacancy.employer}
        description={vacancy.description} skills={vacancy.key_skills} />}
      {source === 'notification' && <>
        {notified.loading && !notified.value && <p role="status">Загружаем карточку совпадения…</p>}
        {notified.error && <Feedback error retry={() => refresh(value => value + 1)}>{notified.error}</Feedback>}
        {notified.value && <VacancyPreview title={notified.value.card.title} employer={notified.value.card.employer}
          description={notified.value.card.description} skills={notified.value.card.key_skills} />}
      </>}
      {source === 'match' && <>
        {snapshot.loading && !matched && <p role="status">Загружаем сохранённую вакансию…</p>}
        {snapshot.error && <Feedback error retry={() => refresh(value => value + 1)}>{snapshot.error}</Feedback>}
        {snapshot.value && !matched && <Feedback error>Вакансия отсутствует в сохранённом снимке.</Feedback>}
        {matched && <VacancyPreview title={matched.title} employer={matched.employer}
          description={matched.fields.description || matched.fields.requirements || matched.fields.responsibilities}
          skills={matched.fields.key_skills} />}
        <ActionButton variant="text" disabled={Boolean(pending)} onClick={() => changeSource('link')}>Выбрать другую вакансию</ActionButton>
      </>}
    </section>
    {source !== 'link' || vacancy ? <section className="cover-letter-section" aria-labelledby="letter-settings-heading">
      <h2 id="letter-settings-heading">Параметры письма</h2>
      {versions.loading && !versions.versions.length && <p role="status">Загружаем принятые версии…</p>}
      {versions.error && <Feedback error retry={versions.refresh}>{versions.error}</Feedback>}
      {!versions.loading && !versions.error && !versions.versions.length
        && <Feedback>Примите версию в разделе <a href="/">«Резюме»</a>, чтобы подготовить письмо.</Feedback>}
      {match && versionId === match.versionId && !versions.loading && !versions.error
        && !selectedVersion && versions.versions.length > 0 && <Feedback error>Предвыбранная версия недоступна. Выберите принятую версию.</Feedback>}
      <SelectField fullWidth required label="Принятая версия резюме" value={selectedVersion?.version_id ?? ''}
        disabled={!versions.versions.length || Boolean(pending)} onChange={event => setVersion(event.target.value)}>
        <option value="">Выберите версию</option>
        {versions.versions.map(item => <option key={item.version_id} value={item.version_id}>
          {versionName(item)} · {acceptedDate.format(new Date(item.accepted_at.replace(' ', 'T')))}
        </option>)}
      </SelectField>
      {connections.loading && !options.length && <p role="status">Загружаем подключения…</p>}
      {connections.error && <Feedback error retry={() => refresh(value => value + 1)}>{connections.error}</Feedback>}
      {connections.value && !options.length && <Feedback>Добавьте исполнителя в разделе <a href="/connections">«Подключения»</a>.</Feedback>}
      <SelectField fullWidth required label="Исполнитель" value={selectedConnection?.connection_id ?? ''}
        disabled={!options.length || Boolean(pending)} onChange={event => setConnection(event.target.value)}>
        <option value="">Выберите подключение</option>
        {options.map(item => <option key={item.connection_id} value={item.connection_id}>{item.name} · {item.model}</option>)}
      </SelectField>
      {error && <Feedback error>{error}</Feedback>}
      <div className="cover-letter-actions">
        <ActionButton type="submit" variant="contained" disabled={!ready || !selectedVersion || !selectedConnection || Boolean(pending)}>
          {pending === 'launch' ? 'Запускаем…' : 'Подготовить письмо'}
        </ActionButton>
      </div>
    </section> : null}
  </form>;
}

function VacancyPreview({ title, employer, description, skills }: {
  title: string | null; employer: string | null; description: string | null; skills: string | null;
}) {
  return <div className="cover-letter-vacancy">
    <h3>{title || 'Карточка вакансии'}</h3>
    {employer && <p className="muted">{employer}</p>}
    {skills && <p>{skills}</p>}
    {description && <details><summary>Описание вакансии</summary>
      <p className="cover-letter-description">{description}</p>
    </details>}
  </div>;
}
