import { useEffect, useRef, useState, type FormEvent } from 'react';
import './connections.css';

const provider = 'openai_compatible_chat';
const codex = 'codex_host_runner';

type Adapter = typeof provider | typeof codex;
type Readiness = { ready: boolean; code: string; message: string };
type Connection = {
  connection_id: string;
  revision_id: string;
  name: string;
  adapter_type: Adapter;
  model: string;
  endpoint: string | null;
  checked_at: string | null;
  credential: { configured: boolean; mask: string | null; updated_at: string | null };
  readiness: Readiness;
};
type ConnectionList = {
  connections: Connection[];
  runner: Readiness & { models: string[] };
  vault: { available: boolean };
};
type Draft = {
  name: string;
  adapter_type: Adapter;
  model: string;
  endpoint: string;
  key: string;
  clear: boolean;
};

const blank: Draft = { name: '', adapter_type: provider, model: '', endpoint: '', key: '', clear: false };
const label = (adapter: Adapter) => adapter === codex ? 'Codex runner на хосте' : 'Провайдер модели';
const formatTime = (value: string) => new Date(value).toLocaleString('ru-RU', { dateStyle: 'short', timeStyle: 'short' });

async function request<T>(url: string, method = 'GET', body?: object, signal?: AbortSignal): Promise<T> {
  const response = await fetch(url, {
    method, signal, cache: 'no-store',
    ...(body && { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(error.message ?? 'Не удалось связаться с приложением. Повторите действие.');
  }
  if (response.status === 204) return undefined as T;
  return response.json();
}

function StatusPill({ state }: { state: Readiness }) {
  const unchecked = ['NOT_CHECKED', 'CHECK_EXPIRED'].includes(state.code);
  return <span className={`connection-status ${unchecked ? 'unverified' : state.ready ? 'available' : 'unavailable'}`}>
    {unchecked ? 'Требуется проверка' : state.ready ? 'Готово' : 'Недоступно'}
  </span>;
}

export function ConnectionsPage() {
  const [data, setData] = useState<ConnectionList>();
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [selected, setSelected] = useState<Connection>();
  const [draft, setDraft] = useState<Draft>(blank);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState('');
  const [confirmDelete, setConfirmDelete] = useState(false);
  const nameInput = useRef<HTMLInputElement>(null);
  const editor = useRef<HTMLHeadingElement>(null);

  function reload(signal?: AbortSignal) {
    return request<ConnectionList>('/api/connections', 'GET', undefined, signal)
      .then(value => { setData(value); setLoadError(''); return value; })
      .catch((cause: Error) => {
        if (!signal?.aborted) setLoadError(cause.message);
        return undefined;
      })
      .finally(() => { if (!signal?.aborted) setLoading(false); });
  }

  useEffect(() => {
    const pending = new AbortController();
    void reload(pending.signal);
    return () => pending.abort();
  }, []);

  function open(connection?: Connection) {
    setSelected(connection);
    setDraft(connection ? {
      name: connection.name, adapter_type: connection.adapter_type, model: connection.model,
      endpoint: connection.endpoint ?? '', key: '', clear: false,
    } : blank);
    setConfirmDelete(false);
    setError('');
    setNotice('');
    editor.current?.scrollIntoView({ block: 'nearest' });
    nameInput.current?.focus({ preventScroll: true });
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError('');
    setNotice('');
    setBusy('save');
    try {
      const url = selected ? `/api/connections/${selected.connection_id}` : '/api/connections';
      const row = await request<Connection>(url, selected ? 'PUT' : 'POST', {
        name: draft.name.trim(), adapter_type: draft.adapter_type, model: draft.model.trim(),
        endpoint: draft.adapter_type === provider ? draft.endpoint.trim() : null,
        expected_revision: selected?.revision_id ?? null,
        new_key: draft.key || null, clear_key: draft.clear,
      });
      const refreshed = await reload();
      setSelected(refreshed?.connections.find(item => item.connection_id === row.connection_id) ?? row);
      setDraft(value => ({ ...value, name: row.name, model: row.model, endpoint: row.endpoint ?? '', key: '', clear: false }));
      setNotice('Подключение сохранено.');
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy('');
    }
  }

  async function check(connection: Connection) {
    setBusy(connection.connection_id);
    setNotice('');
    setError('');
    try {
      const result = await request<Readiness>(`/api/connections/${connection.connection_id}/check`, 'POST');
      await reload();
      setNotice(`${connection.name} · ${result.message}`);
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy('');
    }
  }

  async function remove() {
    if (!selected) return;
    setBusy('delete');
    setError('');
    try {
      await request(`/api/connections/${selected.connection_id}?expected_revision=${selected.revision_id}`, 'DELETE');
      open();
      setNotice('Подключение удалено.');
      await reload();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy('');
    }
  }

  const useProvider = draft.adapter_type === provider;
  return <div className="connections-page">
    <header className="heading">
      <div><h1>Подключения</h1><p>Выбранная модель и адрес сохраняются в снимке запуска.</p></div>
      <button disabled={Boolean(busy) || loading} onClick={() => { setLoading(true); void reload(); }}>Обновить статусы</button>
    </header>
    {loadError && <div className="notice error" role="alert">{loadError}</div>}
    {loading && !data && <p role="status" className="notice">Загружаем подключения…</p>}
    {data && <section className="connection-pane" aria-labelledby="connection-editor">
      <form onSubmit={save}>
        <div className="connection-editor-heading">
          <h2 ref={editor} id="connection-editor">{selected ? 'Настройки подключения' : 'Новое подключение'}</h2>
          {selected && <button type="button" disabled={Boolean(busy)} onClick={() => open()}>Добавить подключение</button>}
        </div>
        <fieldset disabled={Boolean(busy)}>
          <div className="connection-fields">
            <label>Название
              <input ref={nameInput} required value={draft.name} maxLength={140} placeholder="Например, основной провайдер"
                onChange={event => setDraft({ ...draft, name: event.target.value })} />
            </label>
            <label>Тип исполнителя
              <select disabled={Boolean(selected)} value={draft.adapter_type}
                onChange={event => setDraft({ ...draft, adapter_type: event.target.value as Adapter, endpoint: '', key: '', clear: false })}>
                <option value={provider}>Провайдер модели · OpenAI-compatible</option>
                <option value={codex}>Codex runner на хосте</option>
              </select>
            </label>
          </div>
          <label>Модель
            <input required value={draft.model} maxLength={160} list={useProvider ? undefined : 'connection-runner-models'}
              placeholder="Идентификатор модели" autoCapitalize="none" spellCheck={false}
              onChange={event => setDraft({ ...draft, model: event.target.value })} />
          </label>
          <datalist id="connection-runner-models">{data.runner.models.map(model => <option key={model} value={model} />)}</datalist>
          {useProvider && <>
            <label>Адрес API
              <input required type="url" value={draft.endpoint} maxLength={2048} spellCheck={false}
                placeholder="https://api.example.com/v1/chat/completions" aria-describedby="connection-endpoint-hint"
                onChange={event => setDraft({ ...draft, endpoint: event.target.value })} />
            </label>
            <p id="connection-endpoint-hint" className="connection-hint">Укажите полный адрес Chat Completions, включая <code>/chat/completions</code>.</p>
            <label>Новый ключ
              <input type="password" autoComplete="new-password" value={draft.key} maxLength={4096}
                disabled={draft.clear || !data.vault.available} aria-describedby="connection-key-hint"
                placeholder={selected?.credential.configured ? 'Пустое поле сохраняет прежний ключ' : 'Введите ключ, если его требует провайдер'}
                onChange={event => setDraft({ ...draft, key: event.target.value })} />
            </label>
            <p id="connection-key-hint" className="connection-hint">
              {selected?.credential.configured
                ? <>Сохранён <strong>{selected.credential.mask}</strong>{selected.credential.updated_at && <> · {formatTime(selected.credential.updated_at)}</>}</>
                : data.vault.available ? 'Ключ сохраняется в зашифрованном виде.' : 'Хранилище ключей закрыто. Проверьте файл master key.'}
            </p>
            {selected?.credential.configured && <label className="connection-checkbox">
              <input type="checkbox" checked={draft.clear} onChange={event => setDraft({ ...draft, clear: event.target.checked, key: '' })} />
              Очистить сохранённый ключ
            </label>}
          </>}
          {!useProvider && <p className="connection-hint">Выполните <code>codex login</code> на хосте и запустите runner с выбранной моделью.</p>}
        </fieldset>
        <div className="connection-actions">
          <button className="connection-primary" disabled={Boolean(busy)}>{busy === 'save' ? 'Сохраняем…' : 'Сохранить настройки'}</button>
          {selected && <button type="button" disabled={Boolean(busy)} onClick={() => setConfirmDelete(true)}>Удалить подключение</button>}
        </div>
        {confirmDelete && <div className="connection-confirm">
          <p>Удалить «{selected?.name}» и сохранённый ключ?</p>
          <div className="connection-actions">
            <button type="button" className="connection-delete" disabled={Boolean(busy)} onClick={() => void remove()}>Удалить</button>
            <button type="button" disabled={Boolean(busy)} onClick={() => setConfirmDelete(false)}>Оставить</button>
          </div>
        </div>}
      </form>
      {error && <p className="connection-feedback error" role="alert">{error}</p>}
      {notice && <p className="connection-feedback" role="status">{notice}</p>}
      <section className="connection-list" aria-labelledby="saved-connections">
        <h2 id="saved-connections">Сохранённые подключения</h2>
        {!data.connections.length && <p className="connection-hint">Сохраните первое подключение, чтобы проверить модель.</p>}
        <ul>
          {data.connections.map(connection => <li key={connection.connection_id} className="connection-row">
            <div className="connection-row-detail">
              <h3>{connection.name}</h3>
              <p>{label(connection.adapter_type)} · <strong>{connection.model}</strong></p>
              {connection.endpoint && <p className="connection-endpoint">{connection.endpoint}</p>}
              <p>{connection.readiness.message}
                {connection.adapter_type === provider && connection.checked_at && <> <time dateTime={connection.checked_at}>{formatTime(connection.checked_at)}</time></>}
              </p>
            </div>
            <div className="connection-row-controls">
              <StatusPill state={connection.readiness} />
              <div className="connection-actions">
                <button disabled={Boolean(busy)} onClick={() => open(connection)} aria-label={`Настроить ${connection.name}`}>Настроить</button>
                <button disabled={Boolean(busy)} onClick={() => void check(connection)}
                  aria-label={`Проверить готовность: ${connection.name}`}>
                  {busy === connection.connection_id ? 'Проверяем…' : 'Проверить готовность'}
                </button>
              </div>
            </div>
          </li>)}
        </ul>
      </section>
      <section className="connection-row connection-runner" aria-labelledby="host-runner">
        <div className="connection-row-detail">
          <h2 id="host-runner">Codex runner на хосте</h2>
          <p>{data.runner.message}</p>
          {data.runner.models.length > 0 && <p>Доступные модели · {data.runner.models.join(', ')}</p>}
        </div>
        <StatusPill state={data.runner} />
      </section>
    </section>}
  </div>;
}
