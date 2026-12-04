import { useState, type FormEvent } from 'react';
import { useResource } from '../resumes/model';
import { ActionButton, ConfirmAction, Feedback, FormField } from '../ui/controls';
import { DemandError, demandRequest, demandResponse, promptLabel, type Prompt, type PromptDetail, type PromptSummary } from './model';

type Draft = { name: string; prompt_text: string; revision?: string };
type Catalog = { value?: { prompts: PromptSummary[] }; loading: boolean; error?: string };

export function ExtractionPrompts({ catalog, reloadCatalog, onChanged }: {
  catalog: Catalog; reloadCatalog: () => void; onChanged: (deleted?: number) => void;
}) {
  const [selected, setSelected] = useState<number>();
  const [draft, setDraft] = useState<Draft>();
  const [deleting, setDeleting] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error>();
  const [notice, setNotice] = useState('');
  const [revision, refresh] = useState(0);
  const path = selected ? `extraction-prompts/${selected}` : undefined;
  const detail = useResource<Prompt>(path && `/api/demand/${path}`, revision);
  const deletion = useResource<PromptDetail>(deleting && path ? `/api/demand/${path}` : undefined, revision);
  const conflict = error instanceof DemandError && error.code === 'DEMAND_PROMPT_CONFLICT';
  const prompts = catalog.value?.prompts ?? [];
  const current = detail.value;

  function choose(id?: number) {
    setSelected(id);
    setDraft(undefined);
    setNotice('');
    setError(undefined);
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!draft || busy || conflict || !draft.name.trim() || !draft.prompt_text.trim()) return;
    setBusy(true);
    setError(undefined);
    try {
      const saved = await demandRequest<Prompt>(path ?? 'extraction-prompts', path ? 'PUT' : 'POST', draft);
      setSelected(saved.id);
      setDraft(undefined);
      setNotice('Промпт сохранён.');
      refresh(value => value + 1);
      onChanged();
    } catch (failure) {
      setError(failure instanceof Error ? failure : new Error('Не удалось сохранить промпт.'));
    } finally {
      setBusy(false);
    }
  }

  async function updateDraftRevision() {
    if (!path || busy) return;
    setBusy(true);
    try {
      const latest = await demandRequest<Prompt>(path);
      if (latest.deleted) throw new Error('Промпт уже удалён. Скопируйте текст, чтобы создать новый промпт.');
      setDraft(value => value && { ...value, revision: latest.revision });
      setError(undefined);
      setNotice('Загружена актуальная редакция. Ваши правки можно проверить перед сохранением.');
    } catch (failure) {
      setError(failure instanceof Error ? failure : new Error('Не удалось загрузить промпт.'));
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    if (!selected || !path || !deletion.value || deletion.loading || busy || conflict) return;
    setBusy(true);
    setError(undefined);
    try {
      await demandResponse(`${path}?revision=${encodeURIComponent(deletion.value.revision)}`, 'DELETE');
      choose();
      setDeleting(false);
      setNotice('Промпт удалён.');
      onChanged(selected);
    } catch (failure) {
      setError(failure instanceof Error ? failure : new Error('Не удалось удалить промпт.'));
    } finally {
      setBusy(false);
    }
  }

  return <section className="demand-prompts" aria-labelledby="demand-prompts-heading">
    <header className="demand-prompts-heading">
      <h2 id="demand-prompts-heading">Промпты извлечения</h2>
      <ActionButton variant="contained" disabled={Boolean(draft) || busy} onClick={() => {
        choose();
        setDraft({ name: '', prompt_text: '' });
      }}>Добавить промпт</ActionButton>
    </header>
    {notice && <Feedback>{notice}</Feedback>}
    {catalog.loading && <p className="muted" role="status">Загружаем промпты…</p>}
    {catalog.error && <Feedback error retry={reloadCatalog}>{catalog.error}</Feedback>}
    {!catalog.loading && !catalog.error && !prompts.length && !draft && !selected && <p className="muted">
      Промптов извлечения пока нет.
    </p>}
    <div className="demand-prompts-layout">
      {!!prompts.length && <ul className="demand-prompts-list" aria-label="Список промптов">
        {prompts.map(prompt => <li key={prompt.id}>
          <ActionButton fullWidth variant="text" aria-pressed={selected === prompt.id} disabled={Boolean(draft) || busy}
            onClick={() => choose(prompt.id)}>{promptLabel(prompt.id, prompt.name)}</ActionButton>
        </li>)}
      </ul>}
      <div className="demand-prompts-editor">
        {draft ? <form className="demand-prompt-form" onSubmit={save}>
          <h3>{selected ? 'Редактирование промпта' : 'Новый промпт'}</h3>
          <FormField autoFocus fullWidth required label="Название" value={draft.name} disabled={busy}
            onChange={event => setDraft({ ...draft, name: event.target.value })} />
          <FormField fullWidth required multiline minRows={8} maxRows={18} label="Текст промпта" value={draft.prompt_text}
            disabled={busy} onChange={event => setDraft({ ...draft, prompt_text: event.target.value })} />
          {error && <Feedback error>{error.message}</Feedback>}
          {conflict && <ActionButton size="small" disabled={busy} onClick={() => void updateDraftRevision()}>
            Загрузить текущую редакцию
          </ActionButton>}
          <div className="demand-prompt-actions">
            <ActionButton disabled={busy} onClick={() => { setDraft(undefined); setError(undefined); }}>Отмена</ActionButton>
            <ActionButton variant="contained" type="submit" disabled={busy || conflict || !draft.name.trim() || !draft.prompt_text.trim()}>
              Сохранить
            </ActionButton>
          </div>
        </form> : <>
          {detail.loading && <p role="status" className="muted">Загружаем промпт…</p>}
          {detail.error && <Feedback error retry={() => refresh(value => value + 1)}>{detail.error}</Feedback>}
          {!detail.loading && current && <>
            <h3>{promptLabel(current.id, current.name)}</h3>
            <div className="demand-prompt-text">{current.prompt_text || 'Сохранённая инструкция отсутствует.'}</div>
            {current.deleted ? <Feedback>Промпт удалён.</Feedback> : <div className="demand-prompt-actions">
              <ActionButton disabled={busy} onClick={() => {
                setNotice('');
                setDraft({ name: current.name ?? '', prompt_text: current.prompt_text, revision: current.revision });
              }}>Редактировать</ActionButton>
              <ActionButton color="error" disabled={busy} onClick={() => {
                setError(undefined);
                setDeleting(true);
              }}>Удалить промпт</ActionButton>
            </div>}
          </>}
        </>}
      </div>
    </div>
    {deleting && <ConfirmAction title="Удаление промпта" label="Удалить промпт" danger pending={busy}
      confirmDisabled={Boolean(deletion.error || !deletion.value || deletion.value.deleted || deletion.loading || conflict)}
      onClose={() => { setDeleting(false); setError(undefined); }} onConfirm={() => void remove()}>
      {deletion.loading && <p role="status">Проверяем настройки отбора…</p>}
      {deletion.error && <Feedback error retry={() => refresh(value => value + 1)}>{deletion.error}</Feedback>}
      {!deletion.loading && deletion.value && (deletion.value.deleted ? <p>Промпт уже удалён.</p> : <>
        <p>Удалить «{promptLabel(deletion.value.id, deletion.value.name)}»?</p>
        {!!deletion.value.affected_selections.length && <>
          <p>Промпт используют следующие настройки отбора. Авторазбор в них будет отключён. Критерии отбора сохранятся.</p>
          <ul>{deletion.value.affected_selections.map(item => <li key={item.selection_id}>
            {item.name} · {item.auto_extract ? 'авторазбор включён' : 'авторазбор выключен'}
          </li>)}</ul>
        </>}
        <p>История запусков и результаты останутся доступны.</p>
      </>)}
      {error && <Feedback error retry={conflict ? () => { setError(undefined); refresh(value => value + 1); } : undefined}>
        {error.message}
      </Feedback>}
    </ConfirmAction>}
  </section>;
}
