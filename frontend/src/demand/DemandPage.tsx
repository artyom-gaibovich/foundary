import { useEffect, useState, type FormEvent } from 'react';
import { DemandFilters } from './DemandFilters';
import { DemandResults } from './DemandResults';
import { DemandError, demandRequest, initial, type Form, type Snapshot, type Workspace } from './model';
import './demand.css';

function savedForm(workspace: Workspace): Form {
  const { source, value, filters, frequency } = workspace.body.input;
  const niche = source === 'niche';
  return { ...filters, ...frequency, source, value, limit: niche ? filters.limit : initial.limit,
    min_df: niche ? frequency.min_df : initial.min_df,
    sources: source === 'url' || source === 'text' ? initial.sources : frequency.sources };
}

export function DemandPage() {
  const [link] = useState(() => new URLSearchParams(location.search));
  const workspaceId = link.get('workspace');
  const snapshotId = link.get('snapshot');
  const [form, setForm] = useState<Form>(initial);
  const [workspace, setWorkspace] = useState<Workspace>();
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [busy, setBusy] = useState(Boolean(workspaceId || snapshotId));
  const [dirty, setDirty] = useState(false);
  const [error, setError] = useState<Error>();
  const [reload, setReload] = useState(0);

  useEffect(() => {
    if (!workspaceId && !snapshotId) return;
    const controller = new AbortController();
    setBusy(true);
    setError(undefined);
    const load = snapshotId
      ? demandRequest<Snapshot>('snapshots/' + encodeURIComponent(snapshotId), 'GET', undefined, controller.signal).then(setSnapshot)
      : demandRequest<Workspace>('workspaces/' + encodeURIComponent(workspaceId!), 'GET', undefined, controller.signal).then(result => {
          setWorkspace(result);
          setForm(savedForm(result));
          setDirty(false);
        });
    load.catch(next => { if (!controller.signal.aborted) setError(next); })
      .finally(() => { if (!controller.signal.aborted) setBusy(false); });
    return () => controller.abort();
  }, [workspaceId, snapshotId, reload]);

  async function perform(action: () => Promise<void>) {
    setBusy(true);
    setError(undefined);
    try {
      await action();
    } catch (next) {
      setError(next instanceof Error ? next : new Error('Не удалось выполнить действие.'));
    } finally {
      setBusy(false);
    }
  }

  function update(value: Partial<Form>) {
    setForm(current => ({ ...current, ...value }));
    setDirty(true);
    setError(undefined);
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    void perform(async () => {
      const result = await demandRequest<Workspace>('workspaces/sample', 'POST', {
        ...form, workspace_id: workspace?.workspace_id, revision: workspace?.revision ?? 0,
      });
      setWorkspace(result);
      setDirty(false);
      history.replaceState(null, '', '?workspace=' + result.workspace_id);
    });
  }

  function change(path: 'term' | 'vacancy', choice: object) {
    if (!workspace) return;
    void perform(async () => setWorkspace(await demandRequest<Workspace>(
      'workspaces/' + workspace.workspace_id + '/' + path, 'PUT', { ...choice, revision: workspace.revision },
    )));
  }

  function freeze() {
    if (!workspace) return;
    void perform(async () => {
      const result = await demandRequest<Snapshot>(
        'workspaces/' + workspace.workspace_id + '/snapshot', 'POST', { revision: workspace.revision },
      );
      setWorkspace({ ...workspace, snapshot_id: result.snapshot_id });
    });
  }

  function refresh() {
    if (workspace && !workspaceId) {
      void perform(async () => {
        const result = await demandRequest<Workspace>('workspaces/' + workspace.workspace_id);
        setWorkspace(result);
        setForm(savedForm(result));
        setDirty(false);
      });
    } else {
      setReload(value => value + 1);
    }
  }

  const data = snapshot?.body ?? workspace?.body;
  const conflict = error instanceof DemandError && error.code === 'DEMAND_REVISION_CONFLICT';
  const canFreeze = workspace && workspace.body.included_count > 0
    && Object.values(workspace.body.field_counts).some(field => field.filled);
  return <div className="demand-page">
    <header className="heading">
      <div><h1>{snapshotId ? 'Снимок спроса' : 'Вакансии и выборки'}</h1>
        <p>{snapshotId ? 'Состав, требования и отбор ключевых слов на момент фиксации.' : 'Проверьте требования вакансий и зафиксируйте спрос для адаптации.'}</p>
      </div>
      {snapshot && <><a href={'?workspace=' + snapshot.workspace_id}>К рабочей выборке</a>
        <a href={'/adaptation?demand=' + snapshot.snapshot_id}>К плану адаптации</a></>}
    </header>
    {!snapshotId && <DemandFilters form={form} update={update} loading={busy} submit={submit} />}
    {busy && <p className="notice" role="status">Загружаем данные…</p>}
    {error && <div className="notice error" role="alert"><p>{error.message}</p>
      {form.source === 'url' && !conflict && <button type="button" onClick={() => update({ source: 'text', value: '' })}>Вставить текст</button>}
      {(conflict || (!data && (workspaceId || snapshotId))) && <button type="button" onClick={refresh}>Загрузить текущие данные</button>}
    </div>}
    {!snapshotId && dirty && workspace && <p className="notice" role="status">Примените изменения, чтобы обновить результаты расчёта.</p>}
    {snapshot && <p className="muted demand-snapshot-id">Снимок {snapshot.snapshot_id} · {new Date(snapshot.created_at).toLocaleString('ru-RU')}</p>}
    {data && <DemandResults data={data} disabled={busy || dirty || conflict}
      exclude={snapshot ? undefined : (key, included) => change('vacancy', { vacancy_key: key, included })}
      select={snapshot ? undefined : (term, selected) => change('term', { term, selected })} />}
    {workspace && <footer className="demand-actions">
      <button type="button" className="demand-primary" disabled={busy || dirty || conflict || !canFreeze || !!workspace.snapshot_id}
        onClick={freeze}>Зафиксировать спрос</button>
      {workspace.snapshot_id && <a href={'?snapshot=' + workspace.snapshot_id}>Открыть сохранённый снимок</a>}
    </footer>}
  </div>;
}
