import { useEffect, useState, type ReactNode } from 'react';
import { ActionButton, Feedback, FormField, SelectField } from '../ui/controls';
import { useResource, type Source } from './model';

export const workspaceUrl = '/api/resume-workspace';
export type Selection = { kind: 'new' } | { kind: 'source' | 'draft' | 'version'; id: string };
export type Candidate = { id: string; label: string };
export type LifecycleTarget = { id: string; title: string; archived: boolean; scope: 'resumes' | 'versions' };
type Kind = 'source' | 'niche' | 'point' | 'unknown';
export type Page<T> = { items: T[]; total: number; page: number; size: number };
type Links = ('root' | 'input' | 'target')[];
export type VersionSummary = {
  root_id: string; version_id: string; title: string; kind: Kind; target_key: string; target_label: string;
  accepted_at: string; archived: boolean; individually_archived: boolean; root_archived?: boolean;
  input_version_id?: string; input_title?: string; input_accepted_at?: string; input_target_label?: string; missing_links: Links;
};
type LibraryRow = {
  root_id: string; version_id: string; title: string; direction: string; updated_at: string;
  version_count: number; target_count: number; archived_count: number; root_archived: boolean; missing_links: Links;
};
type LibraryPage = Page<LibraryRow> & { directions: { direction_id: string; direction: string }[] };
type Group = {
  kind: Kind; target_key: string; target_label: string; version_id: string; active_version_id?: string;
  accepted_at: string; version_count: number; archived_count: number;
};

const kindLabels = { source: 'Исходник', niche: 'Нишевая', point: 'Точечная', unknown: 'Цель не определена' };
const date = (value: string) => new Date(value).toLocaleDateString('ru-RU');
const dateTime = (value: string) => new Date(value).toLocaleString('ru-RU', { dateStyle: 'short', timeStyle: 'short' });

export function candidateOptions(sources: Source[], known: Candidate[]) {
  const candidates = new Map(known.map(item => [item.id, item]));
  for (const { provenance } of sources) candidates.set(provenance.candidate_id, {
    id: provenance.candidate_id, label: provenance.candidate_label,
  });
  return [...candidates.values()].sort((a, b) => a.label.localeCompare(b.label, 'ru'));
}

export function Pagination({ result, select }: {
  result: Page<unknown>; select: (value: number) => void;
}) {
  const last = Math.max(1, Math.ceil(result.total / result.size));
  if (last === 1) return null;
  return <nav className="resume-pagination" aria-label="Страницы результатов">
    <ActionButton size="small" disabled={result.page <= 1} onClick={() => select(result.page - 1)}>Назад</ActionButton>
    <span>Страница {result.page} из {last}</span>
    <ActionButton size="small" disabled={result.page >= last} onClick={() => select(result.page + 1)}>Далее</ActionButton>
  </nav>;
}

export function ResumeLibrary({ revision, retry, archived, showArchive, open, lifecycle, startImport }: {
  revision: number; retry: () => void; archived: boolean; showArchive: (archived: boolean) => void;
  open: (versionId: string) => void; lifecycle: (target: LifecycleTarget, action: 'archive' | 'delete') => void;
  startImport: () => void;
}) {
  const [search, setSearch] = useState('');
  const [term, setTerm] = useState('');
  const [direction, setDirection] = useState('');
  const [kind, setKind] = useState('');
  const [oldest, setOldest] = useState(false);
  const [page, setPage] = useState(1);
  const params = new URLSearchParams({ search: term, archived: String(archived), oldest_first: String(oldest), page: String(page) });
  if (direction) params.set('direction', direction);
  if (kind) params.set('kind', kind);
  const result = useResource<LibraryPage>(workspaceUrl + '?' + params, revision);
  const [directions, setDirections] = useState<LibraryPage['directions']>([]);
  useEffect(() => {
    const timer = window.setTimeout(() => { setTerm(search); setPage(1); }, 180);
    return () => window.clearTimeout(timer);
  }, [search]);
  useEffect(() => {
    if (!result.value) return;
    setDirections(result.value.directions);
    if (result.value.page !== page) setPage(result.value.page);
  }, [result.value, page]);

  function reset() {
    setSearch(''); setTerm(''); setDirection(''); setKind(''); setPage(1);
  }

  return <>
    <div className="resume-table-filters">
      <FormField label="Поиск по резюме и целям" type="search" value={search}
        slotProps={{ htmlInput: { maxLength: 200 } }} onChange={event => setSearch(event.target.value)} />
      <SelectField label="Направление" value={direction} onChange={event => { setDirection(event.target.value); setPage(1); }}>
        <option value="">Все направления</option>
        {directions.map(item => <option key={item.direction_id} value={item.direction_id}>{item.direction}</option>)}
      </SelectField>
      <SelectField label="Тип адаптации" value={kind} onChange={event => { setKind(event.target.value); setPage(1); }}>
        <option value="">Все типы</option>
        <option value="niche">Нишевая</option>
        <option value="point">Точечная</option>
      </SelectField>
      <SelectField label="Состояние" value={archived ? 'archive' : 'active'}
        onChange={event => { showArchive(event.target.value === 'archive'); setPage(1); }}>
        <option value="active">Активные</option><option value="archive">Архив</option>
      </SelectField>
    </div>
    {result.loading && !result.value && <Feedback>Загружаем резюме…</Feedback>}
    {result.error && <Feedback error retry={retry}>{result.error}</Feedback>}
    {result.value?.items.length === 0 && <div className="resume-empty">
      <p>{term || direction || kind ? 'По этим условиям резюме не найдены.'
        : archived ? 'В архиве пока нет резюме или версий.' : 'В активном списке пока нет принятых резюме.'}</p>
      {(term || direction || kind) && <ActionButton onClick={reset}>Сбросить фильтры</ActionButton>}
      {!archived && !term && !direction && !kind && <ActionButton onClick={startImport}>Импорт резюме</ActionButton>}
    </div>}
    {Boolean(result.value?.items.length) && <div className="resume-table-wrap">
      <table className="resume-table" aria-label={archived ? 'Архив резюме' : 'Активные резюме'}>
        <thead><tr><th scope="col">Резюме</th><th className="resume-secondary" scope="col">Направление</th>
          <th scope="col" className="resume-secondary">Версии / цели</th>
          <th scope="col" aria-sort={oldest ? 'ascending' : 'descending'}>
            <button type="button" onClick={() => { setOldest(!oldest); setPage(1); }}>
              Изменено <span aria-hidden="true">{oldest ? '↑' : '↓'}</span>
            </button>
          </th><th scope="col">Действия</th></tr></thead>
        <tbody>{result.value?.items.map(row => {
          const target = { id: row.root_id, title: row.title, archived: row.root_archived, scope: 'resumes' as const };
          return <tr key={row.root_id}>
            <th scope="row"><button id={`resume-open-${row.root_id}`} className="resume-title-button" type="button" onClick={() => open(row.version_id)}>{row.title}</button>
              {row.missing_links.includes('root') && <small>Исходное резюме не установлено</small>}
              {archived && <small>{row.root_archived ? 'Резюме в архиве' : `Версий в архиве: ${row.archived_count}`}</small>}
              <small className="resume-mobile-summary">{row.direction} · {row.version_count} / {row.target_count}</small>
            </th>
            <td className="resume-secondary">{row.direction}</td>
            <td className="resume-secondary">{row.version_count} / {row.target_count}</td>
            <td><time dateTime={row.updated_at}>{date(row.updated_at)}</time></td>
            <td><details className="resume-row-actions"><summary aria-label={`Действия с резюме «${row.title}»`}>Действия</summary>
              <div className="resume-actions">
                <button type="button" onClick={() => !row.root_archived && archived ? open(row.version_id) : lifecycle(target, 'archive')}>
                  {row.root_archived ? 'Восстановить резюме' : archived ? 'Открыть архивную версию' : 'Архивировать резюме'}
                </button>
                <button type="button" onClick={() => lifecycle(target, 'delete')}>Удалить резюме</button>
              </div>
            </details></td>
          </tr>;
        })}</tbody>
      </table>
    </div>}
    {result.value && <Pagination result={result.value} select={setPage} />}
  </>;
}

export function VersionOrigin({ version, open }: { version: VersionSummary; open: (id: string) => void }) {
  const { input_version_id: inputId, input_title: inputTitle, input_accepted_at: inputDate, missing_links: missing } = version;
  return <>
    {inputId && <p className="resume-origin">Основа <button type="button" className="resume-title-button" onClick={() => open(inputId)}>
      {[inputTitle, version.input_target_label, inputDate && dateTime(inputDate)].filter(Boolean).join(' · ')}
    </button></p>}
    {missing.includes('root') && <p className="muted">Исходное резюме не установлено.</p>}
    {missing.includes('input') && <p className="muted">Входная версия не установлена.</p>}
    {missing.includes('target') && <p className="muted">Цель не определена.</p>}
  </>;
}

function GroupHistory({ rootId, group, revision, retry, open, actions }: {
  rootId: string; group: Group; revision: number; retry: () => void; open: (id: string) => void;
  actions: (item: VersionSummary) => ReactNode;
}) {
  const [page, setPage] = useState(1);
  const params = new URLSearchParams({ kind: group.kind, key: group.target_key, page: String(page) });
  const result = useResource<Page<VersionSummary>>(`${workspaceUrl}/resumes/${rootId}/history?${params}`, revision);
  return <>
    {result.loading && !result.value && <Feedback>Загружаем версии…</Feedback>}
    {result.error && <Feedback error retry={retry}>{result.error}</Feedback>}
    <ol className="resume-version-list">{result.value?.items.map(item => <li key={item.version_id}>
      <div className="resume-panel-heading">
        <button className="resume-title-button" type="button" onClick={() => open(item.version_id)}>
          Открыть от <time dateTime={item.accepted_at}>{dateTime(item.accepted_at)}</time>
        </button>
        <span>{item.archived ? 'В архиве' : item.version_id === group.active_version_id ? 'Последняя активная' : 'Активная'}</span>
      </div>
      <VersionOrigin version={item} open={open} />
      <div className="resume-actions">{actions(item)}</div>
    </li>)}</ol>
    {result.value && <Pagination result={result.value} select={setPage} />}
  </>;
}

export function ResumeHistory({ rootId, archived, revision, retry, open, actions }: {
  rootId: string; archived: boolean; revision: number; retry: () => void; open: (id: string) => void;
  actions: (item: VersionSummary) => ReactNode;
}) {
  const [page, setPage] = useState(1);
  const [expanded, setExpanded] = useState<string>();
  const result = useResource<Page<Group>>(`${workspaceUrl}/resumes/${rootId}/groups?archived=${archived}&page=${page}`, revision);
  return <>
    {result.loading && !result.value && <Feedback>Загружаем цели…</Feedback>}
    {result.error && <Feedback error retry={retry}>{result.error}</Feedback>}
    {result.value?.items.length === 0 && <p>Версий для просмотра пока нет.</p>}
    <div className="resume-targets">{result.value?.items.map(group => {
      const key = `${group.kind}/${group.target_key}`;
      return <section key={key}>
        <div className="resume-panel-heading"><div>
          <h3>{group.target_label}</h3>
          <p className="muted">{group.kind === 'niche' || group.kind === 'point' ? `${kindLabels[group.kind]} · ` : ''}
            Версий {group.version_count}{group.archived_count > 0 && ` · в архиве ${group.archived_count}`}</p>
        </div>
        <div className="resume-actions">
          {group.active_version_id
            ? <ActionButton size="small" onClick={() => open(group.active_version_id!)}>Последняя активная · {dateTime(group.accepted_at)}</ActionButton>
            : <span className="muted">Нет активных версий</span>}
          <ActionButton size="small" aria-expanded={expanded === key}
            onClick={() => setExpanded(expanded === key ? undefined : key)}>История</ActionButton>
        </div></div>
        {expanded === key && <GroupHistory rootId={rootId} group={group} revision={revision} retry={retry} open={open} actions={actions} />}
      </section>;
    })}</div>
    {result.value && <Pagination result={result.value} select={setPage} />}
  </>;
}
