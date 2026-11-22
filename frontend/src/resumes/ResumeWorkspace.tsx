import { useEffect, useState, type MutableRefObject, type ReactNode } from 'react';
import { type NavigationGuard } from '../settings/SettingsPage';
import { DraftPanel } from './DraftPanel';
import { ImportSource } from './ImportSource';
import { groupCandidates, ResumeLibrary, type Selection } from './ResumeLibrary';
import { SourcePanel } from './SourcePanel';
import { importUrl, running, useResource, type Connection, type Direction, type Draft, type Source, type Version } from './model';
import './resume.css';

function selectionFromUrl(): Selection | undefined {
  const params = new URLSearchParams(location.search);
  for (const kind of ['source', 'draft', 'version'] as const) {
    const id = params.get(kind);
    if (id) return { kind, id };
  }
  return params.has('import') ? { kind: 'new' } : undefined;
}

export function ResumeWorkspace({ versions, versionsLoading, versionsError, revision, refresh, activated, guard, renderVersion }: {
  versions: Version[]; versionsLoading: boolean; versionsError?: string; revision: number; refresh: () => void;
  activated: boolean; guard: MutableRefObject<NavigationGuard | undefined>;
  renderVersion: (version: Version) => ReactNode;
}) {
  const [selected, setSelected] = useState(selectionFromUrl);
  const [poll, setPoll] = useState(0);
  const [dirty, setDirty] = useState(false);
  const [pending, setPending] = useState<() => void>();
  const library = useResource<{ sources: Source[] }>(importUrl, revision);
  const settings = useResource<{ workspaces: Direction[] }>('/api/settings/workspaces', revision);
  const models = useResource<{ connections: Connection[] }>('/api/connections', revision);
  const sources = library.value?.sources ?? [];
  const candidates = groupCandidates(sources, versions);
  const selection: Selection = selected ?? (versions[0] ? { kind: 'version', id: versions[0].version_id }
    : sources[0] ? { kind: 'source', id: sources[0].artifact_id } : { kind: 'new' });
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
    const restore = () => setSelected(selectionFromUrl());
    window.addEventListener('popstate', restore);
    return () => window.removeEventListener('popstate', restore);
  }, []);

  function apply(value: Selection) {
    setSelected(value);
    setDirty(false);
    const params = new URLSearchParams(value.kind === 'new' ? { import: 'new' } : { [value.kind]: value.id });
    history.replaceState(null, '', '/?' + params);
  }

  function choose(value: Selection) {
    if (dirty) setPending(() => () => apply(value));
    else apply(value);
  }

  function imported(value: Source) {
    apply({ kind: 'source', id: value.artifact_id });
    refresh();
  }

  function accepted(id: string) {
    apply({ kind: 'version', id });
    changed();
    refresh();
  }

  const loadError = library.error || versionsError || source.error || draft.error;

  return <section className="resume-workspace" aria-labelledby="resume-title">
    <div className="heading">
      <div><h1 id="resume-title">Резюме</h1><p>Кандидаты, исходные материалы и принятые версии.</p></div>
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
        {selection.kind === 'new' && <ImportSource candidates={candidates} imported={imported} activated={activated} onDirty={setDirty} />}
        {selection.kind === 'source' && (source.value ? <>
          {(settings.error || models.error) && <p className="notice error" role="alert">{settings.error ?? models.error}</p>}
          <SourcePanel key={sourceId} source={source.value} directions={directions} connections={connections} revision={poll}
            changed={changed} openDraft={id => choose({ kind: 'draft', id })} imported={imported} activated={activated} onDirty={setDirty} />
        </> : source.loading && <p className="notice" role="status">Загружаем источник…</p>)}
        {draftPath && (draft.value ? <DraftPanel key={draft.value.draft_id} draft={draft.value}
          source={source.value} connections={connections} revision={poll} changed={changed}
          next={id => apply({ kind: 'draft', id })} accepted={accepted}
          sourceBack={() => { if (sourceId) choose({ kind: 'source', id: sourceId }); }} onDirty={setDirty} />
          : (draft.loading || versionsLoading) ? <p className="notice" role="status">Загружаем редакцию…</p>
            : version ? renderVersion(version) : !loadError && <p className="notice" role="status">Версия резюме не найдена.</p>)}
      </div>
    </div>
  </section>;
}
