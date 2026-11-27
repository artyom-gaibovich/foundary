import type { Definition, Finding, ResumeBody, Status } from '../resumes/model';

export const adaptationUrl = '/api/adaptations';
export const operationUrl = (id: string) => `/api/operations/${id}`;
export const reviewUrl = (id: string) => `${adaptationUrl}/${id}/review`;

export type SourceChoice = { version_id: string; label: string | null; profession: string; gate: 'weak' | 'pass'; accepted_at: string };
export type DemandChoice = { snapshot_id: string; mode: 'niche' | 'point'; label: string | null; revision: number; created_at: string };
export type Choices = { sources: SourceChoice[]; demand: DemandChoice[] };
export type Reference = { entity_id: string; field: string; source_refs: string[] };
export type Evidence = Omit<Reference, 'source_refs'> & { term: string; reason: string };
export type Term = {
  term: string; channel: number; source_field: string; df_pct: number; priority: number;
  lexical_match: { covered: boolean; tokens: string[]; places: Reference[] };
  evidence_refs: Reference[]; semantic_assessment: { status: string; reason: string };
  target_entity_id: string | null; target_field: string | null;
  origins: { vacancy_keys: string[]; df: number; denominator: number }[];
  enrichment_kind: string;
};
export type Rules = { effective_rules: { source: string; rule: { rule_id: string; statement: string; revision_id: string } }[] };
type TitleChange = { entity_id: string; field: string; before: string | null; after: string };
export type Plan = {
  plan_id: string; approval_hash: string; base_version_id: string; profile: string; max_skills: number; profile_guidance: string;
  mode: 'niche' | 'point'; policy: string | null; channel1_skills: Term[]; channel2_terms: Term[];
  gap: Term[]; candidates: Term[]; inject: Term[]; effective_rules: Rules; warnings: string[];
  coverage: { supported: number; lexical_matches: number; gap: number };
  generation_document: ResumeBody; evidence_locations: (Reference & { values: string[] })[];
  refinement?: { method: string; entity_id: string; field: string };
  target_role?: string; headline?: TitleChange | null; operation_id?: string;
  job_options?: { entity_id: string; title: string; company?: string | null }[];
  job_titles?: TitleChange[];
};
export type Change = {
  entity_id: string; field: string | null; category: string; before: unknown; after: unknown;
  origin: string; plan_terms: string[]; rule_refs: string[]; evidence_refs: Reference[];
  model_explanation: { text: string } | null;
};
export type Review = {
  result_id: string; human: { status: Status; reason: string } | null;
  body: { status: Status; findings: Finding[]; human_rules: Record<string, string>; changes: Change[];
    semantic: { rule_id: string; status: Status | 'not_run'; message?: string }[];
    additions: { term: string; entity_id: string; field: string; kind: 'confirmed' | 'overreach' }[];
    coverage: { term: string; covered: boolean; evidence_refs: Reference[] }[] };
};
export type Adaptation = {
  operation_id: string; operation_type: string; snapshot_id: string; status: string; revision: number; model: string;
  actions: string[]; decision_target?: { expected_revision: number; snapshot_hash: string; target_hash: string; stage_id: string };
  stages: { error_message?: string; input: { plan: Plan }; result?: { payload: { document: ResumeBody } } }[];
  acceptance: { status: string; version_id?: string; error_message?: string } | null;
};
export type Context = { snapshot: { body: { source_document: ResumeBody; definition: Definition & { bindings: Record<string, string> };
  demand: { snapshot_id: string }; executor?: { connection_id: string }; adaptation: { target: { role?: string; grade?: string } } } } };

export const profiles = { balance: 'Сбалансированная подача', techie: 'Технический акцент', monster: 'Плотная подача' };
export const policies = { honest: 'Honest · Подтверждённый опыт', augment: 'Augment · Уточнение опыта', overreach: 'Overreach · Помеченные дополнения' };
export const dates = (value: string) => new Date(value).toLocaleString('ru-RU', { dateStyle: 'short', timeStyle: 'short' });
export function valuesText(value: unknown): string {
  if (value == null) return '—';
  if (Array.isArray(value)) return value.map(String).join('\n');
  if (typeof value === 'object') return Object.values(value).map(valuesText).join('\n');
  return String(value);
}
