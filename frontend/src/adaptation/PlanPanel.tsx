import { useState, type FormEvent } from 'react';
import { post, useResource } from '../resumes/model';
import { adaptationUrl, operationUrl, policies, profiles, type Adaptation, type Evidence, type Plan, type Term } from './model';

const labels: Record<string, string> = {
  key_skills: 'Ключевые навыки', requirements: 'Требования', responsibilities: 'Обязанности',
  nice_to_have: 'Будет плюсом', description: 'Описание вакансии',
};

function EvidenceForm({ plan, term, submit, pending }: { plan: Plan; term: Term; submit: (value: Evidence) => void; pending: boolean }) {
  const [index, setIndex] = useState('');
  const [reason, setReason] = useState('');
  const item = index === '' ? undefined : plan.evidence_locations[Number(index)];
  const confirm = (event: FormEvent) => {
    event.preventDefault();
    if (item && reason.trim()) submit({ entity_id: item.entity_id, field: item.field, term: term.term, reason: reason.trim() });
  };
  return <form className="adapt-inline" onSubmit={confirm}>
    <label>Сведения из исходной версии<select required value={index} onChange={event => setIndex(event.target.value)}>
      <option value="">Выберите элемент опыта</option>
      {plan.evidence_locations.map((entry, position) => <option value={position} key={`${entry.entity_id}.${entry.field}`}>
        {entry.values.join(', ').slice(0, 160)}
      </option>)}
    </select></label>
    {item && <p>{item.values.join(', ')}</p>}
    <label>Основание связи<textarea required maxLength={2000} value={reason} onChange={event => setReason(event.target.value)} /></label>
    <button type="submit" disabled={pending || !item || !reason.trim()}>Уточнить связь и пересобрать план</button>
  </form>;
}

function Terms({ title, entries, plan, evidence, pending }: { title: string; entries: Term[]; plan: Plan; evidence?: (value: Evidence) => void; pending: boolean }) {
  return <details className="adapt-fold">
    <summary>{title} <span>{entries.length}</span></summary>
    {entries.length ? <ul className="adapt-terms">{entries.map(entry => <li key={`${entry.channel}-${entry.term}`}>
      <div className="adapt-cluster"><strong>{entry.term}</strong><span className="muted">{labels[entry.source_field] ?? entry.source_field}</span></div>
      <p>{entry.lexical_match.covered ? 'Совпадение слов' : 'Совпадений слов нет'} · {entry.semantic_assessment.reason}</p>
      {entry.enrichment_kind === 'overreach' && <p className="adapt-warning">Дополнение сверх подтверждённого опыта</p>}
      {entry.enrichment_kind === 'confirmed' && <p>Дополнение подтверждено кандидатом</p>}
      <details className="adapt-term-details"><summary>Происхождение и размещение</summary>
        {entry.origins.map((origin, index) => <p key={index}>{origin.df} из {origin.denominator} · {origin.vacancy_keys.join(', ')}</p>)}
        {entry.target_field && <p>Целевое поле · {entry.target_field} · {entry.target_entity_id}</p>}
        {entry.evidence_refs.map(ref => <p key={`${ref.entity_id}.${ref.field}`}>Исходное поле · {ref.field} · {ref.source_refs.join(', ') || ref.entity_id}</p>)}
        {entry.evidence_refs.length === 0 && <p className="muted">Подтверждение опыта отсутствует.</p>}
        {evidence && plan.evidence_locations.length > 0 && entry.semantic_assessment.status !== 'supported' &&
          <EvidenceForm plan={plan} term={entry} submit={evidence} pending={pending} />}
      </details>
    </li>)}</ul> : <p className="muted">Терминов нет.</p>}
  </details>;
}

function JobTitles({ plan, pending }: { plan: Plan; pending: boolean }) {
  const saved = plan.job_titles ?? [];
  const [titles, setTitles] = useState<Record<string, string>>(() => Object.fromEntries(saved.map(item => [item.entity_id, item.after])));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const operation = useResource<Adaptation>(plan.operation_id ? operationUrl(plan.operation_id) : undefined, Number(pending));
  const editable = operation.value?.actions.includes('approve');
  const options = plan.job_options ?? [];
  const edits = Object.fromEntries(options.flatMap(item => {
    const title = titles[item.entity_id]?.trim();
    return title && title !== item.title ? [[item.entity_id, title]] : [];
  }));
  const changed = saved.length !== Object.keys(edits).length || saved.some(item => edits[item.entity_id] !== item.after);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!plan.operation_id || !operation.value || !editable || !changed || pending || saving) return;
    setSaving(true);
    setError('');
    try {
      const next = await post<Adaptation>(`${adaptationUrl}/${plan.operation_id}/job-titles`, {
        expected_revision: operation.value.revision, titles: edits,
      });
      const url = new URL(location.href);
      url.searchParams.set('operation', next.operation_id);
      url.searchParams.set('source', plan.base_version_id);
      location.assign(url);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Повторите сохранение формулировок.');
      setSaving(false);
    }
  }

  if (!saved.length && !editable && !operation.error) return null;
  return <details className="adapt-fold" open={saved.length > 0 || undefined}>
    <summary>Должности в опыте · Overreach</summary>
    {saved.length > 0 && <ul className="adapt-terms">{saved.map(item => <li key={item.entity_id}>
      {options.find(option => option.entity_id === item.entity_id)?.company}
      <p className="adapt-warning">{item.before} → {item.after}</p>
    </li>)}</ul>}
    {operation.error && <p role="alert" className="error">{operation.error}</p>}
    {editable && <form className="adapt-inline" onSubmit={submit}>
      <p>Укажите новые формулировки для выбранных мест работы. Пустое поле сохраняет исходную должность.</p>
      {options.map(item => <label key={item.entity_id}>{[item.company, item.title].filter(Boolean).join(' · ')}
        <input value={titles[item.entity_id] ?? ''} maxLength={200} placeholder="Новая формулировка должности"
          disabled={pending || saving} onChange={event => setTitles({ ...titles, [item.entity_id]: event.target.value })} />
      </label>)}
      {error && <p role="alert" className="error">{error}</p>}
      {changed && !saving && <p role="status">Пересоберите план, чтобы включить эти правки.</p>}
      <button type="submit" disabled={pending || saving || !changed}>{saving ? 'Готовим план…' : 'Пересобрать план'}</button>
    </form>}
  </details>;
}

export function PlanPanel({ plan, evidence, pending }: { plan: Plan; evidence?: (value: Evidence) => void; pending: boolean }) {
  return <section aria-labelledby="adapt-plan">
    <h2 id="adapt-plan">План адаптации</h2>
    <p>{profiles[plan.profile as keyof typeof profiles] ?? plan.profile} · до {plan.max_skills} профессиональных навыков.</p>
    {plan.policy && <p>Политика достоверности · {policies[plan.policy as keyof typeof policies] ?? plan.policy}</p>}
    {plan.target_role && !plan.refinement && <p><strong>{plan.headline ? 'Заголовок резюме' : 'Целевая роль для саммари'}</strong>
      {' · '}{plan.headline?.before && plan.headline.before !== plan.target_role && `${plan.headline.before} → `}{plan.target_role}</p>}
    {plan.policy === 'overreach' && !plan.refinement && plan.operation_id &&
      <JobTitles key={plan.plan_id} plan={plan} pending={pending} />}
    {plan.coverage && !plan.refinement && <p className="muted">Совпадения слов · {plan.coverage.lexical_matches} · Размещения · {plan.coverage.supported} · Пробелы · {plan.coverage.gap}</p>}
    {plan.warnings.map(warning => <p key={warning} className="notice adapt-warning">{warning}</p>)}
    {plan.refinement && <p>Точечная правка · {plan.refinement.field}</p>}
    <Terms title="Канал 1 · Профессиональные навыки" entries={plan.channel1_skills} plan={plan} pending={pending} />
    <Terms title="Канал 2 · Размещения в опыте" entries={plan.channel2_terms} plan={plan} pending={pending} />
    <Terms title="Пробелы" entries={plan.gap} plan={plan} evidence={evidence} pending={pending} />
    {plan.policy === 'augment' && <><p className="muted">Сохраните ответ кандидата, примите проверенную редакцию и подготовьте план по ней. <a href={'/?version=' + plan.base_version_id}>К исходному резюме</a></p>
      <Terms title="Кандидаты на уточнение" entries={plan.candidates} plan={plan} pending={pending} /></>}
    {plan.policy === 'overreach' && <Terms title="Дополнения сверх опыта" entries={plan.inject} plan={plan} pending={pending} />}
    <details className="adapt-fold"><summary>Действующие правила <span>{plan.effective_rules.effective_rules.length}</span></summary>
      <p>{plan.profile_guidance}</p>
      <ul className="adapt-terms">{plan.effective_rules.effective_rules.map(({ rule, source }) => <li key={rule.revision_id}>
        <strong>{rule.rule_id} · {source}</strong><p>{rule.statement}</p>
      </li>)}</ul>
    </details>
  </section>;
}
