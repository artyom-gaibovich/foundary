import { useId, useState } from 'react';
import { useResource } from '../resumes/model';
import { ActionButton, DetailPanel, Feedback, FormDialog, SelectField } from '../ui/controls';
import { type Form, type Prompt, type PromptSummary } from './model';

export function ExtractionPrompt({ value, prompts, update, loading, compact = false }: {
  value: Form['prompt_id']; prompts: PromptSummary[]; update: (value: Form['prompt_id']) => void; loading: boolean;
  compact?: boolean;
}) {
  const fieldId = useId();
  const [open, setOpen] = useState(false);
  const [revision, reload] = useState(0);
  const detail = useResource<Prompt>(open && value ? `/api/demand/extraction-prompts/${value}` : undefined, revision);
  const missing = value !== null && !prompts.some(prompt => prompt.id === value);
  const title = detail.value?.name || 'Промпт извлечения';
  const close = () => setOpen(false);
  const content = <>
    {detail.loading && <p role="status">Загружаем промпт…</p>}
    {detail.error && <Feedback error retry={() => reload(current => current + 1)}>{detail.error}</Feedback>}
    {detail.value && <>
      <p className="muted">{detail.value.model ? `Модель · ${detail.value.model}` : 'Модель не указана'}</p>
      <p className="preformatted">{detail.value.prompt_text || 'Сохранённая инструкция отсутствует.'}</p>
    </>}
  </>;

  return <div className="demand-prompt">
    <SelectField id={fieldId} fullWidth label="Промпт извлечения" value={value ?? ''} disabled={loading}
      selectProps={compact ? {
        SelectDisplayProps: { 'aria-labelledby': fieldId + '-label' },
        MenuProps: { slotProps: { paper: { sx: { maxHeight: 'min(13rem, 50vh)', overscrollBehavior: 'contain' } } } },
      } : undefined}
      onChange={event => update(event.target.value ? Number(event.target.value) : null)}>
      <option value="">{compact ? 'Последнее доступное' : 'Последнее доступное извлечение'}</option>
      {missing && <option value={value}>{`Промпт №${value} · вне каталога`}</option>}
      {prompts.map(prompt => <option key={prompt.id} value={prompt.id}>{prompt.name || `Промпт №${prompt.id}`}</option>)}
    </SelectField>
    {value === null ? <p className="muted">В этом режиме у вакансий могут быть разные промпты.</p>
      : <ActionButton size="small" onClick={() => setOpen(true)} disabled={loading}>Посмотреть промпт</ActionButton>}
    {compact ? open && <FormDialog title={title} onClose={close}>
      {content}
      <ActionButton autoFocus size="small" onClick={close}>Закрыть</ActionButton>
    </FormDialog> : <DetailPanel open={open} onClose={close} title={title}>{content}</DetailPanel>}
  </div>;
}
