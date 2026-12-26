import { useEffect, useState } from 'react';
import { useResource } from '../resumes/model';
import { ActionButton, DetailPanel, Feedback, FormDialog, StatusBadge } from '../ui/controls';
import { Table } from './fields';
import { SearchForm } from './SearchForm';
import {
  catalog, collection, number, save, states, timestamp, triggers, useAction, useSearch,
  type Draft, type Job, type Result, type Run, type Settings,
} from './model';

const saved = (run: Run) => run.new + run.updated + run.unchanged;
const active = (state: Run['state'] | null) => state === 'queued' || state === 'running';
const results = (id: string) => location.assign('/resume-catalog?run=' + encodeURIComponent(id));

function Progress({ run }: { run: Run }) {
  return <progress aria-label="Обработано" max={run.found || 1}
    value={run.found == null ? undefined : saved(run) + run.unavailable} />;
}

function RunInfo({ run }: { run: Run & { settings: Settings } }) {
  const count = saved(run);
  const recent = useSearch<Result>(catalog + '/search', count ? {
    filters: { run_id: run.run_id }, sort: 'collected', limit: 6, offset: 0,
  } : undefined, 0, count);
  return <div className="rc-scroll rc-stack">
    <div className="rc-between"><strong>{run.name}</strong><StatusBadge>{run.resume_at ? 'Ожидает сброса лимита' : states[run.state]}</StatusBadge></div>
    {run.resume_at && <Feedback>Дневной лимит просмотров hh.ru исчерпан. Сбор продолжится автоматически
      { ' ' }{new Date(run.resume_at).toLocaleString('ru-RU', {
        timeZone: 'Europe/Moscow', day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit',
      })} по Москве. Сохранённые резюме уже доступны в каталоге.</Feedback>}
    <small>{triggers[run.trigger]} · {timestamp(run.created_at)} · {run.settings.query || 'Все резюме'}</small>
    {run.search_total != null && run.search_available != null && <small>
      Найдено {number(run.search_total)} · доступно {number(run.search_available)}
      {run.search_total > run.search_available && ' · hh.ru ограничил выдачу'}
    </small>}
    {run.found != null && run.search_available != null && run.found < run.search_available &&
      <Feedback>Неполная выдача. Получено {number(run.found)} уникальных ссылок из {number(run.search_available)} доступных.</Feedback>}
    <Progress run={run} />
    <div>Обработано {number(count + run.unavailable)}{run.found != null && ' из ' + number(run.found)}</div>
    <div className="rc-between rc-banner">
      <div>Новых <b>{number(run.new)}</b></div><div>Обновлено <b>{number(run.updated)}</b></div>
      <div>Без изменений <b>{number(run.unchanged)}</b></div><div>Недоступно <b>{number(run.unavailable)}</b></div>
    </div>
    {run.error_message && <Feedback error={run.state === 'failed'}>{run.error_message}</Feedback>}
    {run.state === 'stopped' && <small>Уже полученные резюме остались в каталоге.</small>}
    {run.state === 'failed' && <small>Если требуется вход работодателя, выполните <code>make hh-employer-login</code> и повторите запуск.</small>}
    {count > 0 && <h3>Последние сохранённые резюме</h3>}
    {recent.error && <Feedback error retry={recent.retry}>{recent.error}</Feedback>}
    {recent.value?.rows.map(row => <div key={row.hh_id}>{[row.title, row.region].filter(Boolean).join(' · ')}</div>)}
  </div>;
}

export default function CollectionPage() {
  const [offset, setOffset] = useState(0);
  const [revision, setRevision] = useState(0);
  const [login, setLogin] = useState(false);
  const [edit, setEdit] = useState<Job | 'once' | 'new'>();
  const [runId, setRunId] = useState(() => new URLSearchParams(location.search).get('run') || '');
  const action = useAction();
  const jobs = useResource<{ jobs: Job[] }>(collection + '/jobs', revision);
  const history = useResource<{ runs: Run[] }>(collection + '/runs?limit=50&offset=' + offset, revision);
  const detail = useResource<Run & { settings: Settings }>(runId ? collection + '/runs/' + encodeURIComponent(runId) : undefined, revision);
  const account = useResource<{ verified: boolean }>(collection + '/account', revision);
  const refresh = () => setRevision(n => n + 1);
  const running = history.value?.runs.some(run => active(run.state) && !run.resume_at)
    || (active(detail.value?.state || null) && !detail.value?.resume_at);
  useEffect(() => {
    const timer = window.setInterval(refresh, running ? 1500 : 5000);
    return () => window.clearInterval(timer);
  }, [running]);

  const open = (id: string) => { action.clear(); setRunId(id); };
  const form = (value: typeof edit) => { action.clear(); setEdit(value); };
  const close = () => { if (!action.busy) { form(undefined); open(''); } };
  function enqueue(path: string, settings?: Settings) {
    return action.perform(async () => {
      const result = await save<{ run_id: string }>(collection + path, settings);
      setEdit(undefined);
      setOffset(0);
      open(result.run_id);
      refresh();
    });
  }
  function submit(draft: Draft) {
    if (edit === 'once') return enqueue('/runs', draft.settings);
    return action.perform(async () => {
      const job = typeof edit === 'object' ? edit : undefined;
      await save(collection + '/jobs' + (job ? '/' + job.job_id : ''), draft, job ? 'PUT' : 'POST');
      setEdit(undefined);
      refresh();
    });
  }
  function stop(id: string) {
    return <ActionButton color="error" size="small" disabled={action.busy} onClick={() => action.perform(async () => {
      await save(collection + '/runs/' + id + '/stop');
      refresh();
    })}>Остановить</ActionButton>;
  }
  function actions(run: Run, panel = false) {
    const retry = run.state === 'stopped' || run.state === 'failed';
    return <div className="rc-between">
      {active(run.state) ? stop(run.run_id) : retry &&
        <ActionButton size="small" disabled={action.busy} onClick={() => enqueue('/runs/' + run.run_id + '/retry')}>Повторить</ActionButton>}
      {(panel || run.state === 'succeeded') &&
        <ActionButton size="small" variant={panel ? 'contained' : 'text'} disabled={!saved(run)}
          onClick={() => results(run.run_id)}>К резюме</ActionButton>}
    </div>;
  }
  const verified = !!account.value?.verified;
  const toggle = <div className="rc-row">
    <label className="rc-check"><input type="checkbox" role="switch" checked={verified} disabled={!account.value || action.busy}
      onChange={() => action.perform(async () => {
        await save(collection + '/account', { verified: !verified }, 'PUT');
        refresh();
      })} />Аккаунт проверен</label>
    <small>{verified ? 'Вся выдача в рамках доступа' : 'Только доступные резюме'}</small>
  </div>;
  const loadError = jobs.error || history.error || account.error;
  const runs = history.value?.runs || [];
  return <div className="rc-page">
    <header className="heading"><h1>Сбор резюме</h1>
      <div className="rc-row"><ActionButton onClick={() => form('once')}>Разовый сбор</ActionButton>
        <ActionButton variant="contained" onClick={() => form('new')}>Новое задание</ActionButton></div>
    </header>
    <div className="rc-between rc-account">
      <div className="rc-row"><strong>Работодатель hh.ru</strong><ActionButton variant="text" onClick={() => setLogin(true)}>Как войти</ActionButton></div>
      {toggle}
    </div>
    {login && <FormDialog title="Вход работодателя" onClose={() => setLogin(false)}>
      <p>В корне проекта выполните <code>make hh-employer-login</code> и войдите в hh.ru как работодатель. Сессия соискателя сохранится отдельно.</p>
      <p>Переключатель «Аккаунт проверен» действует для всех заданий. Права доступа на hh.ru остаются прежними.</p>
      <ActionButton onClick={() => setLogin(false)}>Закрыть</ActionButton>
    </FormDialog>}
    {loadError && <Feedback error retry={refresh}>{loadError}</Feedback>}
    {!runId && !edit && action.error && <Feedback error>{action.error}</Feedback>}
    <section><h2>Задания</h2>
      <Table headings={['Задание', 'Запуск', 'Расписание', 'Последний запуск', 'Новых', 'Обновлено']}
        empty={jobs.loading ? 'Загружаем задания…' : 'Сохранённых заданий пока нет.'}
        rows={(jobs.value?.jobs || []).map(job => {
          const last = runs.find(r => r.run_id === job.run_id);
          return { key: job.job_id, cells: [
            <><button className="rc-link" onClick={() => form(job)}>{job.name}</button><small>{job.settings.query || 'Все резюме'}</small></>,
            job.run_id && active(job.last_state) ? stop(job.run_id) :
              <ActionButton size="small" disabled={action.busy} onClick={() => enqueue('/jobs/' + job.job_id + '/run')}>Запустить сейчас</ActionButton>,
            job.enabled ? <span title={job.next_at ? 'Следующий запуск ' + timestamp(job.next_at) : undefined}>
              Ежедневно · {job.local_time.slice(0, 5)}<small>{job.timezone}</small></span> : 'Выключено',
            job.run_id && job.last_state ? <><button className="rc-link" onClick={() => open(job.run_id!)}>{states[job.last_state]}</button>
              {last && active(last.state) ? <Progress run={last} /> : job.last_at && <small>{timestamp(job.last_at)}</small>}</> : '—',
            job.new ?? '—', job.updated ?? '—',
          ] };
        })} />
    </section>
    <section><h2>История запусков</h2>
      <Table headings={['Начало ↓', 'Задание', 'Источник', 'Состояние', 'Сохранено', 'Действие']}
        empty={history.loading ? 'Загружаем историю…' : 'Запусков пока нет.'}
        rows={runs.map(run => ({ key: run.run_id, cells: [
          timestamp(run.created_at), <button className="rc-link" onClick={() => open(run.run_id)}>{run.name}</button>,
          triggers[run.trigger], <StatusBadge tone={active(run.state) ? 'info' : run.state === 'failed' ? 'error' : run.state === 'succeeded' ? 'success' : 'warning'}>
            {run.resume_at ? 'Ожидает сброса лимита' : states[run.state]}</StatusBadge>,
          run.found != null ? number(saved(run)) + ' из ' + number(run.found) : '—', actions(run),
        ] }))} />
      {(offset > 0 || runs.length === 50) && <div className="rc-row rc-end">
        <ActionButton size="small" disabled={!offset} onClick={() => setOffset(offset - 50)}>Более новые</ActionButton>
        <ActionButton size="small" disabled={runs.length < 50} onClick={() => setOffset(offset + 50)}>Более ранние</ActionButton>
      </div>}
    </section>
    {edit && <DetailPanel open title={edit === 'once' ? 'Разовый сбор' : edit === 'new' ? 'Новое задание' : 'Настройки задания'} onClose={close}>
      <SearchForm once={edit === 'once'} job={typeof edit === 'object' ? edit : undefined} close={close} submit={submit}
        busy={action.busy} error={action.error} account={toggle} verified={verified} />
    </DetailPanel>}
    {runId && <DetailPanel open title="Запуск сбора" onClose={close}>
      <div className="rc-panel">
        {detail.error && <Feedback error retry={refresh}>{detail.error}</Feedback>}
        {detail.value ? <RunInfo run={detail.value} /> : !detail.error && <p role="status">Загружаем запуск…</p>}
        <footer className="rc-footer">{action.error && <Feedback error>{action.error}</Feedback>}
          {detail.value && actions(detail.value, true)}</footer>
      </div>
    </DetailPanel>}
  </div>;
}
