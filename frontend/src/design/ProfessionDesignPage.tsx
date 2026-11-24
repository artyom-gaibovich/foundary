import { useEffect, useRef, useState, type FormEvent, type MutableRefObject } from 'react';
import { ActionButton, FormField } from '../ui/controls';
import { Check, Dialog, ErrorNotice, Select } from '../settings/controls';
import { id, SettingsError, type History, type Summary } from '../settings/model';
import type { NavigationGuard } from '../settings/SettingsPage';
import { DraftPanel, type Tab } from './DraftPanel';
import {
  live, localOperator, operationPath, proposalParts, request, root, terminal, timeLabel, waiting,
  type CandidateOption, type Connection, type Report, type Review, type Session, type SessionSummary, type Turn,
} from './model';
import './design.css';

type Guard = MutableRefObject<NavigationGuard | undefined>;
type PageProps = {
  guard: Guard; candidates: CandidateOption[]; openEditor: (definitionId?: string) => void; openConnections: () => void;
};
type Catalog = { sessions: SessionSummary[]; workspaces: Summary[]; connections: Connection[] };
type Checked = { report: Report; operationId: string | null; revision: string | null };
type Command =
  | { kind: 'decision'; turn: Turn; action: 'accept' | 'reject' }
  | { kind: 'approve'; revision: string }
  | { kind: 'restore'; revision: string; entry: History; findings: Report['findings'] };

const statusLabels: Record<string, string> = {
  preparing: 'Готовим контекст', queued: 'В очереди', running: 'Помощник отвечает',
  waiting_decision: 'Ожидает решения', succeeded: 'Решение принято', failed: 'Ошибка исполнителя',
  cancel_requested: 'Отменяем', cancelled: 'Отменена',
};

export function ProfessionDesignPage({ guard, candidates, openEditor, openConnections }: PageProps) {
  const [catalog, setCatalog] = useState<Catalog>();
  const [error, setError] = useState<Error>();
  const [creating, setCreating] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [selected, setSelected] = useState(() => new URLSearchParams(location.search).get('session') ?? '');
  useEffect(() => {
    const controller = new AbortController();
    setError(undefined);
    Promise.all([
      request<{ sessions: SessionSummary[] }>(root, undefined, controller.signal),
      request<{ workspaces: Summary[] }>('/api/settings/workspaces', undefined, controller.signal),
      request<{ connections: Connection[] }>('/api/connections', undefined, controller.signal),
    ]).then(([sessions, workspaces, connections]) => {
      if (controller.signal.aborted) return;
      setCatalog({ sessions: sessions.sessions, workspaces: workspaces.workspaces.filter(item => item.kind === 'profession'),
        connections: connections.connections });
    }).catch(problem => { if (!controller.signal.aborted) setError(problem); });
    return () => controller.abort();
  }, [refresh]);

  function select(sessionId: string) {
    setSelected(sessionId);
    const url = new URL(location.href);
    if (sessionId) url.searchParams.set('session', sessionId);
    else url.searchParams.delete('session');
    history.replaceState(history.state, '', url);
  }

  function leave(next: () => void) {
    if (guard.current) guard.current(next);
    else next();
  }

  const current = catalog?.sessions.find(session => session.session_id === selected) ?? catalog?.sessions[0];
  return <div className="design-page">
    <header className="heading design-heading">
      <div><h1>Профессиональные направления</h1><p>Разработайте структуру и правила в разговоре с помощником.</p></div>
      <ActionButton onClick={() => openEditor()}>Редактор направлений</ActionButton>
    </header>
    {error && <ErrorNotice error={error} retry={() => setRefresh(value => value + 1)} />}
    {!catalog && !error && <p role="status" className="notice">Загружаем сессии разработки…</p>}
    {catalog && <>
      <div className="design-toolbar">
        {current && <Select label="Сессия разработки" value={current.session_id} options={catalog.sessions.map(session => [session.session_id, session.title])}
          change={session => leave(() => select(session))} />}
        <ActionButton variant="contained" onClick={() => leave(() => {
          setRefresh(value => value + 1);
          setCreating(true);
        })}>Новая сессия</ActionButton>
        <span className="muted">Кандидат не требуется</span>
      </div>
      {current ? <DesignSession key={current.session_id} summary={current} guard={guard} candidates={candidates}
        connections={catalog.connections} openEditor={() => openEditor(current.definition_id)} openConnections={openConnections}
        refreshConnections={() => setRefresh(value => value + 1)} /> :
        <section className="empty design-empty"><h2>Сессий пока нет</h2><p>Создайте направление с нуля или продолжите работу над сохранённой структурой.</p></section>}
      {creating && <StartDialog workspaces={catalog.workspaces} close={() => setCreating(false)} saved={session => {
        setCatalog(current => current && { ...current, sessions: [session, ...current.sessions.filter(item => item.session_id !== session.session_id)] });
        select(session.session_id);
        setCreating(false);
        setRefresh(value => value + 1);
      }} />}
    </>}
  </div>;
}

function StartDialog({ workspaces, close, saved }: { workspaces: Summary[]; close: () => void; saved: (session: Session) => void }) {
  const [title, setTitle] = useState('');
  const [definition, setDefinition] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error>();
  async function start(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(undefined);
    try { saved(await request<Session>(root, { title, definition_id: definition || null })); }
    catch (problem) { setError(problem as Error); }
    finally { setBusy(false); }
  }
  return <Dialog title="Новая сессия" close={() => { if (!busy) close(); }}>
    <form onSubmit={start} className="design-form">
      {workspaces.length > 0 && <Select label="Направление" value={definition}
        options={[[ '', 'Новое направление' ], ...workspaces.map(item => [item.definition_id, item.label] as const)]}
        change={value => { setDefinition(value); setTitle(workspaces.find(item => item.definition_id === value)?.label ?? ''); }} disabled={busy} />}
      <FormField label="Название сессии" fullWidth autoFocus required placeholder="Например, преподаватель информатики"
        value={title} disabled={busy} slotProps={{ htmlInput: { maxLength: 200 } }} onChange={event => setTitle(event.target.value)} />
      {error && <ErrorNotice error={error} />}
      <div className="design-actions"><ActionButton disabled={busy} onClick={close}>Отмена</ActionButton>
        <ActionButton variant="contained" type="submit" disabled={busy || !title.trim()}>Начать интервью</ActionButton></div>
    </form>
  </Dialog>;
}

type SessionProps = {
  summary: SessionSummary; guard: Guard; connections: Connection[]; candidates: CandidateOption[];
  openEditor: () => void; openConnections: () => void; refreshConnections: () => void;
};

function DesignSession({ summary, guard, connections, candidates, openEditor, openConnections, refreshConnections }: SessionProps) {
  const path = root + '/' + summary.session_id;
  const [session, setSession] = useState<Session>();
  const [loadError, setLoadError] = useState<Error>();
  const [actionError, setActionError] = useState<Error>();
  const [checkError, setCheckError] = useState<Error>();
  const [report, setReport] = useState<Checked>();
  const [notice, setNotice] = useState('');
  const [text, setText] = useState('');
  const [connection, setConnection] = useState('');
  const [source, setSource] = useState('');
  const [tab, setTab] = useState<Tab>('structure');
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<(() => void)>();
  const [command, setCommand] = useState<Command>();
  const [validationTarget, setValidationTarget] = useState<string>();
  const requestSeq = useRef(0);
  const message = useRef<{ id: string; text: string }>();
  const transcript = useRef<HTMLOListElement>(null);
  const keepAtEnd = useRef(true);
  const revision = session?.workspace?.latest_revision_id ?? null;
  const turn = session?.messages.at(-1);
  const blocking = session?.messages.find(entry => entry.operation_id && !terminal(entry.status));
  const running = Boolean(blocking && live(blocking.status));
  const dirty = Boolean(text.trim());

  async function reload() {
    const seq = ++requestSeq.current;
    try {
      const saved = await request<Session>(path);
      if (requestSeq.current === seq) {
        setSession(saved);
        setLoadError(undefined);
      }
    } catch (problem) {
      if (requestSeq.current === seq) setLoadError(problem as Error);
    }
  }
  function update(value: Session) {
    requestSeq.current += 1;
    setLoadError(undefined);
    setSession(value);
  }
  useEffect(() => {
    void reload();
    function onFocus() { void reload(); }
    window.addEventListener('focus', onFocus);
    return () => { requestSeq.current += 1; window.removeEventListener('focus', onFocus); };
  }, [path]);
  useEffect(() => {
    if (!running || busy) return;
    const timer = window.setInterval(() => void reload(), 1500);
    return () => window.clearInterval(timer);
  }, [running, busy, path]);
  useEffect(() => {
    if (transcript.current && keepAtEnd.current) transcript.current.scrollTop = transcript.current.scrollHeight;
  }, [session?.messages.length, blocking?.answer, turn?.answer]);
  useEffect(() => {
    if (waiting(blocking) && blocking?.proposal && validationTarget !== blocking.operation_id) {
      setValidationTarget(blocking.operation_id ?? undefined);
      setTab('comparison');
    }
  }, [blocking?.operation_id, blocking?.status, validationTarget]);
  useEffect(() => {
    guard.current = next => { if (dirty) setPending(() => next); else next(); };
    function protect(event: BeforeUnloadEvent) {
      if (dirty) { event.preventDefault(); event.returnValue = ''; }
    }
    window.addEventListener('beforeunload', protect);
    return () => { guard.current = undefined; window.removeEventListener('beforeunload', protect); };
  }, [guard, dirty]);

  async function action(run: () => Promise<void>) {
    setBusy(true);
    setActionError(undefined);
    setNotice('');
    try { await run(); }
    catch (problem) {
      setActionError(problem as Error);
      if (problem instanceof SettingsError && ['REVISION_CONFLICT', 'PLAN_STALE'].includes(problem.code)) await reload();
    } finally { setBusy(false); }
  }
  async function saveText() {
    if (message.current?.text !== text) message.current = { id: id(), text };
    const messageId = message.current.id;
    update(await request<Session>(path + '/messages', { message_id: messageId, text }));
    setText('');
    message.current = undefined;
    return messageId;
  }
  async function launch(messageId: string, expected: string | null) {
    update(await request<Session>(`${path}/messages/${messageId}/run`, {
      connection_id: connection, expected_revision_id: expected, source_version_id: source || null,
    }));
  }
  function submit(event: FormEvent) {
    event.preventDefault();
    if (!dirty || !connection || blocking || busy) return;
    keepAtEnd.current = true;
    void action(async () => launch(await saveText(), revision));
  }
  async function operation(turn: Turn, verb: 'retry' | 'cancel') {
    await action(async () => {
      await request(operationPath(turn.operation_id!) + '/' + verb, {
        actor: localOperator, reason: verb === 'retry' ? 'Повторить запрос интервью' : 'Отменить запрос интервью',
      });
      await reload();
    });
  }
  async function check(subject?: Turn) {
    setBusy(true);
    setCheckError(undefined);
    setReport(undefined);
    try {
      const operationId = subject?.operation_id ?? null;
      const result = await request<Report>(path + '/check', { operation_id: operationId });
      setReport({ report: result, operationId, revision });
    } catch (problem) {
      setCheckError(problem as Error);
      if (problem instanceof SettingsError && problem.code === 'REVISION_CONFLICT') await reload();
    } finally { setBusy(false); }
  }
  function openCommand(value: Command) {
    setActionError(undefined);
    setCommand(value);
  }
  function restore(entry: History) {
    if (!revision) return;
    void action(async () => {
      const result = await request<Report>(path + '/check', { restored_from: entry.revision_id });
      const conflicts = result.findings.filter(finding => finding.code !== 'SEMANTIC_REVIEW_REQUIRED');
      if (conflicts.length) throw new SettingsError('Восстанавливаемая редакция конфликтует с действующими правилами.',
        'DESIGN_CHECK_FAILED', conflicts.map(finding => ({ path: finding.rule_ids.join(' · '), reason: finding.reason })));
      openCommand({ kind: 'restore', revision, entry, findings: result.findings });
    });
  }
  async function commit(command: Command, reason: string, reviews: Review[], decisionId: string) {
    setBusy(true);
    setActionError(undefined);
    setNotice('');
    try {
      if (command.kind === 'decision') {
        const turn = command.turn;
        await request(operationPath(turn.operation_id!) + '/decisions', {
          action: command.action, decision_id: decisionId, expected_revision: turn.revision, stage_id: turn.stage_id,
          snapshot_hash: turn.snapshot_hash, target_hash: turn.result_checksum, actor: localOperator, reason,
          selection: { profession_design: true, semantic_reviews: reviews },
        });
        setNotice(command.action === 'reject' ? 'Предложение отклонено.' : turn.proposal ? 'Изменения сохранены в черновике.' : '');
        if (command.action === 'accept' && turn.proposal) setTab('structure');
      } else if (command.kind === 'approve') {
        await request(path + '/approve', { expected_revision_id: command.revision, reason, semantic_reviews: reviews });
        setNotice('Направление утверждено.');
      } else {
        await request(path + '/approve', {
          expected_revision_id: command.revision, reason, restored_from: command.entry.revision_id, semantic_reviews: reviews,
        });
        setNotice('Содержимое восстановлено как новая редакция.');
      }
      setReport(undefined);
      setCheckError(undefined);
      setCommand(undefined);
      await reload();
    } catch (problem) {
      setActionError(problem as Error);
      if (problem instanceof SettingsError && ['REVISION_CONFLICT', 'PLAN_STALE'].includes(problem.code)) {
        setCommand(undefined);
        await reload();
      }
    } finally { setBusy(false); }
  }

  if (!session) return loadError ? <ErrorNotice error={loadError} retry={reload} /> : <p role="status" className="notice">Загружаем разговор…</p>;
  const currentReport = report?.revision === revision ? report : undefined;
  const reviewed = command?.kind === 'restore' ? command.findings :
    (command?.kind === 'decision' && command.action === 'accept' && currentReport?.operationId === command.turn.operation_id
      || command?.kind === 'approve' && currentReport?.operationId === null) ? currentReport?.report.findings ?? [] : [];
  const readiness = connections.find(item => item.connection_id === connection)?.readiness;
  return <>
    {loadError && <ErrorNotice error={loadError} retry={reload} />}
    {actionError && !command && <ErrorNotice error={actionError} />}
    {notice && <p role="status" className="design-notice">{notice}</p>}
    <div className="design-workspace">
      <section className="design-pane design-chat" aria-labelledby="conversation-heading">
        <header className="design-pane-header"><h2 id="conversation-heading">Разговор с помощником</h2>
          <button type="button" className="design-quiet" disabled={busy} onClick={reload}>Обновить</button></header>
        {session.messages.length > 0 ? <ol ref={transcript} className="design-transcript" tabIndex={0} aria-label="Реплики интервью"
          onScroll={event => {
            const target = event.currentTarget;
            keepAtEnd.current = target.scrollHeight - target.scrollTop - target.clientHeight < 48;
          }}>
          {session.messages.map(entry => <li key={entry.message_id}>
            <div className="design-utterance design-operator">
              <div><strong>Оператор</strong><time dateTime={entry.created_at}>{timeLabel(entry.created_at)}</time></div>
              <p>{entry.text}</p>
              {!entry.operation_id && <small>Реплика сохранена · ожидает отправки</small>}
            </div>
            {entry.answer && <div className="design-utterance">
              <div><strong>Помощник</strong>{entry.answered_at && <time dateTime={entry.answered_at}>{timeLabel(entry.answered_at)}</time>}</div>
              <p>{entry.answer}</p>
              {entry.proposal && <small>{proposalParts(entry.proposal.changes).join(' · ')}</small>}
              {entry.decision && <p className="design-decision">{entry.decision === 'reject' ? 'Отклонено' : entry.proposal ? 'Принято в черновик' : 'Ответ принят'}</p>}
              {waiting(entry) && entry.proposal && <button type="button" onClick={() => setTab('comparison')}>К предложению</button>}
            </div>}
          </li>)}
        </ol> : <p className="design-empty-chat muted">Опишите профессию и то, что важно показать в опыте специалиста.</p>}
        {blocking && <div className="design-turn-status" role="status">
          <strong>{statusLabels[blocking.status ?? '']}</strong>{blocking.model && <span className="muted"> · {blocking.model}</span>}
          {blocking.error_message && <p className="error">{blocking.error_message}</p>}
          <div className="design-actions">
            {waiting(blocking) && !blocking.proposal && <button type="button" className="settings-primary" disabled={busy}
              onClick={() => openCommand({ kind: 'decision', turn: blocking, action: 'accept' })}>Продолжить интервью</button>}
            {blocking.status === 'failed' && <button type="button" disabled={busy} onClick={() => operation(blocking, 'retry')}>Повторить</button>}
            {['queued', 'running', 'failed', 'preparing'].includes(blocking.status ?? '') && <button type="button" disabled={busy}
              onClick={() => operation(blocking, 'cancel')}>Отменить запрос</button>}
            {blocking.status === 'failed' && <button type="button" disabled={busy} onClick={() => setText(blocking.text)}>Вернуть реплику во ввод</button>}
          </div>
        </div>}
        <form onSubmit={submit} className="design-compose design-form">
          <FormField label="Реплика оператора" fullWidth multiline minRows={3} value={text}
            slotProps={{ htmlInput: { maxLength: 20000 } }} onChange={event => setText(event.target.value)} disabled={busy}
            placeholder="Что важно показать в работе специалиста?" />
          <div className="design-inputs">
            <Select label="Исполнитель" value={connection} options={[[ '', 'Выберите подключение' ],
              ...connections.map(item => [item.connection_id, `${item.name} · ${item.model}`] as const)]}
              change={setConnection} disabled={busy} />
            {candidates.length > 0 && <Select label="Пример кандидата" value={source} options={[[ '', 'Без персонального резюме' ],
              ...candidates.map(item => [item.id, item.label] as const)]} change={setSource} disabled={busy} />}
          </div>
          {readiness && !readiness.ready && !['NOT_CHECKED', 'CHECK_EXPIRED'].includes(readiness.code) && <p className="muted">{readiness.message}</p>}
          {!connections.length && <div className="design-actions">
            <button type="button" onClick={openConnections}>Настроить подключение</button>
            <button type="button" onClick={refreshConnections}>Обновить подключения</button>
          </div>}
          <div className="design-actions">
            <ActionButton variant="contained" type="submit" disabled={!dirty || !connection || Boolean(blocking) || busy}>Отправить реплику</ActionButton>
            {turn && !turn.operation_id && <button type="button" disabled={!connection || Boolean(blocking) || busy}
              onClick={() => void action(() => launch(turn.message_id, revision))}>Отправить сохранённую реплику</button>}
          </div>
        </form>
      </section>
      <DraftPanel session={session} tab={tab} changeTab={setTab} turn={blocking} busy={busy} result={currentReport} error={checkError}
        check={check} decide={(turn, action) => openCommand({ kind: 'decision', turn, action })}
        approve={() => { if (revision) openCommand({ kind: 'approve', revision }); }}
        restore={restore} edit={openEditor} />
    </div>
    {pending && <Dialog title="Есть несохранённая реплика" close={() => { if (!busy) setPending(undefined); }}>
      <p>Сохраните реплику в этой сессии, чтобы отправить её позже.</p>
      {actionError && <ErrorNotice error={actionError} />}
      <div className="design-actions">
        <button type="button" onClick={() => setPending(undefined)} disabled={busy}>Остаться</button>
        <button type="button" disabled={busy} onClick={() => { setText(''); setPending(undefined); pending(); }}>Уйти без сохранения</button>
        <button type="button" className="settings-primary" disabled={busy} onClick={() => void action(async () => {
          await saveText(); setPending(undefined); pending();
        })}>Сохранить и перейти</button>
      </div>
    </Dialog>}
    {command && <DecisionDialog command={command} error={actionError} reviewed={reviewed} busy={busy}
      close={() => { if (!busy) setCommand(undefined); }} confirm={(reason, reviews, decisionId) => commit(command, reason, reviews, decisionId)} />}
  </>;
}

function DecisionDialog({ command, error, reviewed, busy, close, confirm }: {
  command: Command; error?: Error; reviewed: Report['findings']; busy: boolean; close: () => void;
  confirm: (reason: string, reviews: Review[], decisionId: string) => void;
}) {
  const [reason, setReason] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const [decisionId] = useState(id);
  const title = command.kind === 'approve' ? 'Утвердить направление' : command.kind === 'restore' ? 'Восстановить редакцию'
    : command.action === 'reject' ? 'Отклонить предложение' : command.turn.proposal ? 'Принять в черновик' : 'Продолжить интервью';
  const explanatory = command.kind === 'approve' ? 'Проверенный черновик станет действующей редакцией.'
    : command.kind === 'restore' ? 'Содержимое выбранной редакции будет сохранено как новая действующая редакция.'
      : command.action === 'accept' && command.turn.proposal ? 'Изменения появятся в черновике. Для активации утвердите направление отдельно.' : null;
  return <Dialog title={title} close={close}>
    <form className="design-form" onSubmit={event => {
      event.preventDefault();
      const reviews = [...new Map(reviewed.map(item => [item.revision_ids.join('/'), { revision_ids: item.revision_ids, reason }])).values()];
      confirm(reason, reviews, decisionId);
    }}>
      {explanatory && <p>{explanatory}</p>}
      <label className="settings-field">Причина решения
        <textarea autoFocus maxLength={2000} rows={3} required value={reason} onChange={event => setReason(event.target.value)} disabled={busy} />
      </label>
      {reviewed.length > 0 && <Check label="Я проверил совместимость отмеченных смысловых правил" checked={confirmed} change={setConfirmed} />}
      {error && <ErrorNotice error={error} />}
      <div className="design-actions">
        <button type="button" disabled={busy} onClick={close}>Отмена</button>
        <button type="submit" className="settings-primary" disabled={busy || !reason.trim() || (reviewed.length > 0 && !confirmed)}>{title}</button>
      </div>
    </form>
  </Dialog>;
}
