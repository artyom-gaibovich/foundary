import { useId, useState, type FormEvent } from 'react';
import { gateLabels, type Finding, type Report, type Rule, type Status } from './model';

const statusOptions: Record<Status, string> = { pass: 'Пройдено', weak: 'Есть ограничения', fail: 'Не пройдено' };

export function ReportView({ title, report, actionFor }: {
  title: string; report?: Report;
  actionFor?: (finding: Finding) => { label: string; context?: string; open: () => void } | undefined;
}) {
  const findings = report?.body.findings ?? [];
  const groups = [
    { title: 'Исправить перед принятием', entries: findings.filter(item => item.severity === 'fail') },
    { title: 'Рекомендации', entries: findings.filter(item => item.severity === 'weak') },
    { title: 'Что проверено', entries: findings.filter(item => item.severity === 'pass') },
  ];
  return <section className="resume-report">
    <div className="resume-panel-heading">
      <h3>{title}</h3>
      {report && <span className={`resume-gate ${report.body.status}`}>{gateLabels[report.body.status]}</span>}
    </div>
    {!report && <p className="muted">Проверка ожидается.</p>}
    {report && <>
      {report.body.executor && <p className="muted">Модель {report.body.executor.model}</p>}
      {report.body.scores && <ul className="resume-scores">{Object.entries(report.body.scores).map(([rule, score]) =>
        <li key={rule}><span>{rule}</span><span>{statusOptions[score]}</span></li>)}</ul>}
      {findings.length > 0 ? groups.filter(group => group.entries.length).map(group => <div className="resume-finding-group" key={group.title}>
        <h4>{group.title}</h4>
        <ul className="resume-findings">{group.entries.map((item, index) => {
          const action = actionFor?.(item);
          const message = item.rule_id === 'CR-002'
            ? item.message.replace('Дубли-ключевики в навыках:', 'В списке похожие навыки:')
            : item.message;
          return <li key={index}>
            <div><p>{message}</p>{action?.context && <small>{action.context}</small>}</div>
            {action && <button type="button" className={item.severity === 'fail' ? 'resume-primary' : undefined}
              onClick={action.open}>{action.label}</button>}
          </li>;
        })}</ul>
      </div>)
        : !report.body.scores && <p className="muted">Замечаний нет.</p>}
    </>}
  </section>;
}

export type HumanReport = {
  scores: { rule_id: string; status: Status }[];
  findings: { rule_id: string; message: string }[];
};

export function HumanReview({ rules, save, busy }: {
  rules: Rule[]; save: (report: HumanReport) => void; busy: boolean;
}) {
  const [ratings, setRatings] = useState<Record<string, Status | ''>>({});
  const [notes, setNotes] = useState<Record<string, string>>({});
  const id = useId();
  const valid = rules.every(rule => ratings[rule.rule_id] &&
    (ratings[rule.rule_id] === 'pass' || notes[rule.rule_id]?.trim()));

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!valid) return;
    save({
      scores: rules.map(rule => ({ rule_id: rule.rule_id, status: ratings[rule.rule_id] as Status })),
      findings: rules.filter(rule => notes[rule.rule_id]?.trim())
        .map(rule => ({ rule_id: rule.rule_id, message: notes[rule.rule_id].trim() })),
    });
  }

  return <form className="resume-form" onSubmit={submit}>
    {rules.map(rule => <fieldset className="resume-review-rule" key={rule.rule_id}>
      <legend>{rule.rule_id}</legend>
      <p>{rule.statement}</p>
      <div className="resume-control">
        <label htmlFor={`${id}-rating-${rule.rule_id}`}>Оценка</label>
        <select id={`${id}-rating-${rule.rule_id}`} required value={ratings[rule.rule_id] ?? ''}
          onChange={event => setRatings({ ...ratings, [rule.rule_id]: event.target.value as Status | '' })}>
          <option value="">Выберите оценку</option>
          {Object.entries(statusOptions).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
      </div>
      <div className="resume-control">
        <label htmlFor={`${id}-note-${rule.rule_id}`}>Замечание</label>
        <textarea id={`${id}-note-${rule.rule_id}`} rows={3} maxLength={2000} required={ratings[rule.rule_id] === 'weak' || ratings[rule.rule_id] === 'fail'}
          value={notes[rule.rule_id] ?? ''} onChange={event => setNotes({ ...notes, [rule.rule_id]: event.target.value })} />
      </div>
    </fieldset>)}
    <div className="resume-actions"><button type="submit" disabled={busy || !valid}>Сохранить ручную проверку</button></div>
  </form>;
}
