import { useEffect, useRef, useState, type FormEvent } from 'react';
import { post, running, useResource } from '../resumes/model';
import { ActionButton, Feedback, FormField } from '../ui/controls';
import { letterStatuses, originalVacancyLink, saveLetter, type LetterEntry } from './letter';

export function CoverLetterResult({ operationId, onReset }: { operationId: string; onReset: () => void }) {
  const [revision, refresh] = useState(0);
  const [busy, setBusy] = useState(false);
  const [retryError, setRetryError] = useState('');
  const entry = useResource<LetterEntry>(`/api/employer/cover-letter/${operationId}`, revision);
  const current = entry.value;
  const active = Boolean(current && running(current.status));
  const reload = () => refresh(value => value + 1);

  useEffect(() => {
    if (!active || entry.loading || entry.error) return;
    const timer = window.setTimeout(() => refresh(value => value + 1), 1600);
    return () => window.clearTimeout(timer);
  }, [active, entry.loading, entry.error, revision]);

  async function retryOperation() {
    setBusy(true);
    setRetryError('');
    try {
      await post(`/api/operations/${operationId}/retry`, {
        actor: 'local_operator', reason: 'Повтор подготовки сопроводительного письма',
      });
      reload();
    } catch (failure) {
      setRetryError(failure instanceof Error ? failure.message : 'Не удалось повторить подготовку письма.');
    } finally {
      setBusy(false);
    }
  }

  const link = originalVacancyLink(current?.vacancy.url);
  const text = current?.letter ?? current?.result?.text;
  return <section className="cover-letter-section" aria-labelledby="letter-result-heading">
    <h2 id="letter-result-heading">{current?.vacancy.title || 'Сопроводительное письмо'}</h2>
    {current?.vacancy.employer && <p className="muted">{current.vacancy.employer}</p>}
    {entry.loading && !current && <p role="status">Загружаем состояние операции…</p>}
    {entry.error && <Feedback error retry={reload}>{entry.error}</Feedback>}
    {current && <p className="cover-letter-status" role="status">{letterStatuses[current.status] ?? current.status}</p>}
    {current?.error_message && <Feedback error>{current.error_message}</Feedback>}
    {retryError && <Feedback error>{retryError}</Feedback>}
    {current?.status === 'failed' && <ActionButton disabled={busy} onClick={() => void retryOperation()}>
      Повторить подготовку
    </ActionButton>}
    {current && text && <LetterDraft key={current.result_id} entry={current} text={text} onSaved={reload} />}
    <div className="cover-letter-actions">
      {link && <a href={link} target="_blank" rel="noopener noreferrer">Открыть вакансию на hh.ru</a>}
      <ActionButton variant="text" onClick={onReset}>Новое письмо</ActionButton>
    </div>
  </section>;
}

function LetterDraft({ entry, text, onSaved }: { entry: LetterEntry; text: string; onSaved: () => void }) {
  const [draft, setDraft] = useState(text);
  const [savedRevision, setSavedRevision] = useState(entry.letter_revision);
  const [saving, setSaving] = useState(false);
  const [dirty, setDirty] = useState(!entry.letter_revision);
  const [error, setError] = useState('');
  const [copyStatus, setCopyStatus] = useState('');
  const input = useRef<HTMLTextAreaElement>(null);

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!entry.result_id || saving || !draft.trim()) return;
    setSaving(true);
    setError('');
    try {
      const saved = await saveLetter(entry.operation_id, entry.result_id, savedRevision, draft);
      setSavedRevision(saved.revision);
      setDirty(false);
      onSaved();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Не удалось сохранить письмо.');
    } finally {
      setSaving(false);
    }
  }

  async function copy() {
    setCopyStatus('');
    try {
      await navigator.clipboard.writeText(draft);
      setCopyStatus('Письмо скопировано.');
    } catch {
      input.current?.focus();
      input.current?.select();
      setCopyStatus('Буфер обмена недоступен. Скопируйте выделенный текст вручную.');
    }
  }

  return <form className="cover-letter-flow" onSubmit={save}>
    <FormField fullWidth multiline minRows={8} maxRows={18} label="Текст письма"
      value={draft} disabled={saving} inputRef={input} required
      slotProps={{ htmlInput: { maxLength: 12000 } }}
      onChange={event => { setDraft(event.target.value); setDirty(true); setCopyStatus(''); }} />
    {error && <Feedback error>{error}</Feedback>}
    <div className="cover-letter-actions">
      <ActionButton type="button" variant="contained" disabled={saving || !draft.trim()} onClick={() => void copy()}>
        Скопировать письмо
      </ActionButton>
      <ActionButton type="submit" disabled={saving || !dirty || !draft.trim()}>
        {saving ? 'Сохраняем…' : 'Сохранить письмо'}
      </ActionButton>
    </div>
    {copyStatus && <p role="status">{copyStatus}</p>}
  </form>;
}
