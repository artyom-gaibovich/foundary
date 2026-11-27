import { useEffect, useState } from 'react';
import type { GridColDef } from '@mui/x-data-grid';
import { api, useResource } from '../resumes/model';
import { ActionButton, DetailPanel, Feedback, StatusBadge, useCompact } from '../ui/controls';
import { RecordsTable } from '../ui/RecordsTable';
import { CollectionForm, type JobDraft } from './CollectionForm';
import './collection.css';

type State = 'queued' | 'running' | 'succeeded' | 'failed' | 'skipped';
type Counts = { new: number; updated: number; unchanged: number };
type Run = Counts & {
  run_id: string; name: string; trigger: 'scheduled' | 'manual' | 'once'; state: State;
  collection_state: State; extraction_state: State; created_at: string;
};
type Job = JobDraft & Counts & { job_id: string; next_at: string | null; run_id: string | null; last_state: State | null };
type Card = { hh_id: string; title: string; published_at: string | null; change: 'new' | 'updated' | 'unchanged' };
type Extraction = { hh_id: string; selection_id: string; name: string; prompt_id: string; state: State; error_message: string | null };
type RunDetail = Run & {
  correlation_id: string; found: number | null; attempts: number; unavailable_ids: string[];
  error_code: string | null; error_message: string | null;
  settings: JobDraft['settings']; cards: Card[]; extractions: Extraction[];
};

const statuses: Record<State, string> = {
  queued: 'В очереди', running: 'В работе', succeeded: 'Завершён', failed: 'Ошибка', skipped: 'Пропущен',
};
const triggers = { scheduled: 'По расписанию', manual: 'Вручную', once: 'Разовый' };
const cardChanges = { new: 'Новая', updated: 'Обновлена', unchanged: 'Без изменений' };
const endpoint = '/api/vacancy-collection';
const authorizationErrors = new Map([
  ['HH_COLLECTION_AUTH_REQUIRED', 'Для сбора нужна действующая сессия hh.ru.'],
  ['HH_COLLECTION_UNAUTHORIZED', 'Сессия hh.ru больше не действует.'],
  ['HH_COLLECTION_CAPTCHA_REQUIRED', 'hh.ru запросил проверку в браузере. Сохранённые карточки останутся в запуске.'],
  ['HH_COLLECTION_FORBIDDEN', 'hh.ru ограничил доступ. Откройте hh.ru через make hh-login и повторите запуск.'],
]);
const active = (state?: State | null) => state === 'queued' || state === 'running';
const formatDate = (value: string | null) => value ? new Date(value).toLocaleString('ru-RU') : '—';
const publicationColumn: GridColDef<Card> = { field: 'published_at', headerName: 'Публикация', width: 155, valueFormatter: formatDate };

function StateBadge({ state }: { state: State }) {
  const tone = state === 'failed' ? 'error' : state === 'succeeded' ? 'success' : active(state) ? 'info' : 'default';
  return <StatusBadge tone={tone}>{statuses[state]}</StatusBadge>;
}

const cardColumns: GridColDef<Card>[] = [
  { field: 'title', headerName: 'Вакансия', minWidth: 150, flex: 1, renderCell: ({ row, tabIndex }) =>
    <a tabIndex={tabIndex} href={`https://hh.ru/vacancy/${row.hh_id}`} target="_blank" rel="noreferrer">{row.title || row.hh_id}</a> },
  publicationColumn,
  { field: 'change', headerName: 'Карточка', width: 150, renderCell: ({ row }) => cardChanges[row.change] },
];

const extractionColumns: GridColDef<Extraction>[] = [
  { field: 'hh_id', headerName: 'Вакансия', width: 110 },
  { field: 'name', headerName: 'Направление', minWidth: 150, flex: 1 },
  { field: 'prompt_id', headerName: 'Промпт', width: 80 },
  { field: 'state', headerName: 'Состояние', minWidth: 125, flex: 1,
    renderCell: ({ row }) => row.error_message ? <span className="collection-error-cell">{row.error_message}</span>
      : <StateBadge state={row.state} /> },
];

function CollectionSetup({ afterFailure = false }: { afterFailure?: boolean }) {
  return <details className="collection-setup" open={afterFailure}>
    <summary>Как войти в hh.ru для сбора вакансий</summary>
    <ol>
      <li>В корне проекта выполните <code>make hh-login</code>.</li>
      <li>В браузере войдите по телефону или пройдите проверку, если её запросит hh.ru. Сессия сохранится автоматически.</li>
      <li>{afterFailure ? 'Нажмите «Повторить запуск». Параметры поиска сохранятся.' : 'Нажмите «Разовый сбор» или запустите сохранённое задание.'}</li>
    </ol>
    {!afterFailure && <p>Для первого включения сборщика выполните <code>make hh-collection-up</code>.</p>}
  </details>;
}

function RunInfo({ run, busy, retry, sample }: { run: RunDetail; busy: boolean; retry: () => void; sample: () => void }) {
  const compact = useCompact();
  const { extractions } = run;
  const completed = extractions.filter(item => item.state === 'succeeded').length;
  const failed = extractions.filter(item => item.state === 'failed').length;
  const authorizationError = run.error_code ? authorizationErrors.get(run.error_code) : undefined;
  const errorMessage = authorizationError ?? run.error_message;
  return <div className="collection-run">
    <dl>
      <div><dt>Запуск</dt><dd>{triggers[run.trigger]} · {formatDate(run.created_at)}</dd></div>
      <div><dt>Запрос hh.ru</dt><dd>{run.settings.query} · {run.settings.period_days} дн.</dd></div>
      {run.settings.area && <div><dt>Код региона</dt><dd>{run.settings.area}</dd></div>}
      <div><dt>Сбор</dt><dd><StateBadge state={run.collection_state} />{run.found !== null && <span>
        {run.new + run.updated + run.unchanged} из {run.found} карточек
      </span>}</dd></div>
      {!!run.unavailable_ids?.length && <div><dt>Недоступно на hh.ru</dt><dd>
        {run.unavailable_ids.length} вакансий
      </dd></div>}
      <div><dt>Извлечение</dt><dd><StateBadge state={run.extraction_state} />{!!extractions.length && <span>
        Готово {completed} · ожидает {extractions.length - completed - failed} · с ошибкой {failed}
      </span>}</dd></div>
      <div><dt>Попыток</dt><dd>{run.attempts}</dd></div>
      <div><dt>Идентификатор корреляции</dt><dd><code>{run.correlation_id}</code></dd></div>
    </dl>
    {errorMessage && <Feedback error>{errorMessage}</Feedback>}
    {authorizationError && <CollectionSetup afterFailure />}
    <div className="collection-actions">
      {run.state === 'failed' && <ActionButton onClick={retry} disabled={busy}>Повторить запуск</ActionButton>}
      {run.collection_state === 'succeeded' && !!run.cards.length && <ActionButton variant="contained" onClick={sample} disabled={busy}>
        Рассчитать выборку
      </ActionButton>}
    </div>
    <h3>Вакансии запуска</h3>
    <RecordsTable rows={run.cards} columns={cardColumns} columnVisibilityModel={{ change: !compact }} getRowId={row => row.hh_id}
      emptyMessage="Карточки пока не сохранены." aria-label="Вакансии запуска" />
    {!!extractions.length && <><h3>Извлечения по направлениям</h3>
      <RecordsTable rows={extractions} columns={extractionColumns} getRowId={row => row.hh_id + row.selection_id}
        emptyMessage="Извлечений пока нет." aria-label="Извлечения по направлениям" /></>}
  </div>;
}

export function CollectionPage() {
  const [revision, setRevision] = useState(0);
  const [runId, setRunId] = useState(() => new URLSearchParams(location.search).get('run') ?? undefined);
  const [editing, setEditing] = useState<Job | 'new' | 'once'>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const [offset, setOffset] = useState(0);
  const limit = 50;
  const jobs = useResource<{ jobs: Job[] }>(endpoint + '/jobs', revision);
  const history = useResource<{ runs: Run[] }>(endpoint + `/runs?limit=${limit}&offset=${offset}`, revision);
  const detail = useResource<RunDetail>(runId ? endpoint + '/runs/' + runId : undefined, revision);
  const refresh = () => setRevision(current => current + 1);

  useEffect(() => {
    const timer = window.setInterval(() => setRevision(current => current + 1), 5000);
    return () => window.clearInterval(timer);
  }, []);

  async function perform(action: () => Promise<void>) {
    setBusy(true);
    setError(undefined);
    try {
      await action();
      refresh();
    } catch (next) {
      setError(next instanceof Error ? next.message : 'Не удалось выполнить действие.');
    } finally {
      setBusy(false);
    }
  }

  const open = (id: string) => { setError(undefined); setRunId(id); };
  const openForm = (job: Job | 'new' | 'once') => { setError(undefined); setEditing(job); };
  const enqueue = (path: string, body?: object) => perform(async () => {
    const result = await api<{ run_id: string }>(endpoint + path, {
      method: 'POST', headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: body && JSON.stringify(body),
    });
    setOffset(0);
    setEditing(undefined);
    open(result.run_id);
  });

  function save(value: JobDraft) {
    if (editing === 'once') { void enqueue('/runs', value.settings); return; }
    void perform(async () => {
      const jobId = typeof editing === 'object' ? editing.job_id : undefined;
      await api(endpoint + (jobId ? '/jobs/' + jobId : '/jobs'),
        { method: jobId ? 'PUT' : 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value) });
      setEditing(undefined);
    });
  }

  const jobColumns: GridColDef<Job>[] = [
    { field: 'name', headerName: 'Задание', minWidth: 160, flex: 1, renderCell: ({ row, tabIndex }) =>
      <ActionButton variant="text" tabIndex={tabIndex} onClick={() => openForm(row)}>{row.name}</ActionButton> },
    { field: 'run', headerName: 'Запуск', width: 150, sortable: false, renderCell: ({ row, tabIndex }) =>
      <ActionButton tabIndex={tabIndex} size="small" disabled={busy || active(row.last_state)}
        onClick={() => void enqueue(`/jobs/${row.job_id}/run`)}>Запустить сейчас</ActionButton> },
    { field: 'next_at', headerName: 'Следующий запуск', width: 205, renderCell: ({ row }) =>
      row.enabled ? <span className="collection-schedule">{formatDate(row.next_at)}<br />{row.local_time.slice(0, 5)} · {row.timezone}</span> : 'Выключен' },
    { field: 'last_state', headerName: 'Последний запуск', width: 155, renderCell: ({ row, tabIndex }) =>
      row.run_id && row.last_state && <ActionButton tabIndex={tabIndex} variant="text" onClick={() => open(row.run_id!)}>
        {statuses[row.last_state]}
      </ActionButton> },
    { field: 'new', headerName: 'Новых', width: 85 },
    { field: 'updated', headerName: 'Обновлено', width: 108 },
    { field: 'unchanged', headerName: 'Без изменений', width: 135 },
  ];
  const runColumns: GridColDef<Run>[] = [
    { field: 'name', headerName: 'Запуск', minWidth: 175, flex: 1, renderCell: ({ row, tabIndex }) =>
      <ActionButton tabIndex={tabIndex} variant="text" onClick={() => open(row.run_id)}>{row.name}</ActionButton> },
    { field: 'created_at', headerName: 'Начало', width: 164, valueFormatter: formatDate },
    { field: 'trigger', headerName: 'Источник', width: 142, renderCell: ({ row }) => triggers[row.trigger] },
    { field: 'collection_state', headerName: 'Сбор', width: 130, renderCell: ({ row }) => <StateBadge state={row.collection_state} /> },
    { field: 'extraction_state', headerName: 'Извлечение', width: 130, renderCell: ({ row }) => <StateBadge state={row.extraction_state} /> },
    { field: 'new', headerName: 'Новых', width: 85 },
    { field: 'updated', headerName: 'Обновлено', width: 108 },
    { field: 'unchanged', headerName: 'Без изменений', width: 135 },
  ];

  return <div className="collection-page">
    <header className="heading"><h1>Сбор вакансий</h1>
      <div className="collection-actions">
        <ActionButton onClick={() => openForm('once')}>Разовый сбор</ActionButton>
        <ActionButton variant="contained" onClick={() => openForm('new')}>Новое задание</ActionButton>
      </div>
    </header>
    <CollectionSetup />
    {!editing && !runId && error && <Feedback error>{error}</Feedback>}
    <section aria-labelledby="collection-jobs">
      <h2 id="collection-jobs">Задания</h2>
      {jobs.error && <Feedback error retry={refresh}>{jobs.error}</Feedback>}
      <RecordsTable rows={jobs.value?.jobs ?? []} columns={jobColumns} getRowId={row => row.job_id}
        loading={jobs.loading && !jobs.value} emptyMessage="Сохранённых заданий пока нет." aria-label="Задания сбора" />
    </section>
    <section aria-labelledby="collection-history">
      <h2 id="collection-history">История запусков</h2>
      {history.error && <Feedback error retry={refresh}>{history.error}</Feedback>}
      <RecordsTable rows={history.value?.runs ?? []} columns={runColumns} getRowId={row => row.run_id}
        loading={history.loading && !history.value} emptyMessage="Запусков пока нет." aria-label="История запусков" />
      {(offset > 0 || history.value?.runs.length === limit) && <div className="collection-actions">
        <ActionButton size="small" disabled={!offset} onClick={() => setOffset(offset - limit)}>Более новые</ActionButton>
        <ActionButton size="small" disabled={history.value?.runs.length !== limit} onClick={() => setOffset(offset + limit)}>Более ранние</ActionButton>
      </div>}
    </section>
    <DetailPanel open={!!editing} title={editing === 'once' ? 'Разовый сбор' : editing === 'new' ? 'Новое задание' : 'Настройки задания'}
      onClose={() => { if (!busy) setEditing(undefined); }}>
      {error && <Feedback error>{error}</Feedback>}
      {editing && <CollectionForm key={typeof editing === 'object' ? editing.job_id : editing}
        job={typeof editing === 'object' ? { name: editing.name, settings: editing.settings, enabled: editing.enabled,
          local_time: editing.local_time, timezone: editing.timezone, revision: editing.revision } : undefined}
        once={editing === 'once'} busy={busy} submit={save} close={() => setEditing(undefined)} />}
    </DetailPanel>
    <DetailPanel open={!!runId} title={detail.value?.name ?? 'Запуск сбора'}
      onClose={() => { if (!busy) setRunId(undefined); }}>
      {(error || detail.error) && <Feedback error retry={detail.error ? refresh : undefined}>{error || detail.error}</Feedback>}
      {detail.loading && !detail.value && <p role="status">Загружаем запуск…</p>}
      {detail.value && <RunInfo run={detail.value} busy={busy}
        retry={() => void enqueue(`/runs/${runId}/retry`)}
        sample={() => void perform(async () => {
          const result = await api<{ workspace_id: string }>(endpoint + `/runs/${runId}/sample`, { method: 'POST' });
          location.assign(`/demand?workspace=${result.workspace_id}`);
        })} />}
    </DetailPanel>
  </div>;
}
