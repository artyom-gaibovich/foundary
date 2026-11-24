import { useId, useState } from 'react';
import { type Source, type Version, versionName } from './model';

export type Selection = { kind: 'new' } | { kind: 'source' | 'draft' | 'version'; id: string };

export type Candidate = { id: string; label: string; sources: Source[]; versions: Version[] };

export function groupCandidates(sources: Source[], versions: Version[]) {
  const candidates = new Map<string, Candidate>();
  for (const source of sources) {
    const meta = source.provenance;
    const candidate = candidates.get(meta.candidate_id) ?? { id: meta.candidate_id, label: meta.candidate_label, sources: [], versions: [] };
    candidate.sources.push(source);
    candidates.set(candidate.id, candidate);
  }
  for (const version of versions) {
    const candidate = candidates.get(version.candidate_id) ?? { id: version.candidate_id, label: versionName(version), sources: [], versions: [] };
    candidate.versions.push(version);
    candidates.set(candidate.id, candidate);
  }
  return [...candidates.values()];
}

const formatDate = (date: string) => new Date(date).toLocaleDateString('ru-RU');

export function ResumeLibrary({ candidates, selection, choose, sourceId }: {
  candidates: Candidate[]; selection: Selection; choose: (selection: Selection) => void; sourceId?: string | null;
}) {
  const [search, setSearch] = useState('');
  const [expanded, setExpanded] = useState(false);
  const listId = useId();
  const lower = search.trim().toLocaleLowerCase('ru-RU');
  const visible = candidates.filter(candidate => !lower || candidate.label.toLocaleLowerCase('ru-RU').includes(lower));
  function select(item: Selection) {
    choose(item);
    setExpanded(false);
  }
  return <nav className="resume-library" aria-label="Библиотека кандидатов">
    <h2>Библиотека</h2>
    <button className="resume-library-toggle" type="button" aria-controls={listId} aria-expanded={expanded}
      onClick={() => setExpanded(!expanded)}>{expanded ? 'Свернуть библиотеку' : 'Открыть библиотеку кандидатов'}</button>
    <div id={listId} className="resume-library-body" data-expanded={expanded}>
    {candidates.length > 0 && <label className="resume-control">Поиск по имени
      <input type="search" value={search} onChange={event => setSearch(event.target.value)} />
    </label>}
    {visible.length === 0 && <p className="muted">{candidates.length ? 'Кандидаты не найдены.' : 'Библиотека пока пуста.'}</p>}
    <div className="resume-library-list">
    {visible.map(candidate => <section key={candidate.id} className="resume-library-group">
      <h3>{candidate.label}</h3>
      {candidate.versions.map(version => <button key={version.version_id} type="button"
        aria-current={selection.kind === 'version' && version.version_id === selection.id ? 'true' : undefined}
        onClick={() => select({ kind: 'version', id: version.version_id })}>
        <strong>{candidate.sources.find(source => source.provenance.resume_id === version.resume_id)?.provenance.target || 'Принятая версия'}</strong>
        <span>Принято <time dateTime={version.accepted_at}>{formatDate(version.accepted_at)}</time></span>
      </button>)}
      {candidate.sources.map(source => <button key={source.artifact_id} type="button"
        aria-current={sourceId === source.artifact_id && selection.kind !== 'version' ? 'true' : undefined}
        onClick={() => select({ kind: 'source', id: source.artifact_id })}>
        <strong>{source.original_name}</strong>
        <span>{source.status === 'error' ? 'Ошибка извлечения' : 'Исходный материал'} · <time dateTime={source.created_at}>{formatDate(source.created_at)}</time></span>
      </button>)}
    </section>)}
    </div></div>
  </nav>;
}
