import { type FormEvent } from 'react';
import { fieldLabels, type Field, type Form, type Source } from './model';

const experienceLabels = [
  ['noExperience', 'Без опыта'],
  ['between1And3', '1–3 года'],
  ['between3And6', '3–6 лет'],
  ['moreThan6', 'Более 6 лет'],
];
const pointLabels = { id: 'hh-id вакансии', url: 'Ссылка на вакансию hh.ru', text: 'Текст вакансии' };

export function DemandFilters({ form, update, loading, submit }: {
  form: Form; update: (value: Partial<Form>) => void; loading: boolean; submit: (event: FormEvent) => void;
}) {
  const niche = form.source === 'niche';
  const source = form.source === 'niche' ? 'id' : form.source;
  const structured = niche || source === 'id';
  const toggle = (values: string[], value: string) => values.includes(value) ? values.filter(item => item !== value) : [...values, value];

  return <form className="document demand-filters" onSubmit={submit} aria-busy={loading}>
    <h2>Основание адаптации</h2>
    <fieldset disabled={loading}>
      <legend className="demand-sr-only">Режим спроса</legend>
      <div className="demand-choices">
        <label><input type="radio" name="demand-mode" checked={niche} onChange={() => update({ source: 'niche', value: '', min_token_len: 3 })} />Ниша</label>
        <label><input type="radio" name="demand-mode" checked={!niche} onChange={() => update({ source: 'id', value: '', min_token_len: 2 })} />Одна вакансия</label>
      </div>
      {niche ? <div className="demand-filter-grid">
        <label>Поисковый запрос<input value={form.search_query} maxLength={500} placeholder="Например, Go разработчик"
          onChange={event => update({ search_query: event.target.value })} /></label>
        <label>Предел выборки<input type="number" min={1} max={500} required value={form.limit || ''}
          onChange={event => update({ limit: Number(event.target.value) })} /></label>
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
          {niche && <label>Минимум вакансий на термин<input type="number" min={1} max={500} required value={form.min_df || ''}
            onChange={event => update({ min_df: Number(event.target.value) })} /></label>}
          <label>Минимальная длина слова<input type="number" min={1} max={40} required value={form.min_token_len || ''}
            onChange={event => update({ min_token_len: Number(event.target.value) })} /></label>
          {structured && <label>ID промпта извлечения<input type="number" min={1} max={4294967295} placeholder="Последнее извлечение" value={form.prompt_id ?? ''}
            onChange={event => update({ prompt_id: event.target.value ? Number(event.target.value) : null })} /></label>}
        </div>
      </details>
      <button className="demand-primary" type="submit">{niche ? 'Рассчитать выборку' : 'Проверить вакансию'}</button>
    </fieldset>
  </form>;
}
