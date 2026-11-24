import { useId, useState } from 'react';
import { api, useResource } from './model';
import './export.css';

const formats = { markdown: 'Markdown', pdf: 'PDF', docx: 'DOCX' } as const;
type Format = keyof typeof formats;
type Block = { kind: 'heading' | 'paragraph' | 'bullet_list' | 'key_value' | 'link'; text: string; label: string; level: number };
type Preview = { blocks: Block[]; formats: Record<Format, { available: boolean; message?: string }> };
type Artifact = { artifact_id: string; format: Format; created_at?: string };

function PreviewDocument({ blocks, heading }: { blocks: Block[]; heading: string }) {
  const content = [];
  for (let index = 0; index < blocks.length; index += 1) {
    const block = blocks[index];
    if (block.kind === 'heading') {
      const Heading = block.level === 1 ? 'h4' : block.level === 2 ? 'h5' : 'h6';
      content.push(<Heading key={index}>{block.text}</Heading>);
    } else if (block.kind === 'bullet_list') {
      const start = index;
      const items = [block.text];
      while (blocks[index + 1]?.kind === 'bullet_list' && blocks[index + 1].level === block.level) {
        index += 1;
        items.push(blocks[index].text);
      }
      content.push(<ul key={start}>{items.map((item, offset) => <li key={offset}>{item}</li>)}</ul>);
    } else {
      content.push(<p key={index}>{block.label && <strong>{block.label}: </strong>}{block.text}</p>);
    }
  }
  return <div className="export-preview" role="region" aria-labelledby={heading} tabIndex={0}>{content}</div>;
}

export function ExportPanel({ versionId }: { versionId: string }) {
  const base = `/api/versions/${versionId}/exports`;
  const heading = useId();
  const [format, setFormat] = useState<Format>('pdf');
  const [previewRevision, setPreviewRevision] = useState(0);
  const [listRevision, setListRevision] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [created, setCreated] = useState<Artifact>();
  const preview = useResource<Preview>(`${base}/preview`, previewRevision);
  const history = useResource<{ exports: Artifact[] }>(base, listRevision);
  const selected = preview.value?.formats[format];

  async function issue() {
    setBusy(true);
    setError('');
    setCreated(undefined);
    try {
      setCreated(await api<Artifact>(`${base}/${format}`, { method: 'POST' }));
      setListRevision(value => value + 1);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Не удалось подготовить файл.');
    } finally {
      setBusy(false);
    }
  }

  return <div className="export-workspace">
    {preview.loading && <p role="status" className="notice">Готовим предпросмотр…</p>}
    {preview.error && <div role="alert" className="notice error"><p>{preview.error}</p>
      <button onClick={() => setPreviewRevision(value => value + 1)}>Повторить проверку</button>
    </div>}
    {preview.value && <>
      <div className="resume-actions export-actions">
        <label className="resume-control">Формат
          <select value={format} disabled={busy} onChange={event => { setFormat(event.target.value as Format); setError(''); }}>
            {Object.entries(formats).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select>
        </label>
        <button className="resume-primary" disabled={busy || !selected?.available || Boolean(preview.error)} onClick={issue}>
          {busy ? 'Готовим файл…' : 'Подготовить файл'}
        </button>
        {format === 'pdf' && selected?.available && <a href={`${base}/preview/pdf`} target="_blank" rel="noreferrer">Открыть макет PDF</a>}
      </div>
      {selected?.message && <p role="status" className="notice">{selected.message}</p>}
      {error && <p role="alert" className="notice error">{error}</p>}
      {created && <p role="status" className="notice">Файл готов. <a href={`${base}/${created.artifact_id}/download`}>Скачать {formats[created.format]}</a></p>}
      <h3 id={heading}>Предпросмотр содержания</h3>
      <PreviewDocument blocks={preview.value.blocks} heading={heading} />
    </>}
    {history.error && <div role="alert" className="notice error"><p>{history.error}</p>
      <button onClick={() => setListRevision(value => value + 1)}>Повторить загрузку файлов</button>
    </div>}
    {Boolean(history.value?.exports.length) && <div><h3>Сохранённые файлы</h3><ul className="export-history">
      {history.value?.exports.map(artifact => <li key={artifact.artifact_id}>
        <a href={`${base}/${artifact.artifact_id}/download`}>Скачать {formats[artifact.format]}</a>
        {artifact.created_at && <time dateTime={artifact.created_at}>{new Date(artifact.created_at).toLocaleString('ru-RU')}</time>}
      </li>)}
    </ul></div>}
  </div>;
}
