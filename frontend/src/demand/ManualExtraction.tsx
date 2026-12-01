import { useEffect, useRef, useState } from 'react';
import Stack from '@mui/material/Stack';
import { useResource } from '../resumes/model';
import { ActionButton, ConfirmAction, DetailPanel, Feedback, SelectField, StatusBadge } from '../ui/controls';
import { DemandError, demandRequest, type PromptSummary } from './model';

export type ExtractionWorkspace = {
  id: string;
  revision: number;
  promptId: number | null;
  recalculate: () => void;
  choosePrompt: (id: number) => void;
  showConflict: (error: DemandError) => void;
};

type Connection = { connection_id: string; name: string; model: string; adapter_type: string };
type Run = {
  run_id: string; state: 'queued' | 'running' | 'succeeded' | 'failed';
  prompt_id: number; prompt_name: string | null; connection_name: string | null; model: string;
  created_at: string; correlation_id: string;
  total: number; succeeded: number; failed: number; superseded: number; error_message: string | null;
};
type Item = {
  vacancy_key: string; vacancy_id: string; title: string | null;
  state: 'queued' | 'succeeded' | 'failed' | 'superseded'; error_message: string | null;
};

const runLabels = { queued: 'В очереди', running: 'Выполняется', succeeded: 'Завершено', failed: 'С ошибкой' };
const itemLabels = { queued: 'Ожидает обработки', succeeded: 'Извлечение сохранено', failed: 'Ошибка', superseded: 'Доступно более новое извлечение' };
const promptLabel = (id: number, name: string | null) => name || `Промпт №${id}`;
const extractionPath = (workspaceId: string) => `workspaces/${workspaceId}/extractions`;
const active = (run: Run) => run.state === 'queued' || run.state === 'running';
const errorMessage = (error: unknown) => error instanceof Error ? error.message : 'Повторите действие.';

export function ExtractionConfirmation({ workspace, keys, onClose, onStarted }: {
  workspace: ExtractionWorkspace; keys: string[]; onClose: () => void; onStarted: (id: string) => void;
}) {
  const [prompt, setPrompt] = useState<number | ''>(workspace.promptId ?? '');
  const [connection, setConnection] = useState('');
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const [revision, retryOptions] = useState(0);
  const request = useRef<{ key: string; id: string }>();
  const catalog = useResource<{ prompts: PromptSummary[] }>('/api/demand/catalog', revision);
  const connections = useResource<{ connections: Connection[] }>('/api/connections', revision);
  const models = connections.value?.connections.filter(model => model.adapter_type === 'openai_compatible_chat') ?? [];
  const prompts = catalog.value?.prompts ?? [];
  const chosenPrompt = prompts.some(value => value.id === prompt) ? prompt : '';
  const chosenConnection = connection || (models.length === 1 ? models[0].connection_id : '');
  const loadError = catalog.error || connections.error;

  async function start() {
    if (pending || !chosenPrompt || !chosenConnection) return;
    const body = { revision: workspace.revision, vacancy_keys: keys, prompt_id: chosenPrompt, connection_id: chosenConnection };
    const key = JSON.stringify(body);
    const id = request.current?.key === key ? request.current.id : crypto.randomUUID();
    request.current = { key, id };
    setPending(true);
    setError('');
    try {
      const run = await demandRequest<{ run_id: string }>(extractionPath(workspace.id), 'POST', { ...body, run_id: id });
      onStarted(run.run_id);
    } catch (failure) {
      if (failure instanceof DemandError && ['DEMAND_REVISION_CONFLICT', 'DEMAND_SELECTION_CONFLICT'].includes(failure.code)) {
        workspace.showConflict(failure);
        onClose();
      } else setError(errorMessage(failure));
    } finally {
      setPending(false);
    }
  }

  return <ConfirmAction title="Извлечение из вакансий" label="Запустить извлечение" onClose={onClose}
    onConfirm={() => void start()} pending={pending} confirmDisabled={Boolean(loadError) || !chosenPrompt || !chosenConnection}>
    <Stack spacing={2}>
      <p>Выбрано вакансий: {keys.length}</p>
      <SelectField fullWidth label="Промпт извлечения" value={chosenPrompt} disabled={pending || catalog.loading}
        onChange={event => setPrompt(event.target.value ? Number(event.target.value) : '')}>
        <option value="">Выберите промпт</option>
        {prompts.map(value => <option key={value.id} value={value.id}>{promptLabel(value.id, value.name)}</option>)}
      </SelectField>
      <SelectField fullWidth label="Подключение модели" value={chosenConnection} disabled={pending || connections.loading}
        onChange={event => setConnection(event.target.value)}>
        <option value="">Выберите подключение</option>
        {models.map(model => <option key={model.connection_id} value={model.connection_id}>{model.name} · {model.model}</option>)}
      </SelectField>
      {catalog.value && !prompts.length && <p>В каталоге пока нет промптов извлечения.</p>}
      {connections.value && !models.length && <p>Добавьте совместимую модель в <a href="/connections">подключениях</a>.</p>}
      {loadError && <Feedback error retry={() => retryOptions(value => value + 1)}>{loadError}</Feedback>}
      {error && <Feedback error>{error}</Feedback>}
    </Stack>
  </ConfirmAction>;
}

function progress(run: Run) {
  const handled = run.succeeded + run.failed + run.superseded;
  return `${handled} из ${run.total} · сохранено ${run.succeeded}`
    + (run.failed ? ` · с ошибкой ${run.failed}` : '')
    + (run.superseded ? ` · обновлено другим запуском ${run.superseded}` : '');
}

export function ExtractionHistory({ workspace, latest, disabled }: {
  workspace: ExtractionWorkspace; latest?: string; disabled: boolean;
}) {
  const path = extractionPath(workspace.id);
  const [revision, refresh] = useState(0);
  const [opened, setOpened] = useState<string>();
  const [retrying, setRetrying] = useState(false);
  const [error, setError] = useState('');
  const list = useResource<{ runs: Run[] }>('/api/demand/' + path, revision);
  const detail = useResource<Run & { items: Item[] }>(opened ? `/api/demand/${path}/${opened}` : undefined, revision);
  const update = () => refresh(value => value + 1);
  const hasActive = Boolean(list.value?.runs.some(active) || (detail.value && active(detail.value)));

  useEffect(() => {
    if (latest) {
      setOpened(latest);
      refresh(value => value + 1);
    }
  }, [latest]);

  useEffect(() => {
    if (!hasActive || list.error) return;
    const timer = window.setInterval(() => refresh(value => value + 1), 2500);
    return () => window.clearInterval(timer);
  }, [hasActive, list.error]);

  function open(id?: string) {
    setError('');
    setOpened(id);
  }

  async function retry(id: string) {
    setRetrying(true);
    setError('');
    try {
      await demandRequest(`${path}/${id}/retry`, 'POST');
      update();
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setRetrying(false);
    }
  }

  const run = detail.value;
  const newest = list.value?.runs.find(item => !active(item) && item.succeeded > 0);
  return <>
    {list.error && <Feedback error retry={update}>{list.error}</Feedback>}
    {!!list.value?.runs.length && <section aria-label="Запуски извлечения">
      <h3>Запуски извлечения</h3>
      {newest && <div className="ui-table-toolbar">
        <span>Результаты доступны для пересчёта по промпту «{promptLabel(newest.prompt_id, newest.prompt_name)}».</span>
        {workspace.promptId === newest.prompt_id
          ? <ActionButton size="small" disabled={disabled} onClick={workspace.recalculate}>Пересчитать выборку</ActionButton>
          : <ActionButton size="small" disabled={disabled} onClick={() => workspace.choosePrompt(newest.prompt_id)}>Выбрать промпт для расчёта</ActionButton>}
      </div>}
      <ul className="demand-list">{list.value.runs.map(item => <li key={item.run_id} className="ui-table-toolbar">
        <ActionButton size="small" variant="text" onClick={() => open(item.run_id)}>
          {promptLabel(item.prompt_id, item.prompt_name)} · {new Date(item.created_at).toLocaleString('ru-RU')}
        </ActionButton>
        <StatusBadge tone={item.state === 'failed' ? 'error' : 'default'}>{runLabels[item.state]}</StatusBadge>
        <span className="muted">{progress(item)}</span>
      </li>)}</ul>
    </section>}
    <DetailPanel open={Boolean(opened)} title="Запуск извлечения" onClose={() => open()}>
      {detail.loading && !run && <p role="status">Загружаем состояние запуска…</p>}
      {detail.error && <Feedback error retry={update}>{detail.error}</Feedback>}
      {run && <>
        <p>{promptLabel(run.prompt_id, run.prompt_name)} · {[run.connection_name, run.model].filter(Boolean).join(' · ')}</p>
        <p role="status">{runLabels[run.state]} · {progress(run)}</p>
        {run.error_message && <Feedback error>{run.error_message}</Feedback>}
        {error && <Feedback error>{error}</Feedback>}
        {run.state === 'failed' && <ActionButton disabled={retrying} onClick={() => void retry(run.run_id)}>
          Повторить незавершённые
        </ActionButton>}
        <ul className="demand-list">{run.items.map(item => <li key={item.vacancy_key}>
          <strong>{item.title || 'Вакансия без названия'}</strong>
          <div className="muted">hh-id {item.vacancy_id} · {itemLabels[item.state]}{item.error_message && ` · ${item.error_message}`}</div>
        </li>)}</ul>
        <p className="muted">Идентификатор корреляции {run.correlation_id}</p>
      </>}
    </DetailPanel>
  </>;
}
