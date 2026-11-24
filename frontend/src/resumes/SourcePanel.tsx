import { useId, useState, type FormEvent } from 'react';
import { ImportSource } from './ImportSource';
import { importUrl, post, running, useResource, type Connection, type Direction, type Operation, type OperationDetail, type Source } from './model';

const operationLabels: Record<string, string> = {
  preparing: 'Подготавливаем операцию',
  queued: 'В очереди',
  running: 'Исполнитель работает',
  failed: 'Операция завершилась ошибкой',
  cancel_requested: 'Ожидаем подтверждения отмены',
  cancelled: 'Операция отменена',
  waiting_decision: 'Результат готов',
  succeeded: 'Результат подтверждён',
};

export function OperationState({ operation, revision, changed, confirm }: {
  operation: Operation; revision: number; changed: () => void; confirm?: string;
}) {
  const path = `/api/operations/${operation.operation_id}`;
  const detail = useResource<OperationDetail>(['failed', 'waiting_decision'].includes(operation.status) ? path : undefined, revision);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const stageError = detail.value?.stages.find(stage => stage.error_message)?.error_message;
  const decision = detail.value?.decision_target;

  async function act(action: 'retry' | 'cancel' | 'decisions') {
    setBusy(true);
    setError('');
    try {
      const audit = { actor: 'local_operator', reason:
          action === 'retry' ? 'Повтор операции импорта' : action === 'cancel' ? 'Отмена операции импорта' : 'Просмотрен результат операции импорта' };
      await post(path + '/' + action, action === 'decisions'
        ? { ...decision, ...audit, decision_id: crypto.randomUUID(), action: 'accept', selection: {} }
        : audit);
      changed();
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return <div className="resume-operation">
    <p role="status">{operationLabels[operation.status] ?? operation.status}</p>
    {stageError && <p role="alert" className="error">{stageError}</p>}
    {(detail.error || error) && <p role="alert" className="error">{error || detail.error}</p>}
    <div className="resume-actions">
      {operation.status === 'failed' && <button type="button" disabled={busy} onClick={() => void act('retry')}>Повторить</button>}
      {['queued', 'running', 'failed'].includes(operation.status) &&
        <button type="button" disabled={busy} onClick={() => void act('cancel')}>Отменить операцию</button>}
      {confirm && decision && <button type="button" disabled={busy} onClick={() => void act('decisions')}>{confirm}</button>}
      <a href="/operations">Журнал операций</a>
    </div>
  </div>;
}

export function ExecutorSelect({ connections, selected, select }: {
  connections: Connection[]; selected: string; select: (id: string) => void;
}) {
  const connection = connections.find(item => item.connection_id === selected);
  const id = useId();
  const hint = !connections.length ? 'Добавьте языковую модель.' : connection?.readiness && !connection.readiness.ready
    ? connection.readiness.message : null;
  return <div className="resume-control">
    <label htmlFor={id}>Исполнитель</label>
    <select id={id} aria-describedby={hint ? id + '-hint' : undefined} value={selected} onChange={event => select(event.target.value)} required>
      <option value="">Выберите подключение</option>
      {connections.map(item => <option key={item.connection_id} value={item.connection_id}>{item.name} · {item.model}</option>)}
    </select>
    {hint && <small id={id + '-hint'}>{hint} <a href="/connections">Открыть подключения</a></small>}
  </div>;
}

export function SourcePanel({ source, directions, connections, revision, changed, openDraft, imported, activated, onDirty }: {
  source: Source; directions: Direction[]; connections: Connection[]; revision: number; changed: () => void;
  openDraft: (id: string) => void; imported: (source: Source) => void; activated: boolean; onDirty: (dirty: boolean) => void;
}) {
  const [profession, setProfession] = useState('');
  const [executor, setExecutor] = useState('');
  const [fallback, setFallback] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [submitted, setSubmitted] = useState<string>();
  const extraction = source.extraction;
  const candidates = directions.filter(item => item.kind === 'profession');
  const direction = candidates.find(item => item.definition_id === profession);
  const parseRuns = source.operations?.filter(item => item.operation_type === 'resume_import_parse') ?? [];
  const last = parseRuns[0];
  const inFlight = (last && running(last.status)) || (submitted && !parseRuns.some(run => run.operation_id === submitted));
  const material = source.provenance;

  async function act(action: 'extract' | 'parse') {
    setError('');
    setBusy(true);
    try {
      if (action === 'parse' && direction?.active_revision_id) {
        const result = await post<{ operation_id: string }>(`${importUrl}/${source.artifact_id}/parse`, {
          profession_id: direction.definition_id, structure_revision_id: direction.active_revision_id,
          connection_id: executor, request_id: crypto.randomUUID(),
        });
        setSubmitted(result.operation_id);
      }
      if (action === 'extract') await post(`${importUrl}/${source.artifact_id}/extract`, {});
      changed();
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setBusy(false);
    }
  }

  function parse(event: FormEvent) {
    event.preventDefault();
    if (direction?.active_revision_id && executor && !inFlight) void act('parse');
  }

  return <div className="resume-work">
    <section className="resume-panel">
      <div className="resume-panel-heading">
        <div><h2>Источник резюме</h2><p className="muted">{material.candidate_label}{material.target && ` · ${material.target}`}</p></div>
        <a href={`/api/files/${source.artifact_id}`} download={source.original_name}>Скачать исходник</a>
      </div>
      <dl className="resume-meta">
        <div><dt>Материал</dt><dd>{source.original_name}</dd></div>
        <div><dt>Происхождение</dt><dd>{material.kind === 'resume_pasted_text' ? 'Вставлен оператором' : 'Загружен оператором'}</dd></div>
        {extraction?.status === 'extracted' && <div><dt>Извлечение</dt><dd>{extraction.parser}</dd></div>}
      </dl>
      {material.pasted_from && <p><a href={`/api/files/${material.pasted_from}`}>Скачать исходный файл, с которым связан текст</a></p>}
      {extraction?.status === 'extracted' && <>
        {extraction.missing_pages.length > 0 && <p className="resume-warning" role="status">
          Текст не извлечён со страниц {extraction.missing_pages.join(', ')}. Проверьте полноту перед принятием.
        </p>}
        <details className="resume-source-text"><summary>Распознанный текст</summary>
          <pre tabIndex={0} aria-label="Распознанный текст файла">{extraction.text}</pre>
        </details>
      </>}
      {extraction?.status === 'error' && <div className="resume-extraction-error">
        <p className="error" role="alert">{extraction.message}</p>
        <p className="muted">Исходный материал сохранён. Можно ввести текст из внешнего распознавания или выбрать другой файл.</p>
        <button type="button" aria-expanded={fallback} onClick={() => setFallback(!fallback)}>Вставить распознанный текст</button>
        {fallback && <ImportSource candidates={[]} parent={source} imported={imported} activated={activated} onDirty={onDirty} />}
      </div>}
      {!extraction && <div className="resume-actions">
        <p className="muted">Исходный материал сохранён. Извлечение не завершено.</p>
        <button type="button" disabled={busy || !activated} onClick={() => void act('extract')}>{busy ? 'Извлекаем текст…' : 'Извлечь текст'}</button>
      </div>}
      {error && <p className="error" role="alert">{error}</p>}
    </section>
    {extraction?.status === 'extracted' && <section className="resume-panel">
      <h2>Разбор языковой моделью</h2>
      {last && <OperationState key={last.operation_id} operation={last} revision={revision} changed={changed} />}
      {parseRuns.filter(entry => entry.draft_id && entry.status !== 'cancelled').map((entry, index) =>
        <button className={index === 0 ? 'resume-primary' : undefined} key={entry.operation_id} type="button"
          onClick={() => openDraft(entry.draft_id!)}>{index === 0 ? 'Открыть входную проверку' : 'Открыть предыдущий разбор'}</button>,
      )}
      {!inFlight && <form className="resume-form" onSubmit={parse}>
        <div className="resume-form-grid">
          <label className="resume-control">Профессиональное направление
            <select value={profession} onChange={event => setProfession(event.target.value)} required>
              <option value="">Выберите направление</option>
              {candidates.map(entry => <option value={entry.definition_id} key={entry.definition_id}>
                {entry.active_label ?? entry.label}{!entry.active_revision_id ? ' · черновик' : ''}
              </option>)}
            </select>
            {!candidates.some(entry => entry.active_revision_id) && <small>Для разбора нужна утверждённая структура. <a href="/profession-design">Открыть направления</a></small>}
            {direction && !direction.active_revision_id && <small role="status">У выбранного направления нет утверждённой структуры.</small>}
          </label>
          <ExecutorSelect connections={connections} selected={executor} select={setExecutor} />
        </div>
        <div className="resume-actions">
          <button className={last?.draft_id ? undefined : 'resume-primary'} disabled={!activated || busy || !direction?.active_revision_id || !executor}
            type="submit">{busy ? 'Ставим в очередь…' : last ? 'Начать новый разбор' : 'Начать разбор'}</button>
        </div>
      </form>}
      {inFlight && !last && <p role="status">Разбор в очереди…</p>}
    </section>}
  </div>;
}
