import { useState, type ReactNode } from 'react';
import { fieldLabels, type Demand, type Field, type Vacancy } from './model';

const qualityLabels = {
  complete: 'Все поля извлечения заполнены', partial: 'Частичное извлечение',
  missing: 'Нет извлечения', unstructured: 'Неструктурированное описание',
};
const date = (value: string) => new Date(value).toLocaleString('ru-RU');

function Expand({ label, children }: { label: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return <details onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>{label}</summary>{open && children}
  </details>;
}

function VacancyDetails({ vacancy }: { vacancy: Vacancy }) {
  const fields = Object.keys(fieldLabels) as Field[];
  const extraction = vacancy.extraction;
  return <Expand label="Поля и происхождение">
    {vacancy.updated_at && <p className="muted">Карточка обновлена {date(vacancy.updated_at)}</p>}
    {extraction && <p className="muted">Извлечение {extraction.id} · промпт {extraction.prompt_id}
      {extraction.prompt_name && ' · ' + extraction.prompt_name}{extraction.model && ' · ' + extraction.model}
      {' · ' + date(extraction.updated_at)}{extraction.human_verdict && ' · ревью: ' + extraction.human_verdict}</p>}
    <dl>{fields.map(field => <div key={field}><dt>{fieldLabels[field]}</dt>
      <dd className="preformatted">{vacancy.available_fields.includes(field) ? vacancy.fields[field] : 'Поле отсутствует'}</dd></div>)}</dl>
  </Expand>;
}

export function DemandResults({ data, disabled, exclude, select }: {
  data: Demand; disabled: boolean; exclude?: (key: string, included: boolean) => void;
  select?: (term: string, selected: boolean) => void;
}) {
  const [query, setQuery] = useState('');
  const [shown, setShown] = useState(40);
  const [shownVacancies, setShownVacancies] = useState(30);
  const terms = data.terms.filter(item => item.term.includes(query.trim().toLowerCase()));
  const point = data.mode === 'point';
  const names = new Map(data.vacancies.map(vacancy => {
    const title = vacancy.title ?? (vacancy.vacancy_id ? 'Вакансия без названия' : 'Вставленный текст');
    return [vacancy.key, vacancy.vacancy_id ? title + ' · hh-id ' + vacancy.vacancy_id : title];
  }));
  const excluded = new Set(data.excluded_vacancies);
  const extracted = data.vacancies.filter(vacancy => !excluded.has(vacancy.key) && vacancy.extraction).length;

  return <div className="demand-results">
    <section aria-labelledby="demand-sample-title">
      <h2 id="demand-sample-title">{point ? 'Вакансия' : 'Состав выборки'}</h2>
      {!point && <p className="muted">Найдено {data.matched_count} · в выборке {data.vacancies.length} · в расчёте {data.included_count} · с извлечениями {extracted}
        {data.matched_count > data.input.filters.limit && <><br />В выборку вошли последние записи по внутреннему идентификатору. Уточните фильтры или увеличьте предел.</>}</p>}
      {data.vacancies.length ? <ul className="demand-list">
        {data.vacancies.slice(0, shownVacancies).map(vacancy => {
          const included = !excluded.has(vacancy.key);
          return <li key={vacancy.key} className="demand-vacancy">
            <div>
              <h3>{vacancy.title ?? (vacancy.source === 'text' ? 'Вставленный текст' : 'Вакансия без названия')}</h3>
              <p className="muted">{vacancy.employer && vacancy.employer + ' · '}
                {vacancy.source === 'clickhouse' ? 'ClickHouse' : vacancy.source === 'url' ? 'URL hh.ru' : 'Ручной ввод'}
                {vacancy.vacancy_id && ' · hh-id ' + vacancy.vacancy_id}</p>
            </div>
            <span className={vacancy.quality === 'complete' ? '' : 'muted'}>{qualityLabels[vacancy.quality]}</span>
            {!point && exclude && <label className="demand-include">
              <input type="checkbox" checked={included} disabled={disabled} onChange={event => exclude(vacancy.key, event.target.checked)}
                aria-label={'Включить вакансию ' + (vacancy.vacancy_id ?? vacancy.key)} />В расчёте
            </label>}
            <VacancyDetails vacancy={vacancy} />
          </li>;
        })}
      </ul> : <p className="notice" role="status">По заданным фильтрам вакансий нет. Измените запрос или условия опыта.</p>}
      {shownVacancies < data.vacancies.length && <button type="button" onClick={() => setShownVacancies(value => value + 30)}>Показать ещё вакансии</button>}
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
