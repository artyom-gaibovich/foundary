import { useMemo, useState } from 'react';
import type { GridColDef, GridRowSelectionModel, GridSortModel } from '@mui/x-data-grid';
import { ActionButton, ConfirmAction, DetailPanel, FilterField, SelectField, StatusBadge, useCompact } from '../ui/controls';
import { gridPageSize, RecordsTable } from '../ui/RecordsTable';
import { fieldLabels, type Demand, type Field, type Vacancy } from './model';
import { FrequencyExportDialog, type FrequencyExportWorkspace } from './FrequencyExportDialog';

const qualityLabels = {
  complete: 'Все поля заполнены',
  partial: 'Частичное извлечение',
  missing: 'Нет извлечения',
  unstructured: 'Неструктурированное описание',
};
const sources = { clickhouse: 'ClickHouse', url: 'URL hh.ru', text: 'Ручной ввод' };
const date = (value: string) => new Date(value).toLocaleString('ru-RU');
const vacancyTitle = (vacancy: Vacancy) => vacancy.title
  ?? (vacancy.source === 'text' ? 'Вставленный текст' : 'Вакансия без названия');
const collator = new Intl.Collator('ru', { numeric: true });
const emptySelection = (): GridRowSelectionModel => ({ type: 'include', ids: new Set() });
const selectionLabels = {
  checkboxSelectionSelectAllRows: 'Выбрать все вакансии по фильтру',
  checkboxSelectionUnselectAllRows: 'Снять выделение всех вакансий по фильтру',
};

type VacancyRow = {
  id: string; title: string; employer: string; included: string; quality: Vacancy['quality']; published: string;
};
const sortFields: Record<string, (row: VacancyRow) => string> = {
  title: row => row.title, employer: row => row.employer,
  quality: row => qualityLabels[row.quality], included: row => row.included,
  published: row => row.published,
};

function VacancyDetails({ vacancy, included }: { vacancy: Vacancy; included?: boolean }) {
  const extraction = vacancy.extraction;
  return <div className="vacancy-card">
    <div className="vacancy-card-status">
      <StatusBadge tone={vacancy.quality === 'complete' ? 'success' : 'default'}>{qualityLabels[vacancy.quality]}</StatusBadge>
      {included !== undefined && <StatusBadge tone={included ? 'success' : 'default'}>{included ? 'В расчёте' : 'Исключена'}</StatusBadge>}
    </div>
    <p className="muted">{[vacancy.employer, sources[vacancy.source], vacancy.vacancy_id && 'hh-id ' + vacancy.vacancy_id]
      .filter(Boolean).join(' · ')}</p>
    {vacancy.source === 'clickhouse' && <p className="muted">
      {vacancy.published_at ? `Опубликована ${date(vacancy.published_at)}` : 'Дата публикации неизвестна'}
      {vacancy.archived === true && ' · В архиве'}
    </p>}
    {vacancy.updated_at && <p className="muted">Карточка обновлена {date(vacancy.updated_at)}</p>}
    {extraction && <p className="muted">Извлечение {extraction.id} · промпт {extraction.prompt_id}
      {extraction.prompt_name && ' · ' + extraction.prompt_name}{extraction.model && ' · ' + extraction.model}
      {' · ' + date(extraction.updated_at)}{extraction.human_verdict && ' · ревью: ' + extraction.human_verdict}</p>}
    <dl>{(Object.keys(fieldLabels) as Field[]).map(field => <div key={field}>
      <dt>{fieldLabels[field]}</dt>
      <dd className="preformatted">{vacancy.available_fields.includes(field) ? vacancy.fields[field] : 'Поле отсутствует'}</dd>
    </div>)}</dl>
  </div>;
}

export function VacancyTable({ data, busy, disabled, changeParticipation, startExtraction, exportWorkspace }: {
  data: Demand; busy: boolean; disabled: boolean;
  changeParticipation?: (keys: string[], included: boolean) => void;
  startExtraction?: (keys: string[]) => void;
  exportWorkspace?: FrequencyExportWorkspace;
}) {
  const point = data.mode === 'point';
  const selectable = !point && Boolean(changeParticipation || startExtraction || exportWorkspace);
  const compact = useCompact();
  const [query, setQuery] = useState('');
  const [participation, setParticipation] = useState('');
  const [extraction, setExtraction] = useState('');
  const [publication, setPublication] = useState('');
  const [page, setPage] = useState({ page: 0, pageSize: gridPageSize });
  const [sort, setSort] = useState<GridSortModel>([]);
  const [selection, setSelection] = useState(emptySelection);
  const [openKey, setOpenKey] = useState<string>();
  const [confirmation, setConfirmation] = useState<{ included: boolean; keys: string[] }>();
  const [exportSelection, setExportSelection] = useState<{ workspace: FrequencyExportWorkspace; keys: string[] }>();
  const vacancies = useMemo(() => new Map(data.vacancies.map(vacancy => [vacancy.key, vacancy])), [data.vacancies]);
  const excluded = useMemo(() => new Set(data.excluded_vacancies), [data.excluded_vacancies]);
  const openVacancy = openKey ? vacancies.get(openKey) : undefined;
  const columns = useMemo<GridColDef<VacancyRow>[]>(() => [
    {
      field: 'title', headerName: 'Вакансия', flex: 2, minWidth: 110,
      renderCell: ({ row, tabIndex }) => <ActionButton variant="text" size="small" tabIndex={tabIndex}
        onClick={() => setOpenKey(row.id)} className="vacancy-table-title">
        <span>{row.title}</span>
      </ActionButton>,
    },
    { field: 'employer', headerName: 'Работодатель', flex: 1, minWidth: 140 },
    {
      field: 'quality', headerName: 'Извлечение', flex: 1, minWidth: 115,
      valueFormatter: (_, row) => qualityLabels[row.quality],
      renderCell: ({ row }) => <StatusBadge tone={row.quality === 'complete' ? 'success' : 'default'}>
        {qualityLabels[row.quality]}
      </StatusBadge>,
    },
    { field: 'published', headerName: 'Опубликована', width: 126,
      valueFormatter: (value: string) => value ? new Date(value).toLocaleDateString('ru-RU') : 'Нет даты' },
    { field: 'included', headerName: 'В расчёте', width: 112 },
  ], []);

  const normalized = query.trim().toLocaleLowerCase('ru');
  const rows = useMemo(() => {
    const matches = data.vacancies.filter(vacancy => {
      const included = !excluded.has(vacancy.key);
      const matchesText = [vacancyTitle(vacancy), vacancy.employer, vacancy.vacancy_id]
        .some(value => value?.toLocaleLowerCase('ru').includes(normalized));
      return matchesText
        && (!participation || included === (participation === 'included'))
        && (!publication || Boolean(vacancy.published_at) === (publication === 'known'))
        && (!extraction || Boolean(vacancy.extraction) === (extraction === 'present'));
    }).map(vacancy => ({
        id: vacancy.key, title: vacancyTitle(vacancy), employer: vacancy.employer ?? '—',
        quality: vacancy.quality, included: excluded.has(vacancy.key) ? 'Нет' : 'Да', published: vacancy.published_at ?? '',
      }));
    const activeSort = sort[0];
    const getValue = activeSort && sortFields[activeSort.field];
    if (getValue && activeSort.sort) {
      const direction = activeSort.sort === 'asc' ? 1 : -1;
      matches.sort((first, second) => direction * collator.compare(getValue(first), getValue(second)));
    }
    return matches;
  }, [data.vacancies, excluded, normalized, participation, extraction, publication, sort]);
  const selectedCount = selection.ids.size;
  const selectedKeys = [...selection.ids].map(String).filter(key => vacancies.has(key));
  const extractionKeys = selectedKeys.filter(key => vacancies.get(key)?.source === 'clickhouse');

  function updateFilter(setter: (value: string) => void, value: string) {
    setter(value);
    setPage({ page: 0, pageSize: gridPageSize });
  }

  function beginChange(included: boolean) {
    if (selectedKeys.length) setConfirmation({ included, keys: selectedKeys });
  }

  return <>
    {!point && <div className="ui-table-toolbar">
      <FilterField label="Поиск по составу" value={query} onChange={value => updateFilter(setQuery, value)} />
      <SelectField label="Участие в расчёте" value={participation}
        onChange={event => updateFilter(setParticipation, event.target.value)}>
        <option value="">Все вакансии</option>
        <option value="included">В расчёте</option>
        <option value="excluded">Исключены</option>
      </SelectField>
      <SelectField label="Наличие извлечения" value={extraction}
        onChange={event => updateFilter(setExtraction, event.target.value)}>
        <option value="">Все вакансии</option>
        <option value="present">С извлечением</option>
        <option value="absent">Без извлечения</option>
      </SelectField>
      <SelectField label="Дата публикации в составе" value={publication}
        onChange={event => updateFilter(setPublication, event.target.value)}>
        <option value="">Любая</option>
        <option value="known">Известна</option>
        <option value="unknown">Неизвестна</option>
      </SelectField>
    </div>}
    {selectable && data.vacancies.length > 0 && <div className="ui-table-toolbar">
      <span role="status">Выбрано вакансий: {selectedCount}</span>
      {exportWorkspace && <ActionButton size="small" disabled={disabled || !selectedKeys.length}
        onClick={() => setExportSelection({ workspace: exportWorkspace, keys: selectedKeys })}>Экспорт частот</ActionButton>}
      {startExtraction && <ActionButton size="small" disabled={disabled || !extractionKeys.length}
        onClick={() => startExtraction(extractionKeys)}>Запустить извлечение</ActionButton>}
      {changeParticipation && <>
        <ActionButton size="small" disabled={disabled || !selectedCount} onClick={() => beginChange(true)}>Включить в расчёт</ActionButton>
        <ActionButton size="small" disabled={disabled || !selectedCount} onClick={() => beginChange(false)}>Исключить из расчёта</ActionButton>
      </>}
      <ActionButton size="small" variant="text" disabled={!selectedCount} onClick={() => setSelection(emptySelection())}>Снять выделение</ActionButton>
    </div>}
    <RecordsTable label={point ? 'Вакансия' : 'Состав выборки'}
      rows={rows} columns={columns} loading={busy}
      columnVisibilityModel={{ employer: !compact, published: !compact && !point, included: !compact && !point }}
      paginationModel={page} onPaginationModelChange={setPage}
      sortingMode="server" sortModel={sort} onSortModelChange={setSort}
      checkboxSelection={selectable}
      localeText={selectionLabels} disableRowSelectionExcludeModel
      rowSelectionModel={selection} onRowSelectionModelChange={setSelection}
      emptyMessage={data.vacancies.length ? 'Вакансии по этим фильтрам не найдены.'
        : 'В выборке нет вакансий. Проверьте поисковый запрос и фильтры.'} />
    <DetailPanel open={Boolean(openVacancy)} title={openVacancy ? vacancyTitle(openVacancy) : 'Вакансия'}
      onClose={() => setOpenKey(undefined)}>
      {openVacancy && <VacancyDetails vacancy={openVacancy} included={!point ? !excluded.has(openVacancy.key) : undefined} />}
    </DetailPanel>
    {confirmation && <ConfirmAction
      title={confirmation.included ? 'Включить вакансии в расчёт?' : 'Исключить вакансии из расчёта?'}
      label={confirmation.included ? 'Включить' : 'Исключить'} danger={!confirmation.included}
      onClose={() => setConfirmation(undefined)} onConfirm={() => {
        setConfirmation(undefined);
        changeParticipation?.(confirmation.keys, confirmation.included);
      }}>
      Выбрано вакансий: {confirmation.keys.length}. Частоты будут пересчитаны для нового состава.
    </ConfirmAction>}
    {exportSelection && <FrequencyExportDialog workspace={exportSelection.workspace} keys={exportSelection.keys}
      onClose={() => setExportSelection(undefined)} />}
  </>;
}
