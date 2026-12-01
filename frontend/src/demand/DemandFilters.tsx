import { type FormEvent, type ReactNode } from 'react';
import { ActionButton, FormField, SelectField } from '../ui/controls';
import { ExtractionPrompt } from './DemandCatalog';
import { fieldLabels, maxSample, type Catalog, type Field, type Form, type Source } from './model';

const experienceLabels = [
  ['noExperience', 'Без опыта'],
  ['between1And3', '1–3 года'],
  ['between3And6', '3–6 лет'],
  ['moreThan6', 'Более 6 лет'],
];
const pointLabels = { id: 'hh-id вакансии', url: 'Ссылка на вакансию hh.ru', text: 'Текст вакансии' };

export function DemandFilters({ form, update, loading, submit, submitDisabled, saveBeforeCalculation, catalog, catalogStatus, settings }: {
  form: Form; update: (value: Partial<Form>) => void; loading: boolean; submit: (event: FormEvent) => void;
  submitDisabled: boolean; saveBeforeCalculation: boolean; catalog?: Catalog; catalogStatus?: ReactNode; settings?: ReactNode;
}) {
  const niche = form.source === 'niche';
  const source = form.source === 'niche' ? 'id' : form.source;
  const structured = niche || source === 'id';
  const calculateLabel = saveBeforeCalculation ? 'Сохранить и рассчитать' : 'Рассчитать выборку';
  const toggle = (values: string[], value: string) => values.includes(value) ? values.filter(item => item !== value) : [...values, value];

  return <form className="document demand-filters" onSubmit={submit} aria-busy={loading}>
    <h2>Основание адаптации</h2>
    <fieldset disabled={loading}>
      <legend className="demand-sr-only">Режим спроса</legend>
      <div className="demand-choices">
        <label><input type="radio" name="demand-mode" checked={niche} onChange={() => update({ source: 'niche', value: '', min_token_len: 3 })} />Ниша</label>
        <label><input type="radio" name="demand-mode" checked={!niche} onChange={() => update({ source: 'id', value: '', min_token_len: 2 })} />Одна вакансия</label>
      </div>
      {niche && settings}
      {structured && catalogStatus}
      {niche ? <div className="demand-filter-grid">
        <FormField fullWidth label="Название и ключевые навыки" value={form.search_query} placeholder="Например, Go разработчик"
          slotProps={{ htmlInput: { maxLength: 500 } }} onChange={event => update({ search_query: event.target.value })} />
        <SelectField fullWidth label="Запрос сбора" value={form.collection_query}
          onChange={event => update({ collection_query: event.target.value })}>
          <option value="">Все запросы сбора</option>
          {form.collection_query && !catalog?.collection_queries.includes(form.collection_query)
            && <option value={form.collection_query}>{form.collection_query}</option>}
          {catalog?.collection_queries.map(query => <option key={query} value={query}>{query}</option>)}
        </SelectField>
        <ExtractionPrompt value={form.prompt_id} prompts={catalog?.prompts ?? []} loading={loading}
          update={prompt_id => update({ prompt_id })} />
        <FormField fullWidth label="Период публикации, дней" type="number" value={form.publication_days ?? ''}
          placeholder="За всё время" disabled={form.unknown_publication === 'only'}
          slotProps={{ inputLabel: { shrink: true }, htmlInput: { min: 1, max: 3650 } }}
          onChange={event => update({ publication_days: event.target.value ? Number(event.target.value) : null })} />
        <SelectField fullWidth label="Вакансии без даты" value={form.unknown_publication}
          onChange={event => update({ unknown_publication: event.target.value as Form['unknown_publication'] })}>
          <option value="include">Включить в выборку</option>
          <option value="exclude">Исключить</option>
          <option value="only">Только без даты</option>
        </SelectField>
        <div className="demand-sample-controls">
          <SelectField fullWidth label="Объём выборки" value={form.limit === null ? 'all' : 'limited'}
            onChange={event => update({ limit: event.target.value === 'all' ? null : 100 })}>
            <option value="limited">Указать размер</option>
            <option value="all">Все совпадения</option>
          </SelectField>
          {form.limit === null ? <p className="muted">До {catalog?.max_sample ?? maxSample} вакансий.</p>
            : <FormField fullWidth label="Предел выборки" type="number" required value={form.limit || ''}
              slotProps={{ htmlInput: { min: 1, max: catalog?.max_sample ?? maxSample } }}
              onChange={event => update({ limit: Number(event.target.value) })} />}
        </div>
        <fieldset className="demand-experience">
          <legend>Опыт <span className="muted">· любой без выбора</span></legend>
          <div className="demand-choices">{experienceLabels.map(([code, label]) =>
            <label key={code}><input type="checkbox" checked={form.experience.includes(code)} onChange={() => update({ experience: toggle(form.experience, code) })} />{label}</label>)}</div>
        </fieldset>
      </div> : <div className="demand-point-grid">
        <label>Источник вакансии<select value={source} onChange={event => update({ source: event.target.value as Source, value: '' })}>
          <option value="id">Идентификатор из базы</option><option value="url">URL страницы</option><option value="text">Вставленный текст</option>
        </select></label>
        <label>{pointLabels[source]}{source === 'text'
          ? <textarea rows={5} maxLength={100000} required value={form.value} onChange={event => update({ value: event.target.value })} />
          : <input type={source === 'url' ? 'url' : 'text'} maxLength={2048} required value={form.value}
              onChange={event => update({ value: event.target.value })} />}</label>
        {source === 'id' && <ExtractionPrompt value={form.prompt_id} prompts={catalog?.prompts ?? []} loading={loading}
          update={prompt_id => update({ prompt_id })} />}
      </div>}
      <details>
        <summary>{niche ? 'Поля и параметры частот' : 'Поля и параметры разбора'}</summary>
        {structured && <fieldset>
          <legend>Источники требований</legend>
          <div className="demand-choices">{(Object.keys(fieldLabels) as Field[]).map(field =>
            <label key={field}><input type="checkbox" checked={form.sources.includes(field)} disabled={form.sources.length === 1 && form.sources[0] === field}
              onChange={() => update({ sources: toggle(form.sources, field) as Field[] })} />{fieldLabels[field]}</label>)}</div>
        </fieldset>}
        <div className="demand-filter-grid">
          {niche && <label>Минимум вакансий на термин<input type="number" min={1} max={maxSample} required value={form.min_df || ''}
            onChange={event => update({ min_df: Number(event.target.value) })} /></label>}
          <label>Минимальная длина слова<input type="number" min={1} max={40} required value={form.min_token_len || ''}
            onChange={event => update({ min_token_len: Number(event.target.value) })} /></label>
        </div>
      </details>
      <ActionButton type="submit" variant="contained" disabled={loading || submitDisabled}>
        {niche ? calculateLabel : 'Проверить вакансию'}
      </ActionButton>
    </fieldset>
  </form>;
}
