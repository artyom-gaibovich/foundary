import { useEffect, useRef, useState } from 'react';
import { useResource } from '../resumes/model';
import { ActionButton, DetailPanel, Feedback, FilterField, StatusBadge, useCompact } from '../ui/controls';
import { gridPageSize } from '../ui/RecordsTable';
import { Select, Table, Tabs } from './fields';
import { catalog, collection, number, save, useAction, useSearch, type Filters, type Result, type Run, type Selection } from './model';
import { ExportDialog, FilterPanel, SelectionDialog, type Editor, type ExportTarget } from './CatalogDialogs';
import { ResumeCard } from './ResumeCard';

function withSelection(selection: Selection): ExportTarget {
  return { label: 'Выборка «' + selection.name + '»', count: selection.count, scope: { selection_id: selection.selection_id } };
}

function compactFilters(filters: Filters) {
  return Object.fromEntries(Object.entries(filters).filter(([, value]) => value === 0 || (value && (!Array.isArray(value) || value.length))));
}

export default function CatalogPage() {
  const [tab, setTab] = useState(0);
  const [revision, setRevision] = useState(0);
  const [filtering, setFiltering] = useState(false);
  const [filters, setFilters] = useState<Filters>(() => ({ run_id: new URLSearchParams(location.search).get('run') }));
  const [sort, setSort] = useState('updated');
  const [offset, setOffset] = useState(0);
  const [selection, setSelection] = useState<Selection>();
  const [selected, setSelected] = useState(new Set<string>());
  const [focus, setFocus] = useState('');
  const [showCard, setShowCard] = useState(false);
  const [editor, setEditor] = useState<Editor>();
  const [targets, setTargets] = useState<ExportTarget[]>();
  const compact = useCompact();
  const action = useAction();
  const refresh = () => setRevision(n => n + 1);
  const selections = useResource<{ selections: Selection[] }>(catalog + '/selections', revision);
  const run = useResource<Run>(filters.run_id ? collection + '/runs/' + encodeURIComponent(filters.run_id) : undefined, revision);
  const lists = selections.value?.selections || [];
  const manual = selection?.kind === 'manual';
  const scope = { filters: compactFilters(filters), selection_id: manual ? selection.selection_id : undefined };
  const filterCount = Object.keys(scope.filters).filter(key => key !== 'query').length;
  const search = useSearch<Result>(catalog + '/search', { ...scope, limit: gridPageSize, offset, sort }, filters.query ? 200 : 0, revision);
  const restricted = manual || Object.keys(scope.filters).length > 0;
  const all = useSearch<Result>(catalog + '/search', restricted ? { filters: {}, sort: 'updated', limit: 1, offset: 0 } : undefined, 0, revision);
  const rows = search.value?.rows || [];
  const total = search.value?.total ?? 0;
  const size = restricted ? all.value?.total : search.value?.total;
  const index = Math.max(0, rows.findIndex(row => row.hh_id === focus));
  const current = rows[index]?.hh_id;
  const checked = !!rows.length && rows.every(row => selected.has(row.hh_id));
  const pageCheck = useRef<HTMLInputElement>(null);
  const dirty = selection?.kind === 'dynamic' &&
    JSON.stringify(scope.filters) !== JSON.stringify(compactFilters(selection.filters));
  useEffect(() => {
    if (pageCheck.current) pageCheck.current.indeterminate = !checked && rows.some(row => selected.has(row.hh_id));
  }, [checked, rows, selected, tab]);
  useEffect(() => {
    const timer = window.setInterval(refresh, 15000);
    return () => window.clearInterval(timer);
  }, []);
  useEffect(() => {
    if (search.value && offset && offset >= total) setOffset(Math.max(0, Math.ceil(total / gridPageSize) - 1) * gridPageSize);
  }, [search.value, offset, total]);

  function update(next: Filters) {
    setFilters(next);
    setOffset(0);
    setFocus('');
    setFiltering(false);
    setShowCard(false);
    if (location.search || next.run_id) history.replaceState(null, '', location.pathname + (next.run_id ? '?run=' + encodeURIComponent(next.run_id) : ''));
  }
  function choose(list?: Selection, next?: Filters) {
    setSelection(list);
    setSelected(new Set());
    setTab(0);
    update(next || (list?.kind === 'dynamic' ? list.filters : {}));
    action.clear();
  }
  function changeSelection(ids: string[], add: boolean) {
    setSelected(prev => {
      const next = new Set(prev);
      for (const id of ids) {
        if (add) next.add(id);
        else next.delete(id);
      }
      return next;
    });
  }
  function page(start: number) {
    setOffset(start);
    setFocus('');
  }
  function order(value: string) {
    setSort(value);
    page(0);
  }
  function patch(value: object) {
    if (!selection) return;
    return action.perform(async () => {
      const next = await save<Selection>(catalog + '/selections/' + selection.selection_id,
        { ...value, revision: selection.revision }, 'PATCH');
      setSelection(next);
      setSelected(new Set());
      refresh();
    });
  }
  function download() {
    const options: ExportTarget[] = [
      { label: 'Выделенные резюме', count: selected.size, scope: { ids: [...selected] } },
      { label: 'Результат фильтрации', count: total, scope },
    ];
    if (selection) options.push(withSelection(lists.find(item => item.selection_id === selection.selection_id) || selection));
    options.push({ label: 'Весь каталог', count: size ?? 0, scope: {} });
    setTargets(options);
  }
  const card = current && <ResumeCard key={current} id={current} revision={revision}
    add={() => setEditor({ ids: [current], add: true })}
    download={() => setTargets([{ label: 'Открытое резюме', count: 1, scope: { ids: [current] } }])}
    next={offset + index + 1 < total ? () => {
      const next = rows[index + 1];
      if (next) setFocus(next.hh_id);
      else page(offset + gridPageSize);
    } : undefined}
    openList={id => choose(lists.find(item => item.selection_id === id))} openRun={run_id => choose(undefined, { run_id })} />;

  return <div className="rc-page">
    <header className="heading"><h1>Резюме и выборки</h1>
      <div className="rc-row">
        <ActionButton onClick={() => setEditor({ ids: [...selected] })}>Создать выборку</ActionButton>
        <ActionButton variant="contained" disabled={size == null || !search.value} onClick={download}>Выгрузить</ActionButton>
      </div>
    </header>
    <Tabs active={tab} labels={['Резюме', 'Мои выборки']} change={setTab} />
    {selections.error && <Feedback error retry={refresh}>{selections.error}</Feedback>}
    {action.error && <Feedback error>{action.error}</Feedback>}
    {tab === 1 ? <Table headings={['Выборка', 'Тип', 'Резюме', 'Действия']}
      empty={selections.loading ? 'Загружаем выборки…' : 'Выборок пока нет.'}
      rows={lists.map(item => ({ key: item.selection_id, cells: [
        <button className="rc-link" onClick={() => choose(item)}>{item.name}</button>,
        <StatusBadge tone={item.kind === 'manual' ? 'default' : 'info'}>{item.kind === 'manual' ? 'Ручная' : 'Динамическая'}</StatusBadge>,
        number(item.count),
        <div className="rc-row">
          <button className="rc-link" onClick={() => setEditor({ edit: item, ids: [] })}>Переименовать</button>
          <ActionButton size="small" disabled={!item.count} onClick={() => setTargets([withSelection(item)])}>Выгрузить</ActionButton>
        </div>,
      ] }))} /> : <>
      <div className="rc-row rc-toolbar">
        <Select label="Выборка" value={selection?.selection_id} change={id => choose(lists.find(item => item.selection_id === id))}
          options={{ '': 'Весь каталог' + (size == null ? '' : ' · ' + number(size)), ...Object.fromEntries(lists.map(item => [item.selection_id, item.name])) }} />
        <FilterField label="Поиск по тексту" value={filters.query || ''} onChange={query => update({ ...filters, query })} />
        <ActionButton onClick={() => setFiltering(true)}>Фильтры{filterCount ? ' · ' + filterCount : ''}</ActionButton>
        <Select label="Сортировка" value={sort} change={order}
          options={{ updated: 'По обновлению', experience: 'По стажу', salary: 'По доходу', collected: 'По сбору' }} />
        {dirty && <ActionButton disabled={action.busy} onClick={() => patch({ filters: scope.filters })}>Сохранить условия</ActionButton>}
      </div>
      {filters.run_id && <div>
        <button className="rc-link" onClick={() => update({ ...filters, run_id: null })}>Запуск · {run.value?.name || 'Сбор резюме'} ×</button>
      </div>}
      {all.error && <Feedback error retry={all.retry}>{all.error}</Feedback>}
      <div className="rc-between">
        <div className="rc-row">
          <strong>{search.value ? number(total) + ' резюме' : 'Поиск…'}</strong>
          {selection && <StatusBadge tone="info">{manual ? 'Ручная' : 'Динамическая'}</StatusBadge>}
          <small>Выделено {number(selected.size)}</small>
          {!!selected.size && <button className="rc-link" onClick={() => setSelected(new Set())}>Снять выделение</button>}
        </div>
        <div className="rc-row">
          {manual && <ActionButton size="small" disabled={action.busy || !selected.size}
            onClick={() => patch({ remove: [...selected] })}>Исключить</ActionButton>}
          <ActionButton size="small" disabled={!selected.size} onClick={() => setEditor({ ids: [...selected], add: true })}>В ручную выборку</ActionButton>
          {!!selected.size && <ActionButton size="small" onClick={download}>Выгрузить {selected.size}</ActionButton>}
        </div>
      </div>
      {search.error ? <Feedback error retry={search.retry}>{search.error}</Feedback> : search.value && (
        !rows.length ? <div className="rc-sheet empty"><h2>Подходящих резюме нет</h2>
          <ActionButton onClick={() => choose()}>Открыть весь каталог</ActionButton></div> :
          <div className="rc-split">
            <div className="rc-sheet rc-list">
              <div className="rc-list-scroll" key={offset}>
                <table className="rc-table"><thead><tr>
                  <th><input type="checkbox" ref={pageCheck} aria-label="Выделить страницу" checked={checked}
                    onChange={e => changeSelection(rows.map(row => row.hh_id), e.target.checked)} /></th>
                  <th>Резюме</th><th><button className="rc-link" onClick={() => order('experience')}>Стаж{sort === 'experience' && ' ↓'}</button></th>
                </tr></thead>
                  <tbody>{rows.map(row => <tr key={row.hh_id} aria-current={current === row.hh_id}
                    onClick={() => { setFocus(row.hh_id); setShowCard(true); }}>
                    <td onClick={e => e.stopPropagation()}><input type="checkbox" aria-label={'Выбрать ' + row.title}
                      checked={selected.has(row.hh_id)} onChange={e => changeSelection([row.hh_id], e.target.checked)} /></td>
                    <td><button className="rc-link">{row.title || 'Без названия'}</button>
                      <small>{[row.region, !row.complete && 'Неполное'].filter(Boolean).join(' · ')}</small></td>
                    <td>{row.total_experience || '—'}</td>
                  </tr>)}</tbody>
                </table>
              </div>
              <footer className="rc-row rc-end rc-pager">{offset + 1}–{offset + rows.length} из {number(total)}
                <button className="rc-link" aria-label="Предыдущая страница" disabled={!offset} onClick={() => page(offset - gridPageSize)}>‹</button>
                <button className="rc-link" aria-label="Следующая страница" disabled={offset + rows.length >= total}
                  onClick={() => page(offset + gridPageSize)}>›</button>
              </footer>
            </div>
            {compact ? showCard && <DetailPanel open title="Просмотр резюме" onClose={() => setShowCard(false)}>{card}</DetailPanel> : card}
          </div>)}
    </>}
    {filtering && <FilterPanel initial={filters} close={() => setFiltering(false)} apply={update} />}
    {editor && <SelectionDialog editor={editor} selections={lists} filters={scope.filters} count={total}
      close={() => setEditor(undefined)} done={next => { setEditor(undefined); choose(next); refresh(); }} />}
    {targets && <ExportDialog targets={targets} close={() => setTargets(undefined)} />}
  </div>;
}
