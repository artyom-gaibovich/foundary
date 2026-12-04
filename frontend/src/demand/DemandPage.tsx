import { useEffect, useId, useRef, useState, type FormEvent } from 'react';
import Tab from '@mui/material/Tab';
import Tabs from '@mui/material/Tabs';
import { useResource } from '../resumes/model';
import { ActionButton, Feedback, FormField, SelectField } from '../ui/controls';
import { DemandFilters } from './DemandFilters';
import { DemandResults } from './DemandResults';
import { ExtractionPrompts } from './ExtractionPrompts';
import { DemandError, demandRequest, initial, type Catalog, type DemandInput, type Form, type Selection,
  type SelectionSummary, type Snapshot, type SnapshotSummary, type Workspace } from './model';
import './demand.css';

function savedForm(input: DemandInput): Form {
  const { source, value, filters, frequency } = input;
  const niche = source === 'niche';
  const legacy = !('collection_query' in filters);
  return { ...initial, ...filters, ...frequency, source, value, limit: niche ? filters.limit : initial.limit,
    search_query: legacy ? '' : filters.search_query,
    collection_query: legacy ? filters.search_query : filters.collection_query ?? '',
    publication_days: niche ? filters.publication_days ?? null : initial.publication_days,
    min_df: niche ? frequency.min_df : initial.min_df,
    sources: source === 'url' || source === 'text' ? initial.sources : frequency.sources };
}

async function loadSelection(id: string, signal?: AbortSignal) {
  const encoded = encodeURIComponent(id);
  const [selection, workspace] = await Promise.all([
    demandRequest<Selection>('selections/' + encoded, 'GET', undefined, signal),
    demandRequest<Workspace>('workspaces/' + encoded, 'GET', undefined, signal).catch(error => {
      if (error instanceof DemandError && error.code === 'DEMAND_WORKSPACE_NOT_FOUND') return undefined;
      throw error;
    }),
  ]);
  return { selection, workspace };
}

function hasConflict(error: unknown) {
  return error instanceof DemandError && ['DEMAND_REVISION_CONFLICT', 'DEMAND_SELECTION_CONFLICT'].includes(error.code);
}

export function DemandPage() {
  const [link] = useState(() => new URLSearchParams(location.search));
  const [tab, setTab] = useState<'selections' | 'prompts'>('selections');
  const tabId = useId();
  const promptsTab = useRef<HTMLDivElement>(null);
  const workspaceId = link.get('workspace');
  const snapshotId = link.get('snapshot');
  const selectionId = link.get('selection');
  const [form, setForm] = useState<Form>(initial);
  const [workspace, setWorkspace] = useState<Workspace>();
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [busy, setBusy] = useState(Boolean(workspaceId || snapshotId || selectionId));
  const [dirty, setDirty] = useState(false);
  const [error, setError] = useState<Error>();
  const [reload, setReload] = useState(0);
  const [sampleVersion, setSampleVersion] = useState(0);
  const [participationNotice, setParticipationNotice] = useState('');
  const [actionNotice, setActionNotice] = useState('');
  const [selection, setSelection] = useState<Selection>();
  const [name, setName] = useState('');
  const [autoExtract, setAutoExtract] = useState(false);
  const [catalogRevision, refreshCatalog] = useState(0);
  const [listRevision, refreshList] = useState(0);
  const [snapshotRevision, refreshSnapshots] = useState(0);
  const catalog = useResource<Catalog>(!snapshotId && (tab === 'prompts' || form.source === 'niche' || form.source === 'id')
    ? '/api/demand/catalog' : undefined, catalogRevision);
  const selectionList = useResource<{ selections: SelectionSummary[] }>(
    !snapshotId && form.source === 'niche' ? '/api/demand/selections' : undefined, listRevision);
  const linked = useResource<{ subscriptions: { id: string; name: string; enabled: boolean }[] }>(
    selection ? '/api/vacancy-match-subscriptions?selection_id=' + encodeURIComponent(selection.selection_id) : undefined,
    listRevision);
  const snapshots = useResource<{ snapshots: SnapshotSummary[] }>(
    !snapshotId && workspace ? `/api/demand/workspaces/${workspace.workspace_id}/snapshots` : undefined, snapshotRevision);
  const unsavedSelection = Boolean(selection && (dirty || name.trim() !== selection.name || autoExtract !== Boolean(selection.body.auto_extract)));
  const outdatedCalculation = Boolean(selection && workspace && workspace.body.selection?.revision !== selection.revision);
  const conflict = hasConflict(error);
  const activePrompt = catalog.value?.prompts.some(prompt => prompt.id === form.prompt_id);
  const canSaveSettings = !busy && !conflict && Boolean(name.trim()) && (!autoExtract || Boolean(activePrompt))
    && !(linked.loading && !linked.value);

  function reloadCatalog() {
    refreshCatalog(current => current + 1);
  }

  function openPrompts() {
    setTab('prompts');
    window.requestAnimationFrame(() => promptsTab.current?.focus());
  }

  function promptChanged(deleted?: number) {
    reloadCatalog();
    if (deleted === undefined) return;
    refreshList(value => value + 1);
    if (form.prompt_id === deleted) setAutoExtract(false);
    if (selection?.body.filters.prompt_id === deleted) {
      void demandRequest<Selection>('selections/' + selection.selection_id)
        .then(setSelection).catch(setError);
    }
  }

  function showSelection(result: Awaited<ReturnType<typeof loadSelection>>) {
    setSelection(result.selection);
    setName(result.selection.name);
    setAutoExtract(Boolean(result.selection.body.auto_extract));
    setForm(savedForm(result.selection.body));
    setWorkspace(result.workspace);
    setDirty(false);
  }

  useEffect(() => {
    if (!workspaceId && !snapshotId && !selectionId) return;
    const controller = new AbortController();
    setBusy(true);
    setError(undefined);
    const load = snapshotId
      ? demandRequest<Snapshot>('snapshots/' + encodeURIComponent(snapshotId), 'GET', undefined, controller.signal).then(setSnapshot)
      : selectionId ? loadSelection(selectionId, controller.signal).then(showSelection)
      : demandRequest<Workspace>('workspaces/' + encodeURIComponent(workspaceId!), 'GET', undefined, controller.signal).then(async result => {
          if (result.body.selection) {
            showSelection(await loadSelection(result.body.selection.id, controller.signal));
            return;
          }
          setWorkspace(result);
          setForm(savedForm(result.body.input));
          setDirty(false);
        });
    load.catch(next => { if (!controller.signal.aborted) setError(next); })
      .finally(() => { if (!controller.signal.aborted) setBusy(false); });
    return () => controller.abort();
  }, [workspaceId, snapshotId, selectionId, reload]);

  async function perform(action: () => Promise<void>) {
    setBusy(true);
    setError(undefined);
    setParticipationNotice('');
    setActionNotice('');
    try {
      await action();
    } catch (next) {
      setError(next instanceof Error ? next : new Error('Не удалось выполнить действие.'));
    } finally {
      setBusy(false);
    }
  }

  function update(value: Partial<Form>) {
    if (selection && value.source && value.source !== 'niche') {
      setSelection(undefined);
      setWorkspace(undefined);
      setName('');
      setAutoExtract(false);
      history.replaceState(null, '', location.pathname);
    }
    setForm(current => ({ ...current, ...value }));
    setDirty(true);
    setError(current => hasConflict(current) ? current : undefined);
    setActionNotice('');
  }

  async function calculate(target = selection) {
    const result = target
      ? await demandRequest<Workspace>(`selections/${target.selection_id}/sample`, 'POST', {
        selection_revision: target.revision, workspace_revision: workspace?.revision ?? 0,
      })
      : await demandRequest<Workspace>('workspaces/sample', 'POST', {
        ...form, workspace_id: workspace?.workspace_id, revision: workspace?.revision ?? 0,
      });
    setWorkspace(result);
    setSampleVersion(value => value + 1);
    setDirty(false);
    history.replaceState(null, '', target ? '?selection=' + target.selection_id : '?workspace=' + result.workspace_id);
  }

  async function saveSelection() {
    const { source, value, collection_run_id, ...parameters } = form;
    const result = selection
      ? await demandRequest<Selection>(`selections/${selection.selection_id}`, 'PUT', {
        ...parameters, name, auto_extract: autoExtract, revision: selection.revision,
      })
      : await demandRequest<Selection>('selections', 'POST', { ...parameters, name, auto_extract: autoExtract });
    showSelection({ selection: result, workspace: selection ? workspace : undefined });
    refreshList(current => current + 1);
    history.replaceState(null, '', '?selection=' + result.selection_id);
    return result;
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || conflict || (unsavedSelection && !canSaveSettings)) return;
    void perform(async () => {
      if (!unsavedSelection) {
        await calculate();
        return;
      }
      const saved = await saveSelection();
      try {
        await calculate(saved);
      } catch (next) {
        setActionNotice(hasConflict(next)
          ? 'Настройки сохранены. Загрузите текущие данные перед повторным расчётом.'
          : 'Настройки сохранены. Повторите расчёт кнопкой «Рассчитать выборку».');
        throw next;
      }
    });
  }

  function changeTerm(term: string, selected: boolean) {
    if (!workspace) return;
    void perform(async () => setWorkspace(await demandRequest<Workspace>(
      'workspaces/' + workspace.workspace_id + '/term', 'PUT', { term, selected, revision: workspace.revision },
    )));
  }

  function changeParticipation(keys: string[], included: boolean) {
    if (!workspace || busy || dirty) return;
    const path = 'workspaces/' + workspace.workspace_id;
    void perform(async () => {
      try {
        setWorkspace(await demandRequest<Workspace>(path + '/vacancies', 'PUT', {
          revision: workspace.revision, vacancy_keys: keys, included,
        }));
      } catch (next) {
        if (!(next instanceof DemandError) || next.code !== 'DEMAND_REVISION_CONFLICT') throw next;
        const actual = await demandRequest<Workspace>(path).catch(() => { throw next; });
        setWorkspace(actual);
        if (!selection) setForm(savedForm(actual.body.input));
        setParticipationNotice('Выборка изменилась. Загружена актуальная редакция. Проверьте выделение и подтвердите действие снова.');
      }
    });
  }

  function freeze() {
    if (!workspace) return;
    void perform(async () => {
      const result = await demandRequest<Snapshot>(
        'workspaces/' + workspace.workspace_id + '/snapshot', 'POST', { revision: workspace.revision },
      );
      setWorkspace({ ...workspace, snapshot_id: result.snapshot_id });
      refreshSnapshots(current => current + 1);
    });
  }

  function refresh() {
    if (selection) {
      void perform(async () => {
        const current = await loadSelection(selection.selection_id);
        showSelection(current);
        refreshList(value => value + 1);
        if (unsavedSelection) {
          const previous = savedForm(selection.body);
          const changes = (Object.keys(form) as (keyof Form)[]).filter(
            key => JSON.stringify(form[key]) !== JSON.stringify(previous[key]),
          );
          setForm(base => ({ ...base, ...Object.fromEntries(changes.map(key => [key, form[key]])) }));
          if (name.trim() !== selection.name) setName(name);
          if (autoExtract !== Boolean(selection.body.auto_extract)) setAutoExtract(autoExtract);
          setDirty(changes.length > 0);
          setActionNotice('Загружена актуальная редакция. Ваши правки остались в форме. Проверьте их перед сохранением.');
        }
      });
    } else if (workspace && !workspaceId) {
      void perform(async () => {
        const result = await demandRequest<Workspace>('workspaces/' + workspace.workspace_id);
        setWorkspace(result);
        setForm(savedForm(result.body.input));
        setDirty(false);
      });
    } else {
      setReload(value => value + 1);
    }
  }

  const data = snapshot?.body ?? workspace?.body;
  const extraction = !snapshot && workspace?.body.mode === 'niche' ? {
    id: workspace.workspace_id, revision: workspace.revision, promptId: workspace.body.input.filters.prompt_id,
    recalculate: () => void perform(() => calculate()),
    choosePrompt: (promptId: number) => {
      update({ prompt_id: promptId });
      document.querySelector('.demand-filters')?.scrollIntoView({ block: 'start' });
    },
    showConflict: setError,
    openPrompts,
  } : undefined;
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
    {!snapshotId && <>
      <Tabs value={tab} onChange={(_, value) => setTab(value)} aria-label="Раздел вакансий и выборок" className="demand-tabs">
        <Tab value="selections" label="Выборки" id={`${tabId}-selections`} aria-controls={`${tabId}-selections-panel`} />
        <Tab value="prompts" label="Промпты извлечения" ref={promptsTab} id={`${tabId}-prompts`} aria-controls={`${tabId}-prompts-panel`} />
      </Tabs>
      <div role="tabpanel" id={`${tabId}-prompts-panel`} aria-labelledby={`${tabId}-prompts`} hidden={tab !== 'prompts'}>
        <ExtractionPrompts catalog={catalog} reloadCatalog={reloadCatalog} onChanged={promptChanged} />
      </div>
    </>}
    <div role={snapshotId ? undefined : 'tabpanel'} id={`${tabId}-selections-panel`} aria-labelledby={snapshotId ? undefined : `${tabId}-selections`}
      hidden={!snapshotId && tab !== 'selections'}>
    {form.source === 'niche' && form.collection_run_id && <p className="notice">Выборка по карточкам <a
      href={'/vacancy-collection?run=' + form.collection_run_id}>запуска сбора</a>.</p>}
    {!snapshotId && <DemandFilters form={form} update={update} loading={busy} submit={submit}
      submitDisabled={conflict || (unsavedSelection && !canSaveSettings)} saveBeforeCalculation={unsavedSelection} catalog={catalog.value}
      catalogStatus={catalog.error && <Feedback error retry={reloadCatalog}>{catalog.error}</Feedback>}
      settings={<section className="demand-settings" aria-labelledby="demand-settings-heading">
        <h3 id="demand-settings-heading">Настройки отбора</h3>
        {!!linked.value?.subscriptions.length && <div className="demand-subscription-note">
          <p>Эту настройку используют подписки. Сохранённые критерии будут действовать при их следующих проверках.</p>
          <ul>{linked.value.subscriptions.map(item => <li key={item.id}>
            {item.name} · {item.enabled ? 'активна' : 'приостановлена'}
          </li>)}</ul>
        </div>}
        {linked.loading && !linked.value && <p role="status" className="muted">Проверяем связанные подписки…</p>}
        {linked.error && <Feedback error retry={() => refreshList(value => value + 1)}>
          Не удалось загрузить связанные подписки.
        </Feedback>}
        <div className="demand-settings-fields">
          <SelectField fullWidth label="Сохранённые настройки" value={selection?.selection_id ?? ''}
            onChange={event => {
              const target = event.target.value;
              location.assign(target ? '?selection=' + target : location.pathname);
            }}>
            <option value="">Новые настройки</option>
            {selection && !selectionList.value?.selections.some(item => item.selection_id === selection.selection_id)
              && <option value={selection.selection_id}>{selection.name}</option>}
            {selectionList.value?.selections.map(item => <option key={item.selection_id}
              value={item.selection_id}>{item.name}</option>)}
          </SelectField>
          <FormField fullWidth label="Имя настройки" value={name} slotProps={{ htmlInput: { maxLength: 100 } }}
            placeholder="Например, Backend Go" onChange={event => setName(event.target.value)} />
          <ActionButton disabled={!canSaveSettings || Boolean(selection && !unsavedSelection)}
            onClick={event => {
              if (event.currentTarget.form?.reportValidity()) void perform(async () => { await saveSelection(); });
            }}>Сохранить настройки</ActionButton>
        </div>
        <label className="checkbox"><input type="checkbox" checked={autoExtract}
          onChange={event => setAutoExtract(event.target.checked)} />Авторазбор при сборе вакансий</label>
        {autoExtract && !activePrompt && <p className="muted">Выберите действующий промпт для авторазбора.</p>}
        {selectionList.error && <Feedback error retry={() => refreshList(current => current + 1)}>{selectionList.error}</Feedback>}
      </section>} />}
    {busy && <p className="notice" role="status">Загружаем данные…</p>}
    {actionNotice && <Feedback>{actionNotice}</Feedback>}
    {error && <div className="notice error" role="alert"><p>{error.message}</p>
      {form.source === 'url' && !conflict && <button type="button" onClick={() => update({ source: 'text', value: '' })}>Вставить текст</button>}
      {(conflict || (!data && (workspaceId || snapshotId || selectionId))) && <button type="button" onClick={refresh}>Загрузить текущие данные</button>}
    </div>}
    {!snapshotId && !selection && dirty && workspace && <p className="notice" role="status">Примените изменения, чтобы обновить результаты расчёта.</p>}
    {outdatedCalculation && <p className="notice" role="status">Показан предыдущий расчёт. Пересчитайте выборку по сохранённым настройкам.</p>}
    {snapshot && <p className="muted demand-snapshot-id">Снимок {snapshot.snapshot_id} · {new Date(snapshot.created_at).toLocaleString('ru-RU')}</p>}
    {data && <DemandResults key={sampleVersion} data={data} busy={busy}
      disabled={busy || dirty || unsavedSelection || outdatedCalculation || conflict}
      participationNotice={participationNotice}
      extraction={extraction}
      changeParticipation={snapshot ? undefined : changeParticipation}
      select={snapshot ? undefined : changeTerm} />}
    {workspace && <footer className="demand-actions">
      <button type="button" className="demand-primary"
        disabled={busy || dirty || unsavedSelection || outdatedCalculation || conflict || !canFreeze || !!workspace.snapshot_id}
        onClick={freeze}>Зафиксировать спрос</button>
      {workspace.snapshot_id && <a href={'?snapshot=' + workspace.snapshot_id}>Открыть сохранённый снимок</a>}
    </footer>}
    {snapshots.error && <Feedback error retry={() => refreshSnapshots(current => current + 1)}>{snapshots.error}</Feedback>}
    {!!snapshots.value?.snapshots.length && <details>
      <summary>История снимков</summary>
      <ul>{snapshots.value.snapshots.map(item => <li key={item.snapshot_id}>
        <a href={'?snapshot=' + item.snapshot_id}>
          {new Date(item.created_at.replace(' ', 'T')).toLocaleString('ru-RU')} · редакция выборки {item.revision}
        </a>
      </li>)}</ul>
    </details>}
    </div>
  </div>;
}
