import { useEffect, useState, type MutableRefObject, type ReactNode } from 'react';
import { type NavigationGuard } from '../settings/SettingsPage';
import { DraftPanel } from './DraftPanel';
import { ExportPanel } from './ExportPanel';
import { ImportSource } from './ImportSource';
import { groupCandidates, ResumeLibrary, type Selection } from './ResumeLibrary';
import { type EditTarget } from './ResumeFields';
import { SourcePanel } from './SourcePanel';
import { ReleasePanel } from '../employer/ReleasePanel';
import { importUrl, running, useResource, type Connection, type Direction, type Draft, type Source, type Version } from './model';
import './resume.css';

type ResumeView = 'contents' | 'review' | 'export' | 'release';

function selectionFromUrl(): Selection | undefined {
  const params = new URLSearchParams(location.search);
  for (const kind of ['source', 'draft', 'version'] as const) {
    const id = params.get(kind);
    if (id) return { kind, id };
  }
  return params.has('import') ? { kind: 'new' } : undefined;
}

function viewFromUrl(): ResumeView {
  const view = new URLSearchParams(location.search).get('view');
  return view === 'review' || view === 'export' || view === 'release' ? view : 'contents';
}

export function ResumeWorkspace({ versions, versionsLoading, versionsError, revision, refresh, activated, guard, renderVersion }: {
  versions: Version[]; versionsLoading: boolean; versionsError?: string; revision: number; refresh: () => void;
  activated: boolean; guard: MutableRefObject<NavigationGuard | undefined>;
  renderVersion: (version: Version) => ReactNode;
}) {
  const [selected, setSelected] = useState(selectionFromUrl);
  const [view, setView] = useState(viewFromUrl);
  const [editTarget, setEditTarget] = useState<EditTarget>();
  const [poll, setPoll] = useState(0);
  const [dirty, setDirty] = useState(false);
  const [pending, setPending] = useState<() => void>();
  const library = useResource<{ sources: Source[] }>(importUrl, revision);
  const settings = useResource<{ workspaces: Direction[] }>('/api/settings/workspaces', revision);
  const models = useResource<{ connections: Connection[] }>('/api/connections', revision);
  const sources = library.value?.sources ?? [];
  const candidates = groupCandidates(sources, versions);
  const defaultItem = view === 'review'
    ? sources[0] && { kind: 'source' as const, id: sources[0].artifact_id }
    : (versions[0] && { kind: 'version' as const, id: versions[0].version_id })
      || (sources[0] && { kind: 'source' as const, id: sources[0].artifact_id });
  const selection: Selection = selected ?? defaultItem ?? { kind: 'new' };
  const version = selection.kind === 'version' ? versions.find(item => item.version_id === selection.id) : undefined;
  const draftPath = selection.kind === 'draft' || selection.kind === 'version' ? `${importUrl}/drafts/${selection.id}` : undefined;
  const draft = useResource<Draft>(draftPath, poll, selection.kind === 'version');
  const sourceId = selection.kind === 'source' ? selection.id : draft.value?.source_artifact_id;
  const source = useResource<Source>(sourceId ? `${importUrl}/${sourceId}` : undefined, poll);
  const active = [...(source.value?.operations ?? []), ...(draft.value?.operations ?? [])].some(operation => running(operation.status));
  const changed = () => setPoll(value => value + 1);
  const directions = settings.value?.workspaces ?? [];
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
      setSelected(selectionFromUrl());
      setView(viewFromUrl());
      setEditTarget(undefined);
    };
    window.addEventListener('popstate', restore);
    return () => window.removeEventListener('popstate', restore);
  }, []);

  function apply(value: Selection, nextView: ResumeView = 'contents', target?: EditTarget) {
    setSelected(value);
    setView(nextView);
    setEditTarget(target);
    setDirty(false);
    const params = new URLSearchParams(value.kind === 'new' ? { import: 'new' } : { [value.kind]: value.id });
    if (nextView !== 'contents') params.set('view', nextView);
    history.replaceState(null, '', '/?' + params);
  }

  function choose(value: Selection, nextView: ResumeView = 'contents', target?: EditTarget) {
    if (dirty) setPending(() => () => apply(value, nextView, target));
    else apply(value, nextView, target);
  }

  function imported(value: Source) {
    apply({ kind: 'source', id: value.artifact_id });
    refresh();
  }

  function accepted(id: string) {
    apply({ kind: 'version', id }, 'review');
    changed();
    refresh();
  }

  const loadError = library.error || versionsError || source.error || draft.error;
  const versionId = draft.value?.accepted?.version_id ?? version?.version_id;
  const documentLoaded = Boolean(draft.value || version);
  const views: { key: ResumeView; label: string; available: boolean }[] = [
    { key: 'contents', label: 'Сведения', available: true },
    { key: 'review', label: 'Входная проверка', available: Boolean(draft.value) },
    { key: 'export', label: 'Экспорт', available: Boolean(versionId) },
    { key: 'release', label: 'Отклики и публикация', available: Boolean(versionId) },
  ];
  const currentView = views.some(item => item.key === view && item.available) ? view : 'contents';
  const resolvingDefault = !selected && (library.loading || (view !== 'review' && versionsLoading));

  return <section className="resume-workspace" aria-labelledby="resume-title">
    <div className="heading">
      <h1 id="resume-title">Резюме</h1>
      <div className="resume-actions">
        <button type="button" onClick={() => { refresh(); changed(); }}>Обновить</button>
        {selection.kind !== 'new' && <button type="button" className="resume-primary" onClick={() => choose({ kind: 'new' })}>Импорт резюме</button>}
      </div>
    </div>
    {pending && <div className="notice" role="alert">
      <p>Есть несохранённые изменения.</p>
      <div className="resume-actions">
        <button type="button" onClick={() => { setDirty(false); setPending(undefined); pending(); }}>Перейти без сохранения</button>
        <button type="button" onClick={() => setPending(undefined)}>Остаться здесь</button>
      </div>
    </div>}
    {!activated && <p className="notice" role="status">Импорт доступен после проверки переноса данных.</p>}
    {loadError && <div className="notice error" role="alert">
      <p>{loadError}</p><button type="button" onClick={() => { refresh(); changed(); }}>Повторить загрузку</button>
    </div>}
    <div className="resume-grid">
      <ResumeLibrary candidates={candidates} selection={selection} choose={choose} sourceId={sourceId} />
      <div className="resume-main">
        {resolvingDefault && <p className="notice" role="status">Загружаем библиотеку…</p>}
        {!resolvingDefault && selection.kind === 'new' && <ImportSource candidates={candidates} imported={imported} activated={activated} onDirty={setDirty} />}
        {selection.kind === 'source' && (source.value ? <>
          {(settings.error || models.error) && <p className="notice error" role="alert">{settings.error ?? models.error}</p>}
          <SourcePanel key={sourceId} source={source.value} directions={directions} connections={connections} revision={poll}
            changed={changed} openDraft={id => choose({ kind: 'draft', id }, 'review')} imported={imported} activated={activated} onDirty={setDirty} />
        </> : source.loading && <p className="notice" role="status">Загружаем источник…</p>)}
        {draftPath && !documentLoaded && ((draft.loading || versionsLoading)
          ? <p className="notice" role="status">Загружаем редакцию…</p>
          : !loadError && <p className="notice" role="status">Версия резюме не найдена.</p>)}
        {documentLoaded && <>
          <nav className="resume-views" aria-label="Разделы резюме">
            {views.filter(item => item.available).map(item => <button type="button" key={item.key}
              aria-current={item.key === currentView ? 'page' : undefined}
              onClick={() => { if (item.key !== currentView) choose(selection, item.key); }}>{item.label}</button>)}
          </nav>
          {(currentView === 'contents' || currentView === 'review') && (draft.value
            ? <DraftPanel key={`${draft.value.draft_id}-${currentView}`} draft={draft.value} view={currentView}
              source={source.value} connections={connections} revision={poll} changed={changed} editTarget={editTarget}
              next={id => apply({ kind: 'draft', id }, 'review')} accepted={accepted}
              openView={(nextView, target) => choose(selection, nextView, target)}
              cancelTargetEdit={() => apply(selection, 'review')}
              sourceBack={() => { if (sourceId) choose({ kind: 'source', id: sourceId }); }} onDirty={setDirty} />
            : draft.loading ? <p className="notice" role="status">Загружаем редакцию…</p> : version && renderVersion(version))}
          {currentView === 'export' && versionId && <section className="resume-panel">
            <h2>Экспорт резюме</h2><ExportPanel key={versionId} versionId={versionId} />
          </section>}
          {currentView === 'release' && versionId &&
            <ReleasePanel key={versionId} versionId={versionId} onDirty={setDirty} />}
        </>}
      </div>
    </div>
  </section>;
}
