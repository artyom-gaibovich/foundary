import { useState, type FormEvent } from 'react';
import type { Entity, ResumeBody, Status } from '../resumes/model';
import { gateLabels } from '../resumes/model';
import { type Adaptation, type Context, type Review, valuesText } from './model';

type Structure = Context['snapshot']['body']['definition'];
type Target = { entity: Entity; field: string; label: string; list: boolean };
type Refinement = { entity_id: string; field: string; method: 'manual' | 'agent'; reason: string; value?: string | string[] };

function Preview({ document, structure }: { document: ResumeBody; structure: Structure }) {
  const entities = new Map(document.entities.map(item => [item.id, item]));
  function entry(id: string) {
    const entity = entities.get(id);
    if (!entity) return null;
    return <div className="adapt-preview-entry" key={id}>
      {structure.types[entity.type]?.fields.map(field => {
        const value = entity.values[field.key];
        if (value === undefined) return null;
        if (field.type === 'children' && Array.isArray(value)) return <div key={field.key} className="adapt-preview-children">{value.map(entry)}</div>;
        const displayed = field.type === 'reference' && Array.isArray(value) ? value.map(ref => {
          const linked = entities.get(ref);
          return linked ? Object.values(linked.values).find(item => typeof item === 'string') ?? ref : ref;
        }) : value;
        return <p key={field.key}><strong>{field.label}</strong><span>{valuesText(displayed)}</span></p>;
      })}
    </div>;
  }
  return <details className="adapt-fold"><summary>Полный предпросмотр</summary>
    {structure.sections.map(section => <section key={section.key}>
      <h3>{section.label}</h3>{document.sections[section.key]?.length ? document.sections[section.key].map(entry) : <p className="muted">Раздел пуст.</p>}
    </section>)}
  </details>;
}

function targets(document: ResumeBody, structure: Structure): Target[] {
  const experience = structure.bindings.experience?.split('.')[0];
  const byId = new Map(document.entities.map(entity => [entity.id, entity]));
  const experienceIds = new Set<string>();
  const pending = document.entities.filter(entity => entity.type === experience);
  while (pending.length) {
    const entity = pending.pop()!;
    if (experienceIds.has(entity.id)) continue;
    experienceIds.add(entity.id);
    for (const field of structure.types[entity.type]?.fields ?? []) {
      const value = entity.values[field.key];
      if (field.type === 'children' && Array.isArray(value)) for (const id of value) {
        const child = byId.get(id);
        if (child) pending.push(child);
      }
    }
  }
  return document.entities.flatMap(entity => structure.types[entity.type]?.fields.flatMap(field => {
    if (!['text', 'text_list'].includes(field.type)) return [];
    const path = `${entity.type}.${field.key}`;
    const selectable = [structure.bindings.summary, structure.bindings.professional_skills].includes(path)
      || experienceIds.has(entity.id) && (path === structure.bindings.achievements || ['description', 'technologies'].includes(field.key));
    return selectable ? [{ entity, field: field.key, label: field.label, list: field.type === 'text_list' }] : [];
  }) ?? []);
}

function RefinementForm({ document, structure, pending, submit }: { document: ResumeBody; structure: Structure; pending: boolean; submit: (value: Refinement) => void }) {
  const [target, select] = useState('');
  const [method, setMethod] = useState<'manual' | 'agent'>('manual');
  const [text, setText] = useState('');
  const [reason, setReason] = useState('');
  const options = targets(document, structure);
  if (!options.length) return null;
  const chosen = target === '' ? undefined : options[Number(target)];
  function send(event: FormEvent) {
    event.preventDefault();
    if (!chosen || !reason.trim()) return;
    const value = chosen.list ? text.split('\n').map(item => item.trim()).filter(Boolean) : text;
    submit({ entity_id: chosen.entity.id, field: chosen.field, method, reason: reason.trim(), ...(method === 'manual' ? { value } : {}) });
  }
  return <details className="adapt-fold"><summary>Доработать один элемент</summary>
    <form className="adapt-inline" onSubmit={send}>
      <label>Поле<select value={target} required onChange={event => {
        const index = event.target.value;
        select(index);
        const field = options[Number(index)];
        setText(index !== '' && field ? valuesText(field.entity.values[field.field] ?? '') : '');
      }}><option value="">Выберите поле резюме</option>
        {options.map(({ entity, field, label }, index) => <option key={`${entity.id}.${field}`} value={index}>
          {label} · {valuesText(entity.values[field]).replaceAll('\n', ', ').slice(0, 125)}
        </option>)}
      </select></label>
      <label>Способ<select value={method} onChange={event => setMethod(event.target.value as 'manual' | 'agent')}>
        <option value="manual">Ручная правка</option><option value="agent">Доработка исполнителем</option>
      </select></label>
      {method === 'manual' && <label>Новая формулировка{chosen?.list ? ' · По одному значению в строке' : ''}
        <textarea rows={5} maxLength={20_000} value={text} onChange={event => setText(event.target.value)} /></label>}
      <label>{method === 'manual' ? 'Причина правки' : 'Задание исполнителю'}
        <textarea required maxLength={2000} value={reason} onChange={event => setReason(event.target.value)} /></label>
      <button type="submit" disabled={pending || !chosen || !reason.trim()}>{method === 'manual' ? 'Проверить правку' : 'Подготовить точечную доработку'}</button>
    </form>
  </details>;
}

const categories: Record<string, string> = { skills: 'Навыки', experience: 'Опыт', wording: 'Формулировка', facts: 'Факты' };

export function ResultPanel({ review, operation, context, pending, submitReview, refine }: {
  review: Review; operation: Adaptation; context?: Context; pending: boolean;
  submitReview: (status: Status, reason: string) => void; refine: (value: Refinement) => void;
}) {
  const [status, setStatus] = useState<Status>('pass');
  const [reason, setReason] = useState('');
  const { body, human } = review;
  const stage = operation.stages[0];
  const document = stage.result?.payload.document;
  const plan = stage.input.plan;
  const structure = context?.snapshot.body.definition;
  const canRefine = Boolean(body.status !== 'fail' && (operation.actions.includes('accept') || operation.acceptance?.status === 'delivered'));
  return <section aria-labelledby="adapt-result">
    <h2 id="adapt-result">Проверка и сравнение</h2>
    <p className={`notice ${body.status === 'fail' ? 'error' : ''}`} role="status">Автоматические проверки · {gateLabels[body.status]}</p>
    {body.findings.length > 0 && <ul className="adapt-terms">{body.findings.map((item, index) => <li key={index}>
      <strong className={item.severity === 'fail' ? 'error' : ''}>{item.rule_id}</strong> · {item.message}
    </li>)}</ul>}
    {body.additions.length > 0 && <details className="adapt-fold" open><summary>Дополнения <span>{body.additions.length}</span></summary>
      <ul>{body.additions.map(item => <li key={`${item.term}-${item.entity_id}-${item.field}`}>
        {item.term} · {item.field} · {item.kind === 'overreach' ? 'Сверх подтверждённого опыта' : 'Подтверждено кандидатом'}
      </li>)}</ul>
    </details>}
    {body.semantic.length > 0 && <details className="adapt-fold"><summary>Смысловые оценки исполнителя</summary>
      <ul className="adapt-terms">{body.semantic.map(item => <li key={item.rule_id}>
        <strong>{item.rule_id} · {gateLabels[item.status]}</strong><p>{item.message ?? 'Оценка отсутствует'} · Непроверенный вывод модели</p>
      </li>)}</ul>
    </details>}
    <details className="adapt-fold" open><summary>Что изменилось <span>{body.changes.length}</span></summary>
      {body.changes.length === 0 && <p className="muted">Содержание совпадает с исходной версией.</p>}
      {body.changes.map((change, index) => {
        const type = document?.entities.find(entity => entity.id === change.entity_id)?.type;
        const field = type && structure?.types[type]?.fields.find(item => item.key === change.field)?.label;
        const headline = plan.headline?.entity_id === change.entity_id && plan.headline.field === change.field;
        const jobTitle = plan.job_titles?.some(item => item.entity_id === change.entity_id && item.field === change.field
          && item.after === change.after);
        return <article className="adapt-change" key={`${change.entity_id}-${change.field}-${index}`}>
          <h3>{headline ? 'Заголовок резюме' : jobTitle ? 'Должность в опыте' : categories[change.category] ?? change.category}
            {!headline && !jobTitle && change.field ? ` · ${field || change.field}` : ''}</h3>
          {jobTitle && <p className="adapt-warning">Переформулировка · Overreach</p>}
          <div className="adapt-diff"><div><strong>Было</strong><p>{valuesText(change.before)}</p></div>
            <div><strong>Стало</strong><p>{valuesText(change.after)}</p></div></div>
          <p className="muted">{change.origin === 'manual' ? 'Ручная правка' : change.origin === 'plan' ? 'По плану' : 'Формулировка исполнителя'}
            {change.plan_terms.length > 0 && ` · ${change.plan_terms.join(', ')}`}
            {change.evidence_refs.length ? ` · Источники: ${change.evidence_refs.map(item => item.field).join(', ')}` : ' · Подтверждающая ссылка отсутствует'}</p>
          {change.rule_refs.length > 0 && <p className="muted">Правила · {change.rule_refs.join(', ')}</p>}
          {change.model_explanation && <p>Предположение исполнителя · {change.model_explanation.text}</p>}
        </article>;
      })}
    </details>
    <details className="adapt-fold"><summary>Покрытие после генерации</summary>
      <ul>{body.coverage.map((item, index) => <li key={`${item.term}-${index}`}>{item.term} · {item.covered ? 'Совпадение слов' : 'Пробел'}</li>)}</ul>
    </details>
    {document && structure && body.status !== 'fail' && <Preview document={document} structure={structure} />}
    {human && <p className="notice" role="status">Ручная проверка · {gateLabels[human.status]}<br />{human.reason}</p>}
    {!human && operation.actions.includes('accept') && body.status !== 'fail' && Object.keys(body.human_rules).length > 0 &&
      <form id="adapt-human-review" className="adapt-inline" onSubmit={event => { event.preventDefault(); if (reason.trim()) submitReview(status, reason.trim()); }}>
        <h3>Ручная проверка</h3><ul>{Object.entries(body.human_rules).map(([key, statement]) => <li key={key}>{statement}</li>)}</ul>
        <label>Решение<select value={status} onChange={event => setStatus(event.target.value as Status)}>
          <option value="pass">Проверено</option><option value="weak">Есть ограничения</option><option value="fail">Проверка не пройдена</option>
        </select></label>
        <label>Обоснование<textarea required maxLength={2000} value={reason} onChange={event => setReason(event.target.value)} /></label>
        <button type="submit" disabled={pending || !reason.trim()}>Сохранить проверку</button>
      </form>}
    {canRefine && document && structure && <RefinementForm document={document} structure={structure} pending={pending} submit={refine} />}
  </section>;
}
