import { useMemo, useState, type FormEvent } from 'react';
import { HumanReview, ReportView, type HumanReport } from './InputReview';
import { ResumeFields, type EditableResume, type EditTarget } from './ResumeFields';
import { ExecutorSelect, OperationState } from './SourcePanel';
import { gateLabels, importUrl, post, running, type Connection, type Draft, type Finding, type Source } from './model';

function editable(draft: Draft): EditableResume {
  return { sections: draft.document.sections, entities: draft.document.entities.map(({ id, type, values }) => ({ id, type, values })) };
}

export function DraftPanel({ draft, view, source, connections, revision, changed, next, accepted, openView, sourceBack, onDirty, editTarget, cancelTargetEdit, adaptable }: {
  view: 'contents' | 'review'; openView: (view: 'contents' | 'review', target?: EditTarget) => void;
  draft: Draft; source?: Source; connections: Connection[]; revision: number; changed: () => void;
  next: (id: string) => void; accepted: (version: string) => void; sourceBack: () => void; onDirty: (dirty: boolean) => void;
  cancelTargetEdit: () => void;
  editTarget?: EditTarget;
  adaptable: boolean;
}) {
  const [edit, setEdit] = useState<EditableResume | undefined>(() => editTarget ? editable(draft) : undefined);
  const [clarified, setClarified] = useState<string[]>([]);
  const [candidateConfirmation, setCandidateConfirmation] = useState('');
  const [executor, setExecutor] = useState('');
  const [confirmed, setConfirmed] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [submitted, setSubmitted] = useState<string>();
  const [reparseExecutor, setReparseExecutor] = useState('');
  const [reparsePending, setReparsePending] = useState<string>();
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
  const missingModel = modelRules.length > 0 && !draft.reports.llm;
  const missingHuman = humanRules.length > 0 && !draft.reports.human;
  const extraction = source?.extraction;
  const parseOperation = source?.operations?.find(entry => entry.draft_id === draft.draft_id && entry.operation_type === 'resume_import_parse');
  const reparseOperation = source?.operations?.find(entry => entry.review_draft_id === draft.draft_id);
  const reparseWaiting = reparseOperation && running(reparseOperation.status) || Boolean(reparsePending &&
    !source?.operations?.some(entry => entry.operation_id === reparsePending));
  const canReparse = !closed && extraction?.status === 'extracted' &&
    draft.definition.definition_id && draft.definition.revision_id &&
    draft.reports.deterministic?.body.findings.some(item => item.severity !== 'pass');

  function beginEdit() {
    setEdit(editable(draft));
    setClarified([]);
    setCandidateConfirmation('');
    setError('');
  }

  function cancelEdit() {
    setEdit(undefined);
    setClarified([]);
    setCandidateConfirmation('');
    setError('');
    onDirty(false);
    if (editTarget) cancelTargetEdit();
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

  async function startReparse(event: FormEvent) {
    event.preventDefault();
    if (!canReparse || !source || !reparseExecutor || reparseWaiting) return;
    setBusy(true);
    setError('');
    try {
      const result = await post<{ operation_id: string }>(`${importUrl}/${source.artifact_id}/parse`, {
        profession_id: draft.definition.definition_id, structure_revision_id: draft.definition.revision_id,
        connection_id: reparseExecutor, request_id: crypto.randomUUID(), review_draft_id: draft.draft_id,
      });
      setReparsePending(result.operation_id);
      changed();
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setBusy(false);
    }
  }

  function findingAction(item: Finding) {
    if (draft.successor_id || item.severity === 'pass') return;
    const focus = (target: EditTarget) => () => openView('contents', target);
    const entity = draft.document.entities.find(record => record.id === item.entity_id);
    if (entity) {
      const schema = draft.definition.types[entity.type];
      const field = schema?.fields.find(entry => item.path === `values.${entry.key}`);
      const name = [entity.values.name, entity.values.title, entity.values.company, entity.values.position]
        .find((value): value is string => typeof value === 'string' && Boolean(value));
      return { label: field ? `Открыть поле «${field.label}»` : 'Открыть запись',
        context: [schema?.label, name].filter(Boolean).join(' · '),
        open: focus({ entityId: entity.id, field: field?.key }) };
    }
    const skillBinding = draft.definition.bindings?.professional_skills;
    const section = item.path?.startsWith('sections.') ? item.path.slice('sections.'.length)
      : item.rule_id === 'CR-002' || item.path === 'professional_skills'
        ? draft.definition.sections.find(entry => entry.entity_type === skillBinding?.split('.')[0])?.key
          ?? draft.definition.sections.find(entry => entry.key === 'skills')?.key
        : undefined;
    if (section) return { label: item.rule_id === 'CR-002' ? 'Проверить навыки' : 'Открыть раздел',
      open: focus({ section }) };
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
        <div><h2>{view === 'review' ? 'Входная проверка'
          : draft.accepted ? 'Принятая исходная версия' : 'Распознанные сведения'}</h2>
          <p className="muted">{draft.definition.label}{source && ` · ${source.original_name}`}</p></div>
        <span className={`resume-gate ${gate}`}>{gateLabels[gate]}</span>
      </div>
      {!edit && <div className="resume-actions resume-draft-actions">
        {draft.successor_id && <button type="button" className="resume-primary" onClick={() => next(draft.successor_id!)}>Открыть новую редакцию</button>}
        {!draft.successor_id && view === 'contents' && <button type="button" onClick={beginEdit}>Уточнить сведения</button>}
        {!closed && view === 'contents' &&
          <button type="button" className="resume-primary" onClick={() => openView('review')}>Перейти к входной проверке</button>}
        {draft.source_artifact_id && <button type="button" onClick={sourceBack}>Открыть источник</button>}
      </div>}
      {error && <p className="notice error" role="alert">{error}</p>}
      {view === 'contents' && <form onSubmit={save}>
        {edit && extraction?.status === 'extracted' && <details className="resume-source-text">
          <summary>Сверить с текстом исходника</summary>
          <pre tabIndex={0} aria-label="Текст исходника">{extraction.text}</pre>
        </details>}
        {!edit && parseOperation?.status === 'waiting_decision' && <OperationState operation={parseOperation} revision={revision}
          changed={changed} confirm="Подтвердить просмотр разбора" />}
        <div className="resume-document-scroll" role="region" aria-label="Сведения редакции" tabIndex={0}>
        {(draft.questions.length > 0 || draft.gaps.length > 0) && <details className="resume-outline">
          <summary>Вопросы и пробелы <span>{draft.questions.length + draft.gaps.length}</span></summary>
          <ul>{draft.questions.map(question => <li key={question}>
            {edit ? <label className="checkbox"><input type="checkbox" checked={clarified.includes(question)}
              onChange={event => { setClarified(event.target.checked ? [...clarified, question] : clarified.filter(item => item !== question)); onDirty(true); }} />
              Уточнено · {question}</label> : question}
          </li>)}
          {draft.gaps.map((gap, index) => <li key={index}>{gap.question}</li>)}</ul>
        </details>}
        <ResumeFields key={edit ? 'edit' : 'read'} definition={draft.definition} graph={edit ?? draft.document}
          change={edit ? graph => { setEdit(graph); onDirty(true); } : undefined}
          sources={draft.document.sources} sourceRefs={sourceRefs} target={edit ? editTarget : undefined}
          text={extraction?.status === 'extracted' ? extraction.text : undefined} />
        {edit && <details><summary>Ответ кандидата</summary>
          <label>Текст подтверждения<textarea className="resume-input" rows={4} maxLength={2000} value={candidateConfirmation}
            onChange={event => { setCandidateConfirmation(event.target.value); onDirty(true); }} /></label>
        </details>}
        </div>
        {edit && <div className="resume-actions resume-edit-actions">
          <button className="resume-primary" type="submit" disabled={busy}>{busy ? 'Сохраняем…' : 'Сохранить и проверить'}</button>
          <button type="button" disabled={busy} onClick={cancelEdit}>Отменить правки</button>
        </div>}
      </form>}
      {view === 'review' && <div className="resume-reports">
        {draft.accepted && adaptable && <div className="resume-actions">
          <a href={`/adaptation?source=${draft.accepted.version_id}`}>Адаптировать эту версию</a>
        </div>}
        {!closed && gate === 'not_run' && <p className="muted" role="status">
          {missingModel && missingHuman ? 'Запустите смысловую проверку и сохраните ручную оценку.'
            : missingModel ? 'Чтобы принять версию, завершите смысловую проверку.'
              : missingHuman ? 'Чтобы принять версию, сохраните ручную оценку.'
                : 'Дождитесь завершения входной проверки.'}
        </p>}
        {ready && <div className="resume-accept">
          {gate === 'weak' && <label className="checkbox">
            <input type="checkbox" checked={reviewedWeak} onChange={event => setConfirmed(event.target.checked ? draft.review_hash : '')} />
            Ознакомился с ограничениями этой редакции
          </label>}
          <button className="resume-primary" type="button" disabled={!eligible || busy || Boolean(inFlight)} onClick={accept}>
            {busy ? 'Принимаем редакцию…' : 'Принять исходную версию'}
          </button>
        </div>}
        <ReportView title="Структурная проверка" report={draft.reports.deterministic} actionFor={findingAction} />
        {canReparse && <details className="resume-model-help" open={reparseOperation ? true : undefined}>
          <summary>Попросить модель уточнить сведения</summary>
          <p className="muted">Модель сверит замечания с исходником и подготовит отдельный черновик для проверки.</p>
          {reparseOperation?.draft_id && <div className="resume-actions">
            <button type="button" className="resume-primary" onClick={() => next(reparseOperation.draft_id!)}>Проверить вариант модели</button>
          </div>}
          {reparseOperation && !reparseOperation.draft_id &&
            <OperationState key={reparseOperation.operation_id} operation={reparseOperation} revision={revision} changed={changed} />}
          {reparseWaiting && !reparseOperation && <p role="status">Запрос добавлен в очередь.</p>}
          {!reparseWaiting && !reparseOperation?.draft_id && <form className="resume-form" onSubmit={startReparse}>
            <ExecutorSelect connections={connections} selected={reparseExecutor} select={setReparseExecutor} />
            <div className="resume-actions"><button type="submit" disabled={!reparseExecutor || busy}>Отправить на разбор</button></div>
          </form>}
        </details>}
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
      </div>}
    </section>
  </div>;
}
