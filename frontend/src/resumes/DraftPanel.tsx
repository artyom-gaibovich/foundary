import { useMemo, useState, type FormEvent } from 'react';
import { HumanReview, ReportView, type HumanReport } from './InputReview';
import { ResumeFields, type EditableResume } from './ResumeFields';
import { ExecutorSelect, OperationState } from './SourcePanel';
import { gateLabels, importUrl, post, running, type Connection, type Draft, type Source } from './model';

export function DraftPanel({ draft, source, connections, revision, changed, next, accepted, sourceBack, onDirty }: {
  draft: Draft; source?: Source; connections: Connection[]; revision: number; changed: () => void;
  next: (id: string) => void; accepted: (version: string) => void; sourceBack: () => void; onDirty: (dirty: boolean) => void;
}) {
  const [edit, setEdit] = useState<EditableResume>();
  const [clarified, setClarified] = useState<string[]>([]);
  const [candidateConfirmation, setCandidateConfirmation] = useState('');
  const [executor, setExecutor] = useState('');
  const [tab, setTab] = useState<'contents' | 'review'>('contents');
  const [confirmed, setConfirmed] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [submitted, setSubmitted] = useState<string>();
  const path = `${importUrl}/drafts/${draft.draft_id}`;
  const modelRules = draft.rules.filter(rule => rule.method === 'llm' || rule.method === 'mixed');
  const humanRules = draft.rules.filter(rule => rule.method === 'human');
  const operation = draft.operations[0];
  const inFlight = (operation && running(operation.status)) || (submitted && !draft.operations.some(entry => entry.operation_id === submitted));
  const closed = Boolean(draft.accepted || draft.successor_id);
  const sourceRefs = useMemo(() => new Map(draft.document.entities.map(entity => [entity.id, entity.source_refs])), [draft.document.entities]);
  const gate = draft.gate;
  const reviewedWeak = confirmed === draft.review_hash;
  const eligible = gate === 'pass' || gate === 'weak' && reviewedWeak;
  const ready = (gate === 'pass' || gate === 'weak') && !closed;
  const extraction = source?.extraction;
  const parseOperation = source?.operations?.find(entry => entry.draft_id === draft.draft_id && entry.operation_type === 'resume_import_parse');

  function beginEdit() {
    const entities = draft.document.entities.map(({ id, type, values }) => ({ id, type, values }));
    setEdit({ sections: draft.document.sections, entities });
    setClarified([]);
    setCandidateConfirmation('');
    setError('');
    setTab('contents');
  }

  function cancelEdit() {
    setEdit(undefined);
    setClarified([]);
    setCandidateConfirmation('');
    setError('');
    onDirty(false);
  }

  async function act<T>(suffix: string, body: unknown, done: (value: T) => void) {
    setBusy(true);
    setError('');
    try {
      const result = await post<T>(path + suffix, body);
      done(result);
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setBusy(false);
    }
  }

  function save(event: FormEvent) {
    event.preventDefault();
    if (!edit) return;
    void act<{ draft_id: string }>('/revisions', { ...edit, clarified_questions: clarified,
      candidate_confirmation: candidateConfirmation.trim() || null }, result => {
      onDirty(false);
      next(result.draft_id);
    });
  }

  function startReview(event: FormEvent) {
    event.preventDefault();
    if (!executor || inFlight) return;
    void act<{ operation_id: string }>('/reviews', { connection_id: executor, request_id: crypto.randomUUID() },
      result => { setSubmitted(result.operation_id); changed(); });
  }

  function recordHuman(report: HumanReport) {
    void act('/human-review', { ...report, report_id: crypto.randomUUID() }, changed);
  }

  function accept() {
    void act<{ version_id: string }>('/accept', {
      decision_id: crypto.randomUUID(), reason: 'Принята проверенная исходная редакция',
      review_hash: draft.review_hash, acknowledge_weak: reviewedWeak,
    }, result => accepted(result.version_id));
  }

  return <div className="resume-work">
    <section className="resume-panel resume-review-workspace">
      <div className="resume-panel-heading">
        <div><h2>{draft.accepted ? 'Принятая исходная версия' : 'Распознанные сведения'}</h2>
          <p className="muted">{draft.definition.label}{source && ` · ${source.original_name}`}</p></div>
        <span className={`resume-gate ${gate}`}>{gateLabels[gate]}</span>
      </div>
      <div className="resume-actions resume-draft-actions">
        {draft.source_artifact_id && <button type="button" onClick={sourceBack}>Открыть источник</button>}
        {draft.successor_id && <button type="button" onClick={() => next(draft.successor_id!)}>Открыть новую редакцию</button>}
        {!edit && !draft.successor_id && <button type="button" onClick={beginEdit}>Уточнить сведения</button>}
      </div>
      {error && <p className="notice error" role="alert">{error}</p>}
      <nav className="resume-views" aria-label="Редакция резюме">
        <button type="button" aria-current={tab === 'contents' ? 'page' : undefined} onClick={() => setTab('contents')}>Сведения</button>
        <button type="button" aria-current={tab === 'review' ? 'page' : undefined} disabled={Boolean(edit)}
          onClick={() => setTab('review')}>Входная проверка</button>
      </nav>
      {tab === 'contents' && <form onSubmit={save}>
        {(draft.questions.length > 0 || draft.gaps.length > 0) && <section className="resume-questions">
          <h3>Вопросы и пробелы</h3>
          <ul>{draft.questions.map(question => <li key={question}>
            {edit ? <label className="checkbox"><input type="checkbox" checked={clarified.includes(question)}
              onChange={event => { setClarified(event.target.checked ? [...clarified, question] : clarified.filter(item => item !== question)); onDirty(true); }} />
              Уточнено · {question}</label> : question}
          </li>)}
          {draft.gaps.map((gap, index) => <li key={index}>{gap.question}</li>)}</ul>
        </section>}
        <ResumeFields definition={draft.definition} graph={edit ?? draft.document}
          change={edit ? graph => { setEdit(graph); onDirty(true); } : undefined}
          sources={draft.document.sources} sourceRefs={sourceRefs} text={extraction?.status === 'extracted' ? extraction.text : undefined} />
        {edit && <details><summary>Ответ кандидата</summary>
          <label>Текст подтверждения<textarea className="resume-input" rows={4} maxLength={2000} value={candidateConfirmation}
            onChange={event => { setCandidateConfirmation(event.target.value); onDirty(true); }} /></label>
        </details>}
        {edit && <div className="resume-actions resume-save">
          <button className="resume-primary" type="submit" disabled={busy}>{busy ? 'Сохраняем…' : 'Сохранить новую редакцию'}</button>
          <button type="button" disabled={busy} onClick={cancelEdit}>Отменить правки</button>
        </div>}
        {!edit && !closed && <div className="resume-actions resume-save">
          <button className="resume-primary" type="button" onClick={() => setTab('review')}>Перейти к входной проверке</button>
        </div>}
        {!edit && parseOperation?.status === 'waiting_decision' && <OperationState operation={parseOperation} revision={revision}
          changed={changed} confirm="Подтвердить просмотр разбора" />}
      </form>}
      {tab === 'review' && <div className="resume-reports">
        {gate === 'fail' && <p className="notice error" role="status">Адаптация заблокирована. Уточните сведения, затем проверьте новую редакцию.</p>}
        {gate === 'not_run' && <p className="muted">Завершите предусмотренные для этой структуры проверки.</p>}
        <ReportView title="Структурная проверка" report={draft.reports.deterministic} />
        {modelRules.length > 0 && <div>
          <ReportView title="Смысловая оценка модели" report={draft.reports.llm} />
          {operation && <OperationState key={operation.operation_id} operation={operation} revision={revision} changed={changed}
            confirm="Подтвердить просмотр отчёта" />}
          {!closed && !inFlight && <form className="resume-form" onSubmit={startReview}>
            <ExecutorSelect connections={connections} selected={executor} select={setExecutor} />
            <div className="resume-actions"><button type="submit" disabled={!executor || busy}>
              {draft.reports.llm ? 'Запустить новую смысловую оценку' : 'Запустить смысловую проверку'}
            </button></div>
          </form>}
          {inFlight && !operation && <p role="status">Проверка в очереди…</p>}
        </div>}
        {humanRules.length > 0 && <div>
          <ReportView title="Ручная оценка оператора" report={draft.reports.human} />
          {!closed && <details open={!draft.reports.human}><summary>{draft.reports.human ? 'Уточнить ручную оценку' : 'Оценить сведения'}</summary>
            <HumanReview rules={humanRules} busy={busy} save={recordHuman} />
          </details>}
        </div>}
        {ready && <div className="resume-accept">
          {gate === 'weak' && <label className="checkbox">
            <input type="checkbox" checked={reviewedWeak} onChange={event => setConfirmed(event.target.checked ? draft.review_hash : '')} />
            Ознакомился с ограничениями этой редакции
          </label>}
          <button className="resume-primary" type="button" disabled={!eligible || busy || Boolean(inFlight)} onClick={accept}>
            {busy ? 'Принимаем редакцию…' : 'Принять исходную версию'}
          </button>
        </div>}
      </div>}
    </section>
  </div>;
}
