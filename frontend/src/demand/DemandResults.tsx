import { useState, type ReactNode } from 'react';
import { Feedback } from '../ui/controls';
import { fieldLabels, type Demand, type Field } from './model';
import { VacancyTable } from './VacancyTable';
import { ExtractionConfirmation, ExtractionHistory, type ExtractionWorkspace } from './ManualExtraction';

function Expand({ label, children }: { label: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return <details onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>{label}</summary>{open && children}
  </details>;
}

export function DemandResults({ data, busy, disabled, changeParticipation, select, participationNotice, extraction }: {
  data: Demand; busy: boolean; disabled: boolean; participationNotice: string;
  changeParticipation?: (keys: string[], included: boolean) => void;
  select?: (term: string, selected: boolean) => void;
  extraction?: ExtractionWorkspace;
}) {
  const [query, setQuery] = useState('');
  const [shown, setShown] = useState(40);
  const [extractionKeys, setExtractionKeys] = useState<string[]>();
  const [latestExtraction, setLatestExtraction] = useState<string>();
  const terms = data.terms.filter(item => item.term.includes(query.trim().toLowerCase()));
  const point = data.mode === 'point';
  const names = new Map(data.vacancies.map(vacancy => {
    const title = vacancy.title ?? (vacancy.vacancy_id ? 'Вакансия без названия' : 'Вставленный текст');
    return [vacancy.key, vacancy.vacancy_id ? title + ' · hh-id ' + vacancy.vacancy_id : title];
  }));
  const excluded = new Set(data.excluded_vacancies);
  const extracted = data.vacancies.filter(vacancy => vacancy.extraction).length;
  const inCalculation = data.vacancies.filter(vacancy => !excluded.has(vacancy.key) && vacancy.extraction).length;
  const unknownDates = data.vacancies.filter(vacancy => !vacancy.published_at).length;
  const limit = data.input.filters.limit;

  return <div className="demand-results">
    <section aria-labelledby="demand-sample-title">
      <h2 id="demand-sample-title">{point ? 'Вакансия' : 'Состав выборки'}</h2>
      {data.selection && <p className="muted">Настройки «{data.selection.name}» · редакция {data.selection.revision}</p>}
      {!point && <div className="demand-coverage muted">
        <p>Найдено {data.matched_count} · в выборке {data.vacancies.length} · в расчёте {data.included_count}</p>
        {data.vacancies.length > 0 && <p>С извлечением {extracted} из {data.vacancies.length} · из них в расчёте {inCalculation} · без даты публикации {unknownDates}</p>}
        {limit !== null && data.matched_count > limit && <p>Состав ограничен до {limit} вакансий.
          {' '}{'collection_query' in data.input.filters
            ? 'Сначала идут новые публикации, затем вакансии без даты.'
            : 'Записи отобраны по внутреннему идентификатору.'}</p>}
      </div>}
      {participationNotice && <Feedback>{participationNotice}</Feedback>}
      <VacancyTable data={data} busy={busy} disabled={disabled} changeParticipation={changeParticipation}
        exportWorkspace={extraction}
        startExtraction={extraction ? setExtractionKeys : undefined} />
      {extraction && <ExtractionHistory key={extraction.id} workspace={extraction} latest={latestExtraction} disabled={disabled} />}
      {extraction && extractionKeys && <ExtractionConfirmation workspace={extraction} keys={extractionKeys}
        onClose={() => setExtractionKeys(undefined)} onStarted={id => {
          setExtractionKeys(undefined);
          setLatestExtraction(id);
        }} />}
    </section>
    {data.vacancies.length > 0 && <section aria-labelledby="demand-terms-title">
      <div className="demand-result-heading">
        <h2 id="demand-terms-title">Ключевые слова</h2>
        {!!data.terms.length && <label>Поиск по терминам<input type="search" value={query}
          onChange={event => { setQuery(event.target.value); setShown(40); }} /></label>}
      </div>
      <ul className="demand-fields muted">{Object.entries(data.field_counts).map(([field, count]) =>
        <li key={field}>{fieldLabels[field as Field]} · заполнено {count.filled} из {count.denominator}</li>)}</ul>
      {terms.length ? <>
        <p className="muted">Выбрано {data.terms.filter(item => item.selected).length} из {data.terms.length}</p>
        <ul className="demand-list">
          {terms.slice(0, shown).map(item => <li className="demand-term" key={item.term}>
            {select ? <label className="demand-include"><input type="checkbox" checked={item.selected} disabled={disabled}
              onChange={event => select(item.term, event.target.checked)} aria-label={'Включить термин ' + item.term} />
              <span className="demand-term-value">{item.term}</span></label>
              : <strong className="demand-term-value">{item.term} <span className="muted">{item.selected ? '· выбран' : '· исключён'}</span></strong>}
            <div>{item.term.length > 80 && <Expand label="Термин целиком"><p>{item.term}</p></Expand>}
              {item.origins.map(origin => <Expand key={origin.field}
              label={fieldLabels[origin.field] + ' · ' + (point ? 'приоритет ' + origin.priority : origin.df_pct.toLocaleString('ru-RU') + '% · ' + origin.df + ' из ' + origin.denominator)}>
              {origin.tf !== undefined && <p className="muted">Вхождений {origin.tf} · на вакансию с термином {origin.tf_per_doc}</p>}
              <ul>{origin.vacancy_keys.map(key => <li key={key}>{names.get(key)}</li>)}</ul>
            </Expand>)}</div>
          </li>)}
        </ul>
        {shown < terms.length && <button type="button" onClick={() => setShown(value => value + 40)}>Показать ещё термины</button>}
      </> : <p className="notice">{query.trim() && data.terms.length ? 'Термины по этому запросу не найдены.'
        : data.included_count === 0 ? 'Все вакансии исключены. Включите вакансии для расчёта.'
        : 'По выбранным полям и параметрам термины не найдены.'}</p>}
    </section>}
  </div>;
}
