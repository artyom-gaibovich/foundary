import { useState, type FormEvent } from 'react';
import { type Candidate } from './ResumeLibrary';
import { fileContents, importUrl, maxFileSize, maxTextLength, post, type Source } from './model';

export function ImportSource({ candidates, parent, imported, activated, onDirty }: {
  candidates: Candidate[]; parent?: Source; imported: (source: Source) => void; activated: boolean;
  onDirty?: (dirty: boolean) => void;
}) {
  const [mode, setMode] = useState(parent ? 'text' : 'file');
  const [file, setFile] = useState<File>();
  const [text, setText] = useState('');
  const [candidateId, setCandidateId] = useState('');
  const [name, setName] = useState('');
  const [target, setTarget] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const textLength = [...text].length;

  function dirty() { onDirty?.(true); }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (mode === 'file' && (!file || file.size > maxFileSize)) {
      setError(file ? 'Размер файла превышает 10 МиБ. Выберите другой файл.' : 'Выберите файл резюме.');
      return;
    }
    if (mode === 'text' && (!text.trim() || textLength > maxTextLength)) {
      setError(textLength > maxTextLength ? 'Текст превышает 200 000 символов.' : 'Вставьте текст резюме.');
      return;
    }
    setBusy(true);
    setError('');
    try {
      const meta = {
        candidate_label: candidates.find(candidate => candidate.id === candidateId)?.label ?? name.trim(),
        target: target.trim(),
        candidate_id: candidateId || null,
      };
      const source = mode === 'file' && file
        ? await post<Source>(importUrl, { ...meta, original_name: file.name, media_type: file.type, content_base64: await fileContents(file) })
        : await post<Source>(importUrl + '/text', { ...meta, source_id: parent?.artifact_id ?? null, text });
      onDirty?.(false);
      imported(source);
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return <section className={parent ? 'resume-fallback' : 'resume-panel'} aria-label={parent ? 'Восстановление текста' : 'Импорт резюме'}>
    {!parent && <>
      <h2>Импорт резюме</h2>
      <p className="muted">Загрузите файл или вставьте текст. Затем выберите профессиональное направление и языковую модель для разбора.</p>
    </>}
    <form className="resume-form" onSubmit={submit}>
      {!parent && <div className="resume-form-grid">
        {candidates.length > 0 && <label className="resume-control">Кандидат
          <select value={candidateId} onChange={event => { setCandidateId(event.target.value); dirty(); }}>
            <option value="">Новый кандидат</option>
            {candidates.map(candidate => <option value={candidate.id} key={candidate.id}>{candidate.label}</option>)}
          </select>
        </label>}
        {!candidateId && <label className="resume-control">Имя кандидата
          <input required maxLength={200} value={name} onChange={event => { setName(event.target.value); dirty(); }} />
        </label>}
        <label className="resume-control">Карьерная цель
          <input placeholder="Например, инженер по данным" maxLength={200} value={target}
            onChange={event => { setTarget(event.target.value); dirty(); }} />
        </label>
      </div>}
      {!parent && <fieldset className="resume-mode">
        <legend>Источник</legend>
        <label><input type="radio" name="resume-mode" checked={mode === 'file'} onChange={() => setMode('file')} /> Файл</label>
        <label><input type="radio" name="resume-mode" checked={mode === 'text'} onChange={() => setMode('text')} /> Вставить текст</label>
      </fieldset>}
      {mode === 'file' ? <label className="resume-control">Файл резюме
        <input type="file" accept=".txt,.md,.pdf,.docx,.html" onChange={event => { setFile(event.target.files?.[0]); dirty(); }}
          aria-describedby="resume-file-limits" />
        <small id="resume-file-limits">TXT, MD, PDF, DOCX или HTML. До 10 МиБ. PDF — до 100 страниц.</small>
      </label> : <label className="resume-control">{parent ? 'Распознанный текст' : 'Текст резюме'}
        <textarea rows={8} value={text} onChange={event => { setText(event.target.value); dirty(); }}
          aria-describedby="resume-text-limits" />
        <small id="resume-text-limits">{textLength.toLocaleString('ru-RU')} из 200 000 символов{parent ? ' · новый источник, связанный с файлом' : ''}</small>
      </label>}
      {error && <p role="alert" className="error">{error}</p>}
      <div className="resume-actions">
        <button className="resume-primary" disabled={!activated || busy} type="submit">
          {busy ? 'Сохраняем источник…' : mode === 'file' ? 'Загрузить и извлечь текст' : 'Сохранить текст'}
        </button>
      </div>
    </form>
  </section>;
}
