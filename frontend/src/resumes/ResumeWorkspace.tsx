import { useEffect, useRef, useState, type MutableRefObject, type ReactNode } from 'react';
import { ActionButton, Feedback, WorkspaceDialog } from '../ui/controls';
import { type NavigationGuard } from '../settings/SettingsPage';
import { DraftPanel } from './DraftPanel';
import { ExportPanel } from './ExportPanel';
import { ImportSource } from './ImportSource';
import { candidateOptions, ResumeHistory, ResumeLibrary, VersionOrigin, workspaceUrl,
  type Candidate, type LifecycleTarget, type Selection, type VersionSummary } from './ResumeLibrary';
import { type EditTarget } from './ResumeFields';
import { SourcePanel } from './SourcePanel';
import { ReleasePanel } from '../employer/ReleasePanel';
import { api, importUrl, ResumeRequestError, running, useResource, type Connection, type Direction,
  type Draft, type Source, type Version } from './model';
import './resume.css';

type ResumeView = 'contents' | 'versions' | 'review' | 'export' | 'release';
type Lifecycle = { target: LifecycleTarget; action: 'archive' | 'delete' };

function selectionFromUrl(): Selection | undefined {
  const params = new URLSearchParams(location.search);
  for (const kind of ['source', 'draft', 'version'] as const) {
    const id = params.get(kind);
    if (id) return { kind, id };
  }
  return params.has('import') || params.get('view') === 'review' ? { kind: 'new' } : undefined;
}

function viewFromUrl(): ResumeView {
  const view = new URLSearchParams(location.search).get('view');
  return view === 'review' || view === 'export' || view === 'release' || view === 'versions' ? view : 'contents';
}

function LifecyclePrompt({ request, busy, error, conflict, cancel, submit }: {
  request: Lifecycle; busy: boolean; error: string; conflict: boolean; cancel: () => void;
  submit: (request: Lifecycle) => void;
}) {
  const { action, target } = request;
  const remove = action === 'delete';
  const label = remove ? 'Удалить окончательно' : target.archived ? 'Восстановить' : 'Архивировать';
  return <div className="resume-work">
    <p>{target.scope === 'resumes' ? 'Резюме' : 'Версия'} «{target.title}».</p>
    {remove ? <p>Документ будет удалён из локального хранилища. Связанные записи защищены от удаления.</p>
      : target.archived ? <p>Запись снова появится среди активных.</p>
        : <p>Запись переместится в архив. Сохранённые материалы по-прежнему будут доступны по своим ссылкам.</p>}
    {error && <Feedback error>{error}</Feedback>}
    <div className="resume-actions">
      <ActionButton onClick={cancel} disabled={busy}>Отмена</ActionButton>
      {conflict && !target.archived
        ? <ActionButton variant="contained" onClick={() => submit({ target, action: 'archive' })} disabled={busy}>Архивировать</ActionButton>
        : !conflict && <ActionButton variant="contained" color={remove ? 'error' : 'primary'}
          onClick={() => submit(request)} disabled={busy}>{busy ? 'Сохраняем…' : label}</ActionButton>}
    </div>
  </div>;
}

export function ResumeWorkspace({ revision, refresh, activated, guard, renderVersion }: {
  revision: number; refresh: () => void; activated: boolean; guard: MutableRefObject<NavigationGuard | undefined>;
  renderVersion: (version: Version) => ReactNode;
}) {
  const [selected, setSelected] = useState(selectionFromUrl);
  const [view, setView] = useState(viewFromUrl);
  const [archived, setArchived] = useState(false);
  const [editTarget, setEditTarget] = useState<EditTarget>();
  const [poll, setPoll] = useState(0);
  const [dirty, setDirty] = useState(false);
  const [pending, setPending] = useState<() => void>();
  const [command, setCommand] = useState<Lifecycle>();
  const [commandError, setCommandError] = useState('');
  const [conflict, setConflict] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const opener = useRef<HTMLElement>();
  const heading = useRef<HTMLHeadingElement>(null);
  const dialogOpen = Boolean(selected || command || pending);

  useEffect(() => {
    if (dialogOpen || !opener.current) return;
    const previous = opener.current;
    const replacement = previous.id ? document.getElementById(previous.id) : null;
    const destination = previous.isConnected ? previous : replacement ?? heading.current;
    destination?.focus({ preventScroll: true });
    opener.current = undefined;
  }, [dialogOpen]);
  const versionId = selected?.kind === 'version' ? selected.id : undefined;
  const importsOpen = Boolean(selected && selected.kind !== 'version');
  const sources = useResource<{ sources: Source[] }>(selected?.kind === 'new' ? importUrl : undefined, revision);
  const candidates = useResource<{ items: Candidate[] }>(selected?.kind === 'new' ? workspaceUrl + '/candidates' : undefined, revision);
  const settings = useResource<{ workspaces: Direction[] }>(importsOpen ? '/api/settings/workspaces' : undefined, revision);
  const models = useResource<{ connections: Connection[] }>(selected ? '/api/connections' : undefined, revision);
  const summaries = useResource<VersionSummary>(versionId ? `${workspaceUrl}/versions/${versionId}` : undefined, revision);
  const version = useResource<Version>(versionId && view === 'contents' ? `/api/versions/${versionId}` : undefined, revision);
  const draftId = selected?.kind === 'draft' ? selected.id : versionId;
  const draftPath = draftId ? `${importUrl}/drafts/${draftId}` : undefined;
  const draft = useResource<Draft>(draftPath, poll, Boolean(versionId));
  const sourceId = selected?.kind === 'source' ? selected.id : draft.value?.source_artifact_id;
  const source = useResource<Source>(sourceId ? `${importUrl}/${sourceId}` : undefined, poll);
  const summary = summaries.value;
  const active = [...(source.value?.operations ?? []), ...(draft.value?.operations ?? [])].some(operation => running(operation.status));
  const changed = () => setPoll(value => value + 1);
  const reload = () => { refresh(); changed(); };
  const connections = models.value?.connections ?? [];

  useEffect(() => {
    if (!active) return;
    const timer = window.setInterval(() => setPoll(value => value + 1), 1600);
    return () => window.clearInterval(timer);
  }, [active]);

  useEffect(() => {
    if (!dirty) return;
    guard.current = change => setPending(() => change);
    const unload = (event: BeforeUnloadEvent) => { event.preventDefault(); };
    window.addEventListener('beforeunload', unload);
    return () => { guard.current = undefined; window.removeEventListener('beforeunload', unload); };
  }, [dirty, guard]);

  useEffect(() => {
    const restore = () => {
      if (location.pathname !== '/') return;
      const restoreSelection = () => {
        setSelected(selectionFromUrl());
        setView(viewFromUrl());
        setEditTarget(undefined);
        setDirty(false);
      };
      if (guard.current) guard.current(restoreSelection);
      else restoreSelection();
    };
    window.addEventListener('popstate', restore);
    return () => window.removeEventListener('popstate', restore);
  }, [guard]);

  function apply(value?: Selection, nextView: ResumeView = 'contents', target?: EditTarget) {
    setSelected(value);
    setView(nextView);
    setEditTarget(target);
    setDirty(false);
    const params = new URLSearchParams();
    if (value?.kind === 'new') params.set('import', 'new');
    else if (value) params.set(value.kind, value.id);
    else params.set('source', '');
    if (nextView !== 'contents') params.set('view', nextView);
    history.replaceState(null, '', value ? '/?' + params : '/?source');
  }

  function rememberOpener() {
    if (!dialogOpen && document.activeElement instanceof HTMLElement) opener.current = document.activeElement;
  }

  function choose(value?: Selection, nextView: ResumeView = 'contents', target?: EditTarget) {
    if (value) rememberOpener();
    if (dirty) setPending(() => () => apply(value, nextView, target));
    else apply(value, nextView, target);
  }

  const open = (id: string) => choose({ kind: 'version', id });
  function imported(value: Source) {
    apply({ kind: 'source', id: value.artifact_id });
    reload();
  }

  function accepted(id: string) {
    apply({ kind: 'version', id }, 'review');
    reload();
  }

  function startCommand(target: LifecycleTarget, action: Lifecycle['action']) {
    rememberOpener();
    setConflict(false);
    setCommandError('');
    setCommand({ target, action });
  }

  async function submit(request: Lifecycle) {
    const { target, action } = request;
    setBusy(true);
    setCommandError('');
    setConflict(false);
    try {
      await api(`${workspaceUrl}/${target.scope}/${target.id}${action === 'archive' ? '/archive' : ''}`, {
        method: action === 'archive' ? 'PUT' : 'DELETE',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(action === 'archive' ? { archived: !target.archived } : { confirmed: true }),
      });
      setNotice(action === 'delete' ? 'Запись удалена.' : target.archived ? 'Запись восстановлена.' : 'Запись в архиве.');
      setCommand(undefined);
      if (action === 'delete' && versionId === target.id) {
        if (summary) {
          const query = new URLSearchParams({ kind: summary.kind, key: summary.target_key });
          const historyPage = await api<{ items: VersionSummary[] }>(`${workspaceUrl}/resumes/${summary.root_id}/history?${query}`).catch(() => undefined);
          const nextVersion = historyPage?.items[0]?.version_id;
          if (nextVersion) apply({ kind: 'version', id: nextVersion }, 'versions');
          else apply();
        } else apply();
      }
      reload();
    } catch (failure) {
      setConflict(failure instanceof ResumeRequestError && failure.code === 'RESUME_DELETE_BLOCKED');
      setCommandError((failure as Error).message);
      setCommand(request);
    } finally {
      setBusy(false);
    }
  }

  function close() {
    if (busy) return;
    if (command) setCommand(undefined);
    else if (pending) setPending(undefined);
    else choose();
  }

  function actions(item: VersionSummary) {
    const target = { scope: 'versions' as const, id: item.version_id,
      title: `${item.target_label} · ${new Date(item.accepted_at).toLocaleString('ru-RU')}`, archived: item.individually_archived };
    return <>
      {(summary?.root_archived || item.root_archived)
        ? <ActionButton size="small" onClick={() => startCommand({
          id: item.root_id, title: summary?.title ?? item.title, scope: 'resumes', archived: true,
        }, 'archive')}>Восстановить исходное резюме</ActionButton>
        : <ActionButton size="small" onClick={() => startCommand(target, 'archive')}>
          {target.archived ? 'Восстановить версию' : 'Архивировать версию'}
        </ActionButton>}
      <ActionButton size="small" onClick={() => startCommand(target, 'delete')}>Удалить версию</ActionButton>
    </>;
  }

  const loadError = (importsOpen && (sources.error || settings.error)) || summaries.error || version.error || source.error || draft.error;
  const views: { key: ResumeView; label: string; available: boolean }[] = [
    { key: 'contents', label: 'Документ', available: Boolean(draft.value || versionId) },
    { key: 'versions', label: 'Версии', available: Boolean(versionId) },
    { key: 'review', label: 'Входная проверка', available: Boolean(draft.value) },
    { key: 'export', label: 'Экспорт', available: Boolean(versionId) },
    { key: 'release', label: 'Отклики и публикация', available: Boolean(versionId) },
  ];
  const title = command ? command.action === 'delete' ? 'Удалить запись?' : command.target.archived ? 'Восстановить запись?' : 'Архивировать запись?'
    : pending ? 'Закрыть без сохранения?' : versionId ? summary?.title ?? 'Резюме' : 'Импорт резюме';
  const showViews = !command && !pending && (Boolean(versionId) || selected?.kind === 'draft');
  const importCandidates = candidateOptions(sources.value?.sources ?? [], candidates.value?.items ?? []);

  return <section className="resume-workspace" aria-labelledby="resume-title">
    <div className="heading"><h1 id="resume-title" ref={heading} tabIndex={-1}>Резюме</h1>
      <div className="resume-actions">
        <ActionButton onClick={reload}>Обновить</ActionButton>
        <ActionButton variant="contained" onClick={() => choose({ kind: 'new' })}>Импорт резюме</ActionButton>
      </div>
    </div>
    {!activated && <p className="notice" role="status">Импорт доступен после проверки переноса данных.</p>}
    {notice && <Feedback>{notice}</Feedback>}
    <ResumeLibrary revision={revision} retry={reload} archived={archived} showArchive={setArchived} open={open}
      lifecycle={startCommand} startImport={() => choose({ kind: 'new' })} />
    {dialogOpen && <WorkspaceDialog title={title} onClose={close}
      navigation={showViews && <nav className="resume-views" aria-label="Разделы резюме">
        {views.filter(item => item.available).map(item => <button type="button" key={item.key}
          aria-current={item.key === view ? 'page' : undefined}
          onClick={() => { if (item.key !== view) choose(selected, item.key); }}>{item.label}</button>)}
      </nav>}>
      {pending && <div className="resume-work">
        <p>Есть несохранённые изменения.</p>
        <div className="resume-actions">
          <ActionButton autoFocus onClick={() => setPending(undefined)}>Остаться здесь</ActionButton>
          <ActionButton onClick={() => { setDirty(false); setPending(undefined); pending(); }}>Перейти без сохранения</ActionButton>
        </div>
      </div>}
      {command && !pending && <LifecyclePrompt request={command} busy={busy} error={commandError} conflict={conflict}
        cancel={() => setCommand(undefined)} submit={submit} />}
      <div className="resume-workspace resume-modal-work" hidden={Boolean(command || pending)}>
        {loadError && <Feedback error retry={reload}>{loadError}</Feedback>}
        {selected?.kind === 'new' && <>
          <ImportSource candidates={importCandidates} imported={imported} activated={activated} onDirty={setDirty} />
          {Boolean(sources.value?.sources.length) && <details className="resume-outline">
            <summary>Загруженные материалы</summary>
            <ul className="resume-version-list">{sources.value?.sources.map(item => <li key={item.artifact_id}>
              <button className="resume-title-button" type="button" onClick={() => choose({ kind: 'source', id: item.artifact_id })}>
                {item.provenance.candidate_label} · {item.original_name}
              </button>
            </li>)}</ul>
          </details>}
        </>}
        {selected?.kind === 'source' && (source.value ? <>
          {models.error && <Feedback error retry={reload}>{models.error}</Feedback>}
          <SourcePanel key={sourceId} source={source.value} directions={settings.value?.workspaces ?? []}
            connections={connections} revision={poll} changed={changed}
            openDraft={id => choose({ kind: 'draft', id }, 'review')} imported={imported} activated={activated} onDirty={setDirty} />
        </> : source.loading && <Feedback>Загружаем исходный материал…</Feedback>)}
        {((selected?.kind === 'draft' && draft.loading) || (versionId && summaries.loading && !summary))
          && !loadError && <Feedback>Загружаем редакцию…</Feedback>}
        {summary && view === 'versions' && <ResumeHistory key={summary.root_id} rootId={summary.root_id}
          archived={archived || Boolean(summary.root_archived)} revision={revision} retry={reload} open={open} actions={actions} />}
        {summary && view === 'contents' && <div className="resume-work">
          <div className="resume-version-summary">
            <div className="resume-panel-heading"><strong>{summary.target_label}</strong>
              {summary.archived && <span>В архиве</span>}</div>
            <VersionOrigin version={summary} open={open} />
            <div className="resume-actions">
              {actions(summary)}
              {!summary.archived && draft.value?.accepted && <a href={`/adaptation?source=${versionId}`}>Адаптировать эту версию</a>}
              {draft.value && <ActionButton size="small" onClick={() => choose({ kind: 'draft', id: summary.version_id })}>
                Уточнить исходник
              </ActionButton>}
            </div>
          </div>
          {version.value ? renderVersion(version.value) : version.loading && <Feedback>Загружаем документ…</Feedback>}
        </div>}
        {draft.value && (view === 'review' || !versionId && selected?.kind === 'draft' && view === 'contents') &&
          <DraftPanel key={`${draft.value.draft_id}-${view}`} draft={draft.value} view={view}
            source={source.value} connections={connections} revision={poll} changed={changed} editTarget={editTarget}
            next={id => apply({ kind: 'draft', id }, 'review')} accepted={accepted}
            openView={(nextView, target) => choose({ kind: 'draft', id: draft.value!.draft_id }, nextView, target)}
            cancelTargetEdit={() => apply(selected, 'review')} adaptable={summary?.archived === false}
            sourceBack={() => { if (sourceId) choose({ kind: 'source', id: sourceId }); }} onDirty={setDirty} />}
        {summary && view === 'export' && <ExportPanel key={versionId} versionId={summary.version_id} />}
        {summary && view === 'release' && <ReleasePanel key={versionId} versionId={summary.version_id} onDirty={setDirty} />}
      </div>
    </WorkspaceDialog>}
  </section>;
}
