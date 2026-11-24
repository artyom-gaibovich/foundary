import { useEffect, useState } from 'react';

export const importUrl = '/api/resume-imports';
export const maxFileSize = 10 * 1024 * 1024;
export const maxTextLength = 200_000;

export type Entity = { id: string; type: string; values: Record<string, unknown>; source_refs: string[] };
export type EntityInput = Omit<Entity, 'source_refs'>;
export type Citation = { id: string; kind: string; artifact_ref: string; locator: string };
export type ResumeBody = {
  version_id: string; structure_revision_id: string; sections: Record<string, string[]>;
  entities: Entity[]; sources: Citation[];
};
export type Version = {
  version_id: string; candidate_id: string; resume_id: string; body: ResumeBody;
  actor: string; reason: string; accepted_at: string;
};
export type Field = {
  key: string; label: string; type: string; required: boolean; target_type?: string;
  max_length?: number; max_items?: number; enum_values?: string[];
};
export type Section = { key: string; label: string; entity_type: string; repeatable: boolean; required: boolean };
export type Definition = {
  label: string; definition_id?: string; revision_id?: string; bindings?: Record<string, string>;
  sections: Section[]; types: Record<string, { label: string; fields: Field[] }>;
};
export type Direction = {
  definition_id: string; kind: string; label: string; active_label: string | null; active_revision_id: string | null;
};
export type Connection = { connection_id: string; name: string; model: string; readiness?: { ready: boolean; message: string } };
export type Operation = {
  operation_id: string; operation_type: string; status: string; draft_id?: string | null; review_draft_id?: string | null;
};
export type OperationDetail = Operation & {
  stages: { error_message?: string | null; error_code?: string | null }[];
  decision_target?: { expected_revision: number; snapshot_hash: string; target_hash: string; stage_id: string };
};
export type Extraction = { status: 'extracted'; text: string; parser: string; missing_pages: number[] }
  | { status: 'error'; code: string; message: string };
export type Source = {
  artifact_id: string; original_name: string; byte_size: number; checksum: string; created_at: string;
  provenance: { kind: string; candidate_id: string; candidate_label: string; resume_id: string; target: string; pasted_from: string | null };
  status?: string; extraction?: Extraction | null; operations?: Operation[];
};
export type Status = 'pass' | 'weak' | 'fail';
export type Gate = Status | 'not_run';
export type Finding = { rule_id: string; severity: Status; message: string; path: string | null; entity_id: string | null };
export type Rule = { rule_id: string; method: string; statement: string; severity: string };
export type Report = {
  report_id: string; actor: string; created_at: string; operation_id: string | null;
  body: { status: Status; findings: Finding[]; scores?: Record<string, Status>; executor?: { model: string } };
};
export type Draft = {
  draft_id: string; definition: Definition; document: ResumeBody; rules: Rule[]; questions: string[];
  gaps: { path: string; entity_id: string | null; message: string; question: string }[];
  review_hash: string; gate: Gate; successor_id: string | null; source_artifact_id: string | null;
  reports: Partial<Record<'deterministic' | 'llm' | 'human', Report>>;
  accepted: { version_id: string; gate: Status } | null; operations: Operation[];
};

export const gateLabels: Record<Gate, string> = {
  pass: 'Проверено', weak: 'Есть ограничения', fail: 'Проверка не пройдена', not_run: 'Ожидает проверки',
};

export const running = (status: string) => ['preparing', 'queued', 'running', 'cancel_requested'].includes(status);

export class ResumeRequestError extends Error {
  constructor(message: string, readonly status: number, readonly code?: string) { super(message); }
}

export async function api<T>(url: string, options?: RequestInit): Promise<T> {
  const response = await fetch(url, options);
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    type Detail = { path?: string; reason?: string; rules?: { source: string; rule: { rule_id: string } }[] };
    const detail = error.details?.slice(0, 3).map((item: Detail) => {
      const sources = item.rules?.map(entry => `${entry.rule.rule_id} (${entry.source})`).join(', ');
      return [item.path, item.reason, sources].filter(Boolean).join(' · ');
    }).join(' ');
    throw new ResumeRequestError([error.message || 'Не удалось получить данные. Повторите попытку.', detail].filter(Boolean).join(' '),
      response.status, error.code);
  }
  return response.json();
}

export function post<T>(url: string, body: unknown): Promise<T> {
  return api<T>(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
}

export function useResource<T>(url: string | undefined, revision: number, fallback404 = false) {
  const [state, setState] = useState<{ url?: string; value?: T; error?: string; loading: boolean }>({ loading: Boolean(url) });
  useEffect(() => {
    if (!url) return;
    const controller = new AbortController();
    setState(current => ({ url, loading: true, value: current.url === url ? current.value : undefined }));
    api<T>(url, { signal: controller.signal }).then(value => setState({ url, loading: false, value })).catch(error => {
      if (controller.signal.aborted) return;
      setState(current => ({ url, loading: false, value: current.url === url ? current.value : undefined,
        error: fallback404 && error.status === 404 ? undefined : error.message }));
    });
    return () => controller.abort();
  }, [url, revision, fallback404]);
  return state.url === url ? state : { url, loading: Boolean(url) };
}

export function fileContents(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(',', 2)[1]);
    reader.onerror = () => reject(new Error('Файл недоступен. Выберите его ещё раз.'));
    reader.readAsDataURL(file);
  });
}

export function versionName(version: Version): string {
  const personal = version.body.entities.find(entity => entity.type === 'person' || entity.type === 'resume');
  return String(personal?.values.full_name ?? personal?.values.name ?? 'Кандидат без имени');
}
