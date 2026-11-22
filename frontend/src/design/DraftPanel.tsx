import { useEffect, useState } from 'react';
import { DocumentPreview } from '../settings/Examples';
import { ErrorNotice } from '../settings/controls';
import { detectors, dimensions, isProfession, methods, type Dimension, type History, type Profession, type Rule } from '../settings/model';
import { changes, proposalParts, request, timeLabel, waiting, workspacePath, type Report, type Session, type Turn } from './model';

export type Tab = 'structure' | 'rules' | 'examples' | 'comparison' | 'history';
const tabs: [Tab, string][] = [
  ['structure', 'Структура'], ['rules', 'Правила'], ['examples', 'Примеры'], ['comparison', 'Сравнение'], ['history', 'История'],
];

function Structure({ body }: { body: Profession }) {
  const { structure, dictionary } = body;
  return <>
    <h3>{structure.label}</h3>
    <ol className="design-rows">{structure.sections.map(section => <li key={section.key}>
      <details>
        <summary>{section.label} <small>{section.repeatable ? 'Повторяемый' : 'Одиночный'}{section.required ? ' · Обязательный' : ''}</small></summary>
        <ul>{structure.types[section.entity_type].fields.map(field => <li key={field.key}>
          {field.label} <small>{field.target_type ? `Связь с ${field.target_type}` : field.type}{field.required ? ' · Обязательное поле' : ''}</small>
        </li>)}</ul>
      </details>
    </li>)}</ol>
    {dictionary.length > 0 && <details><summary>Словарь · {dictionary.length}</summary>
      <dl>{dictionary.map(entry => <div key={entry.term}><dt>{entry.term}</dt><dd>{entry.aliases.join(', ') || 'Без вариантов'}</dd></div>)}</dl>
    </details>}
  </>;
}

function RuleDetails({ rule }: { rule: Rule }) {
  const scope = Object.entries(rule.scope) as [Dimension, string[]][];
  return <li>
    <details><summary>{rule.rule_id} <small>{methods[rule.check_method]} · {rule.active ? rule.severity === 'required' ? 'Обязательное' : 'Рекомендация' : 'Отключено'}</small></summary>
      <p>{rule.statement}</p><p className="muted">{rule.purpose}</p>
      {rule.detector && <p>{detectors[rule.detector]}</p>}
      {scope.length ? <dl>{scope.map(([dimension, values]) => <div key={dimension}><dt>{dimensions[dimension]}</dt><dd>{values.join(', ')}</dd></div>)}</dl>
        : <p className="muted">Применимость без дополнительных условий</p>}
      {rule.examples.length > 0 && <ul>{rule.examples.map(example => <li key={example}>{example}</li>)}</ul>}
    </details>
  </li>;
}

function Rules({ body }: { body: Profession }) {
  return <>
    {body.rules.length ? <ul className="design-rows">{body.rules.map(rule => <RuleDetails key={rule.revision_id} rule={rule} />)}</ul>
      : <p className="muted">У направления пока нет собственных правил.</p>}
    {body.structure.checks.length > 0 && <details>
      <summary>Проверки структуры</summary>
      <ul>{body.structure.checks.map((check, index) => <li key={index}>{check.rule_id} · {methods[check.method]}</li>)}</ul>
    </details>}
  </>;
}

function Examples({ body }: { body: Profession }) {
  return body.examples.length ? <ul className="design-rows">{body.examples.map(example => <li key={example.document.document_id}>
    <details><summary>{example.label}</summary><DocumentPreview structure={body.structure} document={example.document} /></details>
  </li>)}</ul> : <p className="muted">Синтетических примеров пока нет.</p>;
}

const comparisonSections: [string, keyof Profession][] = [
  ['definition', 'structure'], ['rules', 'rules'], ['examples', 'examples'], ['dictionary', 'dictionary'], ['parent_id', 'parent_id'],
];

function Difference({ report }: { report: Report }) {
  const changed = comparisonSections.filter(([, field]) => JSON.stringify(report.before?.[field]) !== JSON.stringify(report.after[field]));
  if (!changed.length) return <p className="muted">Содержимое черновика совпадает.</p>;
  return <div className="design-differences">{changed.map(([key, field]) => <details key={key} open={key === 'definition'}>
    <summary>{changes[key]}</summary>
    <div className="design-compare">
      {([['Было', report.before], ['Предложено', report.after]] as const).map(([title, body]) => <div key={title}>
        <h4>{title}</h4>
        {!body ? <p className="muted">Черновика ещё нет</p> :
          field === 'structure' ? <Structure body={body} /> : field === 'rules' ? <Rules body={body} /> :
            field === 'examples' ? <Examples body={body} /> :
              field === 'dictionary' ? <ul>{body.dictionary.map(entry => <li key={entry.term}>{entry.term} · {entry.aliases.join(', ')}</li>)}</ul> :
                <p>{body.parent_id ?? 'Без родительского направления'}</p>}
      </div>)}
    </div>
    <details className="design-data"><summary>Данные для точного сравнения</summary>
      <div className="design-compare">
        <pre aria-label="Было">{JSON.stringify(report.before?.[field] ?? null, null, 2)}</pre>
        <pre aria-label="Предложено">{JSON.stringify(report.after[field], null, 2)}</pre>
      </div>
    </details>
  </details>)}</div>;
}

function HistoryList({ session, restore, busy }: { session: Session; restore: (entry: History) => void; busy: boolean }) {
  const [history, setHistory] = useState<History[]>();
  const [error, setError] = useState<Error>();
  const [retry, setRetry] = useState(0);
  const revision = session.workspace?.latest_revision_id;
  useEffect(() => {
    if (!revision) return;
    const controller = new AbortController();
    setError(undefined);
    request<{ revisions: History[] }>(workspacePath(session.definition_id) + '/history', undefined, controller.signal)
      .then(value => setHistory(value.revisions)).catch(problem => { if (!controller.signal.aborted) setError(problem); });
    return () => controller.abort();
  }, [session.definition_id, revision, retry]);
  if (!revision) return <p className="muted">История появится после первого сохранения.</p>;
  if (error) return <ErrorNotice error={error} retry={() => setRetry(value => value + 1)} />;
  if (!history) return <p role="status">Загружаем редакции…</p>;
  return <ol className="design-history">{history.map((entry, index) => <li key={entry.revision_id}>
    <strong>{`Редакция ${history.length - index} · ${entry.stage === 'active' ? 'Утверждение' : 'Черновик'}`}</strong>
    {entry.revision_id === session.workspace?.active_revision_id && <span className="design-current">Действует</span>}
    {entry.restored_from && <span className="design-current">Восстановлена</span>}
    <p className="muted">{entry.actor === 'local_operator' ? 'Оператор' : entry.actor} · <time dateTime={entry.created_at}>{timeLabel(entry.created_at)}</time></p>
    <p>{entry.reason}</p>
    {isProfession(entry.body) && <details><summary>Содержимое редакции</summary><Structure body={entry.body} /><Rules body={entry.body} /></details>}
    {entry.revision_id !== session.workspace?.active_revision_id &&
      <button type="button" disabled={busy} onClick={() => restore(entry)}>Восстановить как новую редакцию</button>}
  </li>)}</ol>;
}

type Props = {
  session: Session; tab: Tab; changeTab: (tab: Tab) => void; turn?: Turn; busy: boolean;
  result?: { report: Report; operationId: string | null; revision: string | null };
  error?: Error; check: (turn?: Turn) => void; decide: (turn: Turn, action: 'accept' | 'reject') => void;
  approve: () => void; restore: (entry: History) => void; edit: () => void;
};

export function DraftPanel({ session, tab, changeTab, turn, busy, result, error, check, decide, approve, restore, edit }: Props) {
  const latest = session.workspace?.latest;
  const body = latest?.body && isProfession(latest.body) ? latest.body : null;
  const active = session.workspace?.active;
  const proposal = waiting(turn) ? turn?.proposal : null;
  const report = result?.report;
  const proposalReport = report && result?.operationId === turn?.operation_id ? report : undefined;
  const draftReport = report && result?.operationId === null ? report : undefined;
  const reviewable = (value?: Report) => value && value.findings.every(finding => finding.code === 'SEMANTIC_REVIEW_REQUIRED');
  const stale = proposal && proposal.expected_revision_id !== (latest?.revision_id ?? null);

  return <section className="design-pane design-draft" aria-labelledby="draft-heading">
    <header className="design-pane-header"><h2 id="draft-heading">Черновик направления</h2>
      {latest && <button type="button" className="design-quiet" onClick={edit}>Открыть редактор</button>}
    </header>
    <nav className="settings-tabs design-tabs" aria-label="Материалы направления">
      {tabs.map(([key, label]) => <button type="button" key={key} aria-current={tab === key ? 'page' : undefined} onClick={() => changeTab(key)}>{label}</button>)}
    </nav>
    <div className="design-draft-body">
      {tab === 'history' && <HistoryList session={session} restore={restore} busy={busy} />}
      {tab === 'structure' && (body ? <Structure body={body} /> : <p className="muted">Структура появится после принятия первого предложения.</p>)}
      {tab === 'rules' && (body ? <Rules body={body} /> : <p className="muted">Карточки правил появятся в черновике.</p>)}
      {tab === 'examples' && (body ? <Examples body={body} /> : <p className="muted">Добавьте примеры в ходе интервью.</p>)}
      {tab === 'comparison' && <>
        {!proposal && <p className="muted">Нет предложения, ожидающего решения.</p>}
        {proposal && turn && <>
          <p>Предложены изменения. {proposalParts(proposal.changes).join(' · ')}</p>
          {stale && <div className="design-alert" role="alert">
            <strong>Черновик изменился после подготовки предложения.</strong>
            <p>Базовая редакция · {proposal.expected_revision_id ?? 'Первый черновик'}</p>
            <p>Текущая редакция · {latest?.revision_id ?? 'Первый черновик'}</p>
            <p>Отклоните предложение и продолжите разговор с актуальными настройками.</p>
          </div>}
          {!stale && proposalReport && <><CheckReport report={proposalReport} /><Difference report={proposalReport} /></>}
          <div className="design-actions">
            <button type="button" disabled={busy || Boolean(stale)} onClick={() => check(turn)}>Проверить предложение</button>
            <button type="button" disabled={busy} onClick={() => decide(turn, 'reject')}>Отклонить</button>
            <button type="button" className="settings-primary" disabled={busy || Boolean(stale) || !reviewable(proposalReport)}
              onClick={() => decide(turn, 'accept')}>Принять в черновик</button>
          </div>
        </>}
      </>}
      {error && <ErrorNotice error={error} />}
    </div>
    <footer className="design-draft-footer">
      <p className="muted">{latest?.stage === 'active' ? 'Утверждённая редакция действует.' : active ? 'Действующая редакция сохранена отдельно.' : 'Активная редакция появится после утверждения.'}</p>
      {draftReport && <CheckReport report={draftReport} />}
      {latest?.stage === 'draft' && <div className="design-actions">
        <button type="button" disabled={busy} onClick={() => check()}>Проверить черновик</button>
        <button type="button" className="settings-primary" disabled={busy || !reviewable(draftReport)} onClick={approve}>Утвердить направление</button>
      </div>}
    </footer>
  </section>;
}

function CheckReport({ report }: { report: Report }) {
  return <section className="design-report" aria-label="Результат проверки">
    {report.can_apply ? <p role="status">Проверка пройдена · примеров проверено {report.examples_checked}</p> :
      <ul>{report.findings.map((finding, index) => <li key={index}>
        <strong>{finding.rule_ids.join(' · ')}</strong> {finding.reason}
      </li>)}</ul>}
    {Boolean(report.methods.length) && <details><summary>Способы проверки</summary>
      <ul>{report.methods.map((row, index) => <li key={index}>{row.rule_id} · {methods[row.method]}</li>)}</ul>
    </details>}
  </section>;
}
