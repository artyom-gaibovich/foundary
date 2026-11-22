export const fieldLabels = {
  key_skills: 'Ключевые навыки',
  requirements: 'Требования',
  nice_to_have: 'Будет плюсом',
  responsibilities: 'Обязанности',
  description: 'Полное описание',
};
export type Field = keyof typeof fieldLabels;
export type Source = 'niche' | 'id' | 'url' | 'text';
export type Form = {
  source: Source; value: string; search_query: string; experience: string[];
  prompt_id: number | null; limit: number; sources: Field[]; min_df: number; min_token_len: number;
};
export const initial: Form = {
  source: 'niche', value: '', search_query: '', experience: [], prompt_id: null, limit: 100,
  sources: ['key_skills', 'requirements', 'nice_to_have', 'responsibilities'], min_df: 2, min_token_len: 3,
};
export type Vacancy = {
  key: string; source: 'clickhouse' | 'url' | 'text'; vacancy_id: string | null;
  title: string | null; employer: string | null; updated_at: string | null;
  quality: 'complete' | 'partial' | 'missing' | 'unstructured';
  fields: Record<Field, string | null>; available_fields: Field[];
  extraction: { id: number; prompt_id: number; prompt_name: string | null; model: string | null; updated_at: string; human_verdict: string | null } | null;
};
export type Origin = {
  field: Field; vacancy_keys: string[]; df: number; df_pct: number; denominator: number;
  tf?: number; tf_per_doc?: number; priority: number | null;
};
export type Term = { term: string; selected: boolean; origins: Origin[] };
export type Demand = {
  mode: 'niche' | 'point'; matched_count: number; included_count: number;
  input: {
    source: Source; value: string;
    filters: Pick<Form, 'search_query' | 'experience' | 'prompt_id' | 'limit'>;
    frequency: Pick<Form, 'sources' | 'min_df' | 'min_token_len'>;
  };
  vacancies: Vacancy[]; excluded_vacancies: string[]; terms: Term[];
  field_counts: Partial<Record<Field, { denominator: number; filled: number }>>;
};
export type Workspace = { workspace_id: string; revision: number; snapshot_id: string | null; body: Demand };
export type Snapshot = { snapshot_id: string; workspace_id: string; checksum: string; created_at: string; body: Demand };

export class DemandError extends Error {
  constructor(readonly code: string, message: string) {
    super(message);
  }
}

export async function demandRequest<T>(path: string, method = 'GET', body?: object, signal?: AbortSignal): Promise<T> {
  const response = await fetch('/api/demand/' + path, {
    method, signal, headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new DemandError(error.code, error.message ?? 'Не удалось получить выборку. Повторите действие.');
  }
  return response.json();
}
