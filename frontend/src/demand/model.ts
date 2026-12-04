export const fieldLabels = {
  key_skills: 'Ключевые навыки',
  requirements: 'Требования',
  nice_to_have: 'Будет плюсом',
  responsibilities: 'Обязанности',
  description: 'Полное описание',
};
export type Field = keyof typeof fieldLabels;
export type Source = 'niche' | 'id' | 'url' | 'text';
export const maxSample = 1500;
export type SearchFilters = {
  search_query: string; collection_query: string; publication_days: number | null;
  unknown_publication: 'include' | 'exclude' | 'only'; experience: string[];
  prompt_id: number | null; limit: number | null; collection_run_id?: string | null;
};
export type Frequency = { sources: Field[]; min_df: number; min_token_len: number };
export type Form = SearchFilters & Frequency & { source: Source; value: string };
export const initial: Form = {
  source: 'niche', value: '', search_query: '', collection_query: '', publication_days: 30,
  unknown_publication: 'include', experience: [], prompt_id: null, limit: 100,
  sources: ['key_skills', 'requirements', 'nice_to_have', 'responsibilities'], min_df: 2, min_token_len: 3,
};
export type Vacancy = {
  key: string; source: 'clickhouse' | 'url' | 'text'; vacancy_id: string | null;
  title: string | null; employer: string | null; updated_at: string | null;
  published_at?: string | null; archived?: boolean | null;
  quality: 'complete' | 'partial' | 'missing' | 'unstructured';
  fields: Record<Field, string | null>; available_fields: Field[];
  extraction: { id: number; prompt_id: number; prompt_name: string | null; model: string | null; updated_at: string; human_verdict: string | null } | null;
};
export type Origin = {
  field: Field; vacancy_keys: string[]; df: number; df_pct: number; denominator: number;
  tf?: number; tf_per_doc?: number; priority: number | null;
};
export type Term = { term: string; selected: boolean; origins: Origin[] };
export type DemandInput = {
  source: Source; value: string;
  filters: Pick<SearchFilters, 'search_query' | 'experience' | 'prompt_id' | 'limit'> & Partial<SearchFilters>;
  frequency: Frequency;
};
export type SelectionSummary = { selection_id: string; name: string; revision: number; auto_extract?: boolean };
export type Selection = SelectionSummary & { body: DemandInput & { auto_extract?: boolean } };
export type PromptSummary = { id: number; name: string | null; model: string | null };
export type Prompt = PromptSummary & { prompt_text: string; revision: string; deleted: boolean };
export type PromptDetail = Prompt & { affected_selections: Pick<SelectionSummary, 'selection_id' | 'name' | 'auto_extract'>[] };
export const promptLabel = (id: number, name: string | null) => name || `Промпт №${id}`;
export type Catalog = { collection_queries: string[]; prompts: PromptSummary[]; max_sample: number };
export type Demand = {
  mode: 'niche' | 'point'; matched_count: number; included_count: number;
  input: DemandInput;
  selection?: { id: string; name: string; revision: number };
  vacancies: Vacancy[]; excluded_vacancies: string[]; terms: Term[];
  field_counts: Partial<Record<Field, { denominator: number; filled: number }>>;
};
export type Workspace = { workspace_id: string; revision: number; snapshot_id: string | null; body: Demand };
export type SnapshotSummary = { snapshot_id: string; revision: number; created_at: string };
export type Snapshot = SnapshotSummary & { workspace_id: string; checksum: string; body: Demand };

export class DemandError extends Error {
  constructor(readonly code: string, message: string) {
    super(message);
  }
}

export async function demandRequest<T>(path: string, method = 'GET', body?: object, signal?: AbortSignal): Promise<T> {
  const response = await demandResponse(path, method, body, signal);
  return response.json();
}

export async function demandResponse(path: string, method: string, body?: object, signal?: AbortSignal): Promise<Response> {
  const response = await fetch('/api/demand/' + path, {
    method, signal, headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new DemandError(error.code, error.message ?? 'Не удалось получить выборку. Повторите действие.');
  }
  return response;
}
