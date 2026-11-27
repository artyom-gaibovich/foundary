import { useEffect, useMemo, useState, type FormEvent } from 'react';
import type { GridColDef } from '@mui/x-data-grid';
import { ActionButton, DetailPanel, Feedback, FilterField, FormField, StatusBadge, useCompact } from '../ui/controls';
import { gridPageSize, RecordsTable } from '../ui/RecordsTable';
import './operations.css';

type Action = 'approve' | 'accept' | 'retry' | 'cancel';
type Summary = {
  operation_id: string; operation_type: string; status: string; reason: string;
  created_at: string; updated_at: string; stage_title: string | null;
};
type Attempt = {
  attempt_id: string; stage_id: string; number: number; status: string; worker_id: string;
  leased_at: string; expires_at: string; heartbeat_at: string | null; error_message?: string;
};
type Stage = {
  stage_id: string; title: string; status: string; attempt_number: number; input: Record<string, unknown>;
  result: Record<string, unknown> | null; error_message?: string; available_at: string | null;
};
type Transition = {
  transition_id: number; stage_id: string | null; attempt_id: string | null; scope: string;
  to_status: string; actor: string; reason: string; occurred_at: string;
};
type DecisionTarget = { stage_id: string; expected_revision: number; snapshot_hash: string; target_hash: string };
type Acceptance = {
  status: 'pending' | 'retrying' | 'failed' | 'delivered';
  error_message?: string; version_id: string | null; available_at: string;
};
type ResumeImport = {
  source_artifact_id: string | null; draft_id: string | null; version_id: string | null; structural_status: string | null;
};
type Operation = Summary & {
  snapshot_id: string; model: string | null; source_version_id: string | null;
  design_session_id: string | null;
  stages: Stage[]; attempts: Attempt[]; transitions: Transition[]; actions: Action[];
  decision_target: DecisionTarget | null; acceptance: Acceptance | null; actor: string;
  resume_import?: ResumeImport | null;
};
type State<T> = { url: string; loading: boolean; value?: T; error?: string };
type ActionForm = { action: Action; reason: string; decisionId: string; target: DecisionTarget | null };

const statuses: Record<string, string> = {
  preparing: 'Подготовка', pending: 'Ожидает предыдущий этап', queued: 'В очереди', ready: 'В очереди',
  running: 'Выполняется', leased: 'Арендован', waiting_decision: 'Нужно решение',
  succeeded: 'Завершено', failed: 'Ошибка', cancel_requested: 'Запрошена отмена',
  cancelled: 'Отменено', expired: 'Аренда истекла',
};
const statusTones: Partial<Record<string, 'success' | 'error' | 'info' | 'warning'>> = {
  succeeded: 'success', failed: 'error', running: 'info', leased: 'info',
  waiting_decision: 'warning', cancel_requested: 'warning',
};
const types: Record<string, string> = {
  adaptation: 'Адаптация резюме', resume_parse: 'Разбор резюме', resume_proposal: 'Черновик резюме',
  resume_import_parse: 'Разбор исходного резюме', resume_import_review: 'Входная проверка резюме',
  reviewed_resume_adaptation: 'Адаптация резюме',
  profession_proposal: 'Подготовка направления', profession_design: 'Интервью направления', semantic_review: 'Смысловая проверка',
  cover_letter: 'Сопроводительное письмо', rejection_analysis: 'Анализ отказа',
  employer_follow_up: 'Работа с работодателем',
};
const actionNames: Record<Action, string> = {
  approve: 'Подтвердить и продолжить', accept: 'Принять результат',
  retry: 'Повторить этап', cancel: 'Отменить операцию',
};
const deliveryNames: Record<Acceptance['status'], string> = {
  pending: 'Решение принято, версия сохраняется', retrying: 'Ожидает повторной доставки',
  failed: 'Версию не удалось сохранить', delivered: 'Версия сохранена',
};
const actionsOrdered: Action[] = ['accept', 'approve', 'retry', 'cancel'];
const POLL_MS = 2000;

function formatTime(value: string) {
  return new Date(value).toLocaleString('ru-RU', { dateStyle: 'medium', timeStyle: 'medium' });
}

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const response = await fetch(url, options);
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(error.message ?? 'Сервис операций недоступен. Повторите запрос.');
  }
  return response.json();
}

function useResource<T>(url: string, revision: number, poll: boolean, loader = request<T>): State<T> {
  const [state, setState] = useState<State<T>>({ url, loading: Boolean(url) });
  useEffect(() => {
    if (!url) return;
    const controller = new AbortController();
    let timer: number | undefined;
    async function load() {
      try {
        const value = await loader(url, { signal: controller.signal });
        if (!controller.signal.aborted) setState({ url, loading: false, value });
      } catch (error) {
        if (!controller.signal.aborted) {
          const message = error instanceof Error ? error.message : 'Не удалось прочитать состояние.';
          setState(previous => ({ url, loading: false, value: previous.url === url ? previous.value : undefined, error: message }));
        }
      }
      if (poll && !controller.signal.aborted) timer = window.setTimeout(load, POLL_MS);
    }
    void load();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [url, revision, poll, loader]);
  return state.url === url ? state : { url, loading: Boolean(url) };
}

function Status({ value }: { value: string }) {
  return <StatusBadge tone={statusTones[value]}>{statuses[value] ?? value}</StatusBadge>;
}

function OperationTime({ value }: { value: string }) {
  return <time dateTime={value}>{formatTime(value)}</time>;
}

function SavedData({ title, value }: { title: string; value: Record<string, unknown> }) {
  return <details className="operation-data"><summary>{title}</summary>
    <pre>{JSON.stringify(value, null, 2)}</pre>
  </details>;
}

function AttemptHistory({ items }: { items: Attempt[] }) {
  if (!items.length) return null;
  return <ol className="operation-attempts" aria-label="Попытки">{items.map(attempt => <li key={attempt.attempt_id}>
    <div className="operation-line"><strong>Попытка {attempt.number}</strong><Status value={attempt.status} /></div>
    <dl className="operation-facts">
      <div><dt>Исполнитель</dt><dd>{attempt.worker_id}</dd></div>
      <div><dt>Получена аренда</dt><dd><OperationTime value={attempt.leased_at} /></dd></div>
      {(attempt.status === 'leased' || attempt.status === 'running' || attempt.status === 'expired') &&
        <div><dt>Аренда до</dt><dd><OperationTime value={attempt.expires_at} /></dd></div>}
      {attempt.heartbeat_at && <div><dt>Последний heartbeat</dt><dd><OperationTime value={attempt.heartbeat_at} /></dd></div>}
    </dl>
    {attempt.error_message && <p className="operation-error">{attempt.error_message}</p>}
  </li>)}</ol>;
}

function Stages({ operation }: { operation: Operation }) {
  return <section aria-labelledby="operation-stages" className="operation-stages">
    <h2 id="operation-stages">Этапы</h2>
    <ol className="operation-stage-list">{operation.stages.map(stage => {
      const attempts = operation.attempts.filter(attempt => attempt.stage_id === stage.stage_id);
      return <li key={stage.stage_id}>
        <details className="operation-stage">
          <summary>
            <div className="operation-line">
              <strong>{stage.title}</strong>
              <Status value={stage.status} />
            </div>
            {stage.attempt_number > 0 && <small>Попыток: {stage.attempt_number}</small>}
            {stage.error_message && <p className="operation-error">{stage.error_message}</p>}
          </summary>
          {stage.status === 'ready' && stage.error_message && stage.available_at && <p>Повтор доступен с <OperationTime value={stage.available_at} />.</p>}
          <AttemptHistory items={attempts} />
          <SavedData title="Сохранённый вход" value={stage.input} />
          {stage.result && <SavedData title="Сохранённый результат" value={stage.result} />}
        </details>
      </li>;
    })}</ol>
  </section>;
}

function AcceptanceStatus({ value }: { value: Acceptance }) {
  return <div className="operation-delivery" role="status">
    <strong>{deliveryNames[value.status]}</strong>
    {value.error_message && <p className="operation-error">{value.error_message}</p>}
    {value.status === 'retrying' && <p>Следующая доставка с <OperationTime value={value.available_at} />.</p>}
    {value.version_id && <a href={`/?version=${value.version_id}`}>Открыть принятую версию</a>}
  </div>;
}

function ResumeImportStatus({ value }: { value: ResumeImport }) {
  if (value.version_id) return <p><a href={`/?version=${value.version_id}`}>Открыть принятую версию</a></p>;
  if (value.draft_id) return <div className="operation-delivery" role="status">
    <strong>{value.structural_status === 'fail' ? 'Черновик требует исправлений' : 'Черновик сохранён'}</strong>
    <p>Исходная версия появится в списке резюме после входной проверки и принятия в черновике.</p>
    <a href={`/?draft=${value.draft_id}&view=review`}>Открыть черновик и проверку</a>
  </div>;
  return value.source_artifact_id ? <p><a href={`/?source=${value.source_artifact_id}`}>Открыть исходный файл</a></p> : null;
}

function OperationDetails({ operation, refresh, stale }: { operation: Operation; refresh: () => void; stale: boolean }) {
  const [form, setForm] = useState<ActionForm>();
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const activeStage = operation.stages.find(stage => !['succeeded', 'cancelled'].includes(stage.status));
  const adaptation = operation.operation_type === 'reviewed_resume_adaptation';
  const importAction = operation.operation_type === 'resume_import_parse' ? 'Завершить разбор'
    : operation.operation_type === 'resume_import_review' ? 'Завершить проверку' : actionNames.accept;
  const actionLabel = (action: Action) => action === 'accept' ? importAction : actionNames[action];
  const actions = actionsOrdered.filter(action => operation.actions.includes(action) &&
    (!(operation.design_session_id || adaptation) || action !== 'accept' && action !== 'approve'));

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!form || submitting || !form.reason.trim()) return;
    const { action, reason, decisionId, target } = form;
    const deciding = action === 'approve' || action === 'accept';
    setError('');
    setSubmitting(true);
    try {
      await request<Operation>(`/api/operations/${operation.operation_id}/${deciding ? 'decisions' : action}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ actor: 'local_operator', reason: reason.trim(),
          ...(deciding ? { ...target, decision_id: decisionId, action } : {}) }),
      });
      setForm(undefined);
      refresh();
    } catch (error) {
      setError(error instanceof Error ? error.message : 'Действие не удалось. Повторите запрос.');
      refresh();
    } finally {
      setSubmitting(false);
    }
  }

  return <article className="operation-detail" aria-labelledby="operation-title">
    <header className="operation-header">
      <div className="operation-line">
        <h2 id="operation-title">{types[operation.operation_type] ?? operation.operation_type}</h2>
        <Status value={operation.status} />
      </div>
      <p>{operation.reason}</p>
      <dl className="operation-facts">
        <div><dt>Создано</dt><dd><OperationTime value={operation.created_at} /></dd></div>
        {operation.model && <div><dt>Модель из снимка</dt><dd>{operation.model}</dd></div>}
        {operation.source_version_id && <div><dt>Основание</dt><dd><a href={`/?version=${operation.source_version_id}`}>Исходная версия</a></dd></div>}
      </dl>
    </header>
    {operation.acceptance && <AcceptanceStatus value={operation.acceptance} />}
    {operation.resume_import && <ResumeImportStatus value={operation.resume_import} />}
    {operation.status === 'cancel_requested' && <p className="notice" role="status">Ответ уже не будет принят. Ожидаем подтверждения остановки или истечения аренды.</p>}
    {operation.status === 'waiting_decision' && activeStage?.result &&
      <SavedData title="Посмотреть результат перед решением" value={activeStage.result} />}
    {operation.design_session_id && <p><a href={`/profession-design?session=${operation.design_session_id}`}>Открыть разговор в сессии разработки</a></p>}
    {adaptation && <p><a href={`/adaptation?operation=${operation.operation_id}`}>Открыть план и сравнение</a></p>}
    {actions.length > 0 && <div className="operation-actions">
      {actions.map(action => <ActionButton key={action} type="button" disabled={stale || submitting}
        color={action === 'cancel' ? 'error' : 'primary'}
        aria-expanded={form?.action === action} aria-controls={form ? 'operation-action' : undefined} onClick={() => {
          if (form?.action === action) {
            document.getElementById('operation-reason')?.focus();
            return;
          }
          setError('');
          setForm({ action, reason: '', decisionId: crypto.randomUUID(), target: operation.decision_target });
        }}>{actionLabel(action)}</ActionButton>)}
    </div>}
    {form && <form id="operation-action" className="operation-form" onSubmit={submit}>
      <FormField id="operation-reason" label={`Причина действия «${actionLabel(form.action)}»`}
        required fullWidth multiline minRows={3} value={form.reason}
        slotProps={{ htmlInput: { maxLength: 2000 } }} onChange={event => setForm({ ...form, reason: event.target.value })} />
      {!operation.actions.includes(form.action) && <p role="status">Состояние изменилось. Действие больше недоступно.</p>}
      {error && <p role="alert" className="operation-error">{error}</p>}
      <div className="operation-actions">
        <ActionButton type="submit" variant="contained" color={form.action === 'cancel' ? 'error' : 'primary'}
          disabled={submitting || stale || !operation.actions.includes(form.action) || !form.reason.trim()}>
          {submitting ? 'Сохраняем…' : actionLabel(form.action)}
        </ActionButton>
        <ActionButton type="button" disabled={submitting} onClick={() => setForm(undefined)}>Закрыть форму</ActionButton>
      </div>
    </form>}
    <Stages operation={operation} />
    <details className="operation-journal"><summary>Журнал переходов</summary>
      <ol>{[...operation.transitions].reverse().map(item => <li key={item.transition_id}>
        <div className="operation-line"><strong>
          {item.stage_id ? operation.stages.find(stage => stage.stage_id === item.stage_id)?.title : 'Операция'}
          {item.attempt_id && ` · попытка ${operation.attempts.find(attempt => attempt.attempt_id === item.attempt_id)?.number}`}
        </strong><Status value={item.to_status} /></div>
        <p>{item.reason}</p>
        <div className="operation-line operation-muted"><span>{item.actor}</span><OperationTime value={item.occurred_at} /></div>
      </li>)}</ol>
    </details>
    <details className="operation-journal"><summary>Контекст запуска</summary>
      <p>Операцию подготовил: {operation.actor}</p>
      <a href={`/api/runs/snapshots/${operation.snapshot_id}`} target="_blank" rel="noreferrer">Открыть снимок и артефакты</a>
    </details>
  </article>;
}

export function OperationsPage() {
  const [selected, setSelected] = useState(() => new URLSearchParams(location.search).get('operation') ?? '');
  const [page, setPage] = useState({ page: 0, pageSize: gridPageSize });
  const [query, setQuery] = useState('');
  const [search, setSearch] = useState('');
  const [revision, setRevision] = useState(0);
  const compact = useCompact();
  const list = useResource<{ operations: Summary[] }>(
    `/api/operations?limit=${gridPageSize + 1}&offset=${page.page * gridPageSize}&search=${encodeURIComponent(search)}`,
    revision, !search, loadOperations,
  );
  const items = list.value?.operations.slice(0, gridPageSize) ?? [];
  const detail = useResource<Operation>(selected ? `/api/operations/${encodeURIComponent(selected)}` : '', revision, true);
  const refresh = () => setRevision(value => value + 1);

  function showOperation(value: string) {
    const url = new URL(location.href);
    if (value) url.searchParams.set('operation', value);
    else url.searchParams.delete('operation');
    history.replaceState(null, '', url);
    setSelected(value);
  }

  const columns = useMemo<GridColDef<Summary>[]>(() => [
    {
      field: 'operation_type', headerName: 'Операция', flex: 2, minWidth: 140, sortable: false,
      renderCell: ({ row, tabIndex }) => <ActionButton variant="text" size="small" tabIndex={tabIndex}
        className="operation-table-link" onClick={() => showOperation(row.operation_id)}>
        <span><strong>{types[row.operation_type] ?? row.operation_type}</strong>
          <small>{row.stage_title ?? row.reason}</small></span>
      </ActionButton>,
    },
    { field: 'status', headerName: 'Состояние', flex: 1, minWidth: 115, sortable: false, renderCell: ({ row }) => <Status value={row.status} /> },
    { field: 'created_at', headerName: 'Создано', width: 178, sortable: false, renderCell: ({ row }) => <OperationTime value={row.created_at} /> },
  ], []);

  function submitSearch(event: FormEvent) {
    event.preventDefault();
    setPage({ page: 0, pageSize: gridPageSize });
    setSearch(query.trim().toLocaleLowerCase('ru'));
  }

  return <div className="operations-page">
    <div className="heading operations-heading"><h1>Операции</h1><ActionButton onClick={refresh}>Обновить</ActionButton></div>
    <form className="ui-table-toolbar" onSubmit={submitSearch}>
      <FilterField label="Поиск операций" value={query} onChange={setQuery} />
      <ActionButton type="submit">Найти</ActionButton>
      {search && <ActionButton variant="text" onClick={() => {
        setQuery(''); setSearch(''); setPage({ page: 0, pageSize: gridPageSize });
      }}>Сбросить поиск</ActionButton>}
    </form>
    {list.error && <Feedback error retry={refresh}>{list.error}</Feedback>}
    <RecordsTable label="Сохранённые операции" rows={items} columns={columns} getRowId={row => row.operation_id}
      loading={list.loading} columnVisibilityModel={{ created_at: !compact }}
      paginationMode="server" rowCount={-1} paginationMeta={{ hasNextPage: (list.value?.operations.length ?? 0) > gridPageSize }}
      paginationModel={page} onPaginationModelChange={setPage}
      emptyMessage={list.error ? 'Список операций недоступен.' : search ? 'Операции по этому запросу не найдены.' : 'Пока нет операций.'} />
    <DetailPanel open={Boolean(selected)} title="Детали операции" onClose={() => showOperation('')}>
      {detail.loading && <Feedback>Загружаем этапы…</Feedback>}
      {detail.error && <Feedback error retry={refresh}>{detail.error}</Feedback>}
      {detail.value && <OperationDetails key={detail.value.operation_id} operation={detail.value} refresh={refresh} stale={Boolean(detail.error)} />}
    </DetailPanel>
  </div>;
}

async function loadOperations(resource: string, options?: RequestInit): Promise<{ operations: Summary[] }> {
  const url = new URL(resource, location.origin);
  const search = url.searchParams.get('search') ?? '';
  const offset = Number(url.searchParams.get('offset'));
  const limit = Number(url.searchParams.get('limit'));
  url.searchParams.delete('search');
  if (!search) return request(url.pathname + url.search, options);

  const batchSize = 100;
  const matches: Summary[] = [];
  for (let cursor = 0; ; cursor += batchSize) {
    const { operations } = await request<{ operations: Summary[] }>(
      `${url.pathname}?limit=${batchSize}&offset=${cursor}`, options,
    );
    for (const item of operations) {
      if ([item.operation_id, types[item.operation_type] ?? item.operation_type, item.reason,
        item.stage_title, statuses[item.status] ?? item.status].some(value => value?.toLocaleLowerCase('ru').includes(search))) {
        matches.push(item);
        if (matches.length === offset + limit) return { operations: matches.slice(offset) };
      }
    }
    if (operations.length < batchSize) return { operations: matches.slice(offset) };
  }
}
