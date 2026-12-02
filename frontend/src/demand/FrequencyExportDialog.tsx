import { useEffect, useId, useMemo, useState } from 'react';
import { Box, Checkbox, Dialog, DialogActions, DialogContent, DialogTitle, FormControlLabel, FormGroup, Stack } from '@mui/material';
import { useResource } from '../resumes/model';
import { ActionButton, Feedback } from '../ui/controls';
import { ExtractionPrompt } from './DemandCatalog';
import { demandRequest, demandResponse, fieldLabels, type Catalog, type Form } from './model';

const sectionLabels = {
  skills: fieldLabels.key_skills,
  requirements: fieldLabels.requirements,
  responsibilities: fieldLabels.responsibilities,
  nice_to_have: fieldLabels.nice_to_have,
};
type Section = keyof typeof sectionLabels;
const allSections = Object.keys(sectionLabels) as Section[];
type Coverage = { covered: number; total: number };

export type FrequencyExportWorkspace = { id: string; revision: number; promptId: Form['prompt_id'] };

function archiveName(disposition: string) {
  const filename = /(?:^|;)\s*filename=(?:"([^"]+)"|([^;]+))/i.exec(disposition);
  const fallback = filename?.[1] ?? filename?.[2]?.trim() ?? 'frequency-export.zip';
  const encoded = /(?:^|;)\s*filename\*=UTF-8'[^']*'([^;]+)/i.exec(disposition);
  if (!encoded) return fallback;
  try {
    return decodeURIComponent(encoded[1].trim());
  } catch {
    return fallback;
  }
}

export function FrequencyExportDialog({ workspace, keys, onClose }: {
  workspace: FrequencyExportWorkspace; keys: string[]; onClose: () => void;
}) {
  const titleId = useId();
  const [sections, setSections] = useState(allSections);
  const [promptId, setPromptId] = useState(workspace.promptId ?? null);
  const [catalogRevision, reloadCatalog] = useState(0);
  const [previewRevision, reloadPreview] = useState(0);
  const [preview, setPreview] = useState<{ request: object; value?: Coverage; error?: string }>();
  const [downloading, setDownloading] = useState(false);
  const [downloadError, setDownloadError] = useState('');
  const needsCoverage = sections.some(section => section !== 'skills');
  const catalog = useResource<Catalog>(needsCoverage ? '/api/demand/catalog' : undefined, catalogRevision);
  const path = 'workspaces/' + encodeURIComponent(workspace.id) + '/frequency-export';
  const request = useMemo(() => ({
    revision: workspace.revision, vacancy_keys: keys, sections, prompt_id: needsCoverage ? promptId : null,
  }), [workspace.revision, keys, sections, needsCoverage, promptId]);
  const currentPreview = preview?.request === request ? preview : undefined;

  useEffect(() => {
    if (!needsCoverage) return;
    const controller = new AbortController();
    demandRequest<Coverage>(path + '/preview', 'POST', request, controller.signal).then(value => {
      if (!controller.signal.aborted) setPreview({ request, value });
    }).catch(error => {
      if (!controller.signal.aborted) setPreview({ request, error: error.message });
    });
    return () => controller.abort();
  }, [needsCoverage, path, request, previewRevision]);

  const canDownload = sections.length > 0 && !downloading && (!needsCoverage || Boolean(currentPreview?.value));

  async function download() {
    if (!canDownload) return;
    setDownloading(true);
    setDownloadError('');
    try {
      const response = await demandResponse(path, 'POST', request);
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement('a');
      link.href = url;
      link.download = archiveName(response.headers.get('Content-Disposition') ?? '');
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
      onClose();
    } catch (error) {
      setDownloadError(error instanceof Error ? error.message : 'Не удалось скачать архив.');
    } finally {
      setDownloading(false);
    }
  }

  return <Dialog open fullWidth maxWidth="sm" aria-labelledby={titleId}
    slotProps={{ paper: { sx: {
      bgcolor: 'background.paper', backgroundImage: 'none',
      border: 1, borderColor: 'divider', borderRadius: 2,
    } } }}
    onClose={downloading ? undefined : onClose}>
    <DialogTitle id={titleId} sx={{ fontWeight: 700, pb: 1 }}>Экспорт частот</DialogTitle>
    <DialogContent>
      <Stack spacing={2} sx={{ pt: 0.5 }}>
        <div className="muted">Выбрано вакансий: {keys.length}</div>
        <Box component="fieldset" sx={{ m: 0, p: 0, border: 0, minWidth: 0 }}>
          <legend>Разделы пакета</legend>
          <FormGroup sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' }, mt: 0.5 }}>
            {allSections.map(section => <FormControlLabel key={section} label={sectionLabels[section]}
              control={<Checkbox size="small" checked={sections.includes(section)} disabled={downloading}
                onChange={(_, checked) => {
                  setDownloadError('');
                  setSections(current => checked ? [...current, section] : current.filter(item => item !== section));
                }} />} />)}
          </FormGroup>
        </Box>
        {needsCoverage && <>
          <Box sx={{ pt: 2, borderTop: 1, borderColor: 'divider' }}>
            <ExtractionPrompt compact value={promptId} prompts={catalog.value?.prompts ?? []}
              loading={downloading || catalog.loading} update={value => {
                setDownloadError('');
                setPromptId(value);
              }} />
          </Box>
          {catalog.error && <Feedback error retry={() => reloadCatalog(value => value + 1)}>{catalog.error}</Feedback>}
          {currentPreview?.error
            ? <Feedback error retry={() => {
              setPreview(undefined);
              reloadPreview(value => value + 1);
            }}>{currentPreview.error}</Feedback>
            : <Box role="status" sx={{ color: 'text.secondary', fontSize: '0.875rem' }}>
              {currentPreview?.value
                ? `Покрытие извлечениями: ${currentPreview.value.covered} из ${currentPreview.value.total} вакансий.`
                : 'Проверяем покрытие извлечениями…'}
              {currentPreview?.value && <Box sx={{ mt: 0.5 }}>
                Пустые поля не дают терминов. Проценты считаются от всех выбранных вакансий.
              </Box>}
            </Box>}
        </>}
        {downloadError && <Feedback error>{downloadError}</Feedback>}
      </Stack>
    </DialogContent>
    <DialogActions sx={{ px: 3, py: 2, borderTop: 1, borderColor: 'divider' }}>
      <ActionButton autoFocus disabled={downloading} onClick={onClose}>Отмена</ActionButton>
      <ActionButton variant="contained" disabled={!canDownload} onClick={() => void download()}>
        {downloading ? 'Готовим ZIP…' : 'Скачать ZIP'}
      </ActionButton>
    </DialogActions>
  </Dialog>;
}
