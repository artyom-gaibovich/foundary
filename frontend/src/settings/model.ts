import templates from './templates.json';

export type Kind = 'profession' | 'profile' | 'rule_pack';
export type Stage = 'draft' | 'active';
export type FieldType = 'text' | 'text_list' | 'integer' | 'number' | 'boolean' | 'date' | 'month' | 'enum' | 'children' | 'reference';
export type Field = { key: string; label: string; type: FieldType; required: boolean; target_type?: string; enum_values?: string[]; min_items?: number; max_items?: number; max_length?: number };
export type Section = { key: string; label: string; entity_type: string; required: boolean; repeatable: boolean };
export type Method = 'deterministic' | 'llm' | 'mixed' | 'human';
export type Detector = 'required_fields' | 'reference_integrity' | 'date_order' | 'skill_cap' | 'fact_preservation';
export type Dimension = 'mode' | 'profession' | 'specialization' | 'role' | 'grade' | 'entity_type' | 'section' | 'field' | 'platform' | 'stage';
export type Rule = {
  rule_id: string; revision_id: string; statement: string; purpose: string; provenance: string;
  severity: 'required' | 'advisory'; check_method: Method; override_policy: 'locked' | 'tighten_only' | 'editable';
  detector?: Detector; parameters: { max_skills?: number }; scope: Partial<Record<Dimension, string[]>>;
  overrides_revision_id?: string; examples: string[]; active: boolean; conflicts_with?: string[];
};
export type Structure = {
  format_version: string; definition_id: string; revision_id: string; profession_key: string; label: string;
  types: Record<string, { fields: Field[] }>; sections: Section[]; bindings: Record<string, string>;
  checks: { rule_id: string; method: Method; detector?: Detector }[]; presentations: string[];
};
export type Value = string | string[] | number | boolean;
export type Entity = { id: string; type: string; values: Record<string, Value>; source_refs: string[] };
export type ExampleDocument = {
  format_version: string; document_id: string; version_id: string; resume_id: string; candidate_id: string;
  structure_revision_id: string; sections: Record<string, string[]>; entities: Entity[];
  sources: { id: string; kind: string; artifact_ref: string; locator: string }[];
};
export type Achievement = Record<'what' | 'how' | 'result', string>;
export type Example = { label: string; document: ExampleDocument; achievement_reviews: Record<string, Achievement> };
export type Profession = {
  structure: Structure; examples: Example[]; dictionary: { term: string; aliases: string[] }[];
  parent_id: string | null; rules: Rule[];
};
export type Preset = 'balance' | 'techie' | 'monster';
export type Policy = 'honest' | 'augment' | 'overreach';
export type Profile = { key: string; label: string; preset: Preset; rules: Rule[] };
export type Pack = { key: string; label: string; placement: 'general' | 'platform'; rules: Rule[] };
export type Settings = Profession | Profile | Pack;
export type Summary = {
  definition_id: string; kind: Kind; key: string; label: string; active_label: string | null;
  active_revision_id: string | null; latest_revision_id: string; latest_stage: Stage;
};
export type Entry = { revision_id: string; body: Settings; stage: Stage };
export type Workspace = Summary & { latest: Entry; active: Entry | null };
export type History = Entry & { actor: string; reason: string; created_at: string; restored_from: string | null };
export const methods: Record<Method, string> = {
  deterministic: 'Детерминированная', llm: 'Модельная', mixed: 'Смешанная', human: 'Ручная',
};
export const detectors: Record<Detector, string> = {
  required_fields: 'Проверка обязательных полей', reference_integrity: 'Целостность связей', date_order: 'Порядок дат',
  skill_cap: 'Предел навыков', fact_preservation: 'Сохранение фактов',
};
export const dimensions: Record<Dimension, string> = {
  mode: 'Режим', profession: 'Направление', specialization: 'Специализация', role: 'Роль', grade: 'Грейд',
  entity_type: 'Тип записи', section: 'Раздел', field: 'Поле', platform: 'Площадка', stage: 'Этап',
};
export const presets: Record<Preset, string> = { balance: 'balance · Сбалансированная', techie: 'techie · Технический акцент', monster: 'monster · Плотная' };
export const policies: Record<Policy, string> = { honest: 'honest · По подтверждённым фактам', augment: 'augment · Вопросы кандидату', overreach: 'overreach · Помеченные дополнения' };
export const kindNames: Record<Kind, string> = { profession: 'Направление', profile: 'Профиль подачи', rule_pack: 'Набор правил' };

export const id = () => crypto.randomUUID();
export const isProfession = (body: Settings): body is Profession => 'structure' in body;
export const titleOf = (body: Settings) => isProfession(body) ? body.structure.label : body.label;
export const keyOf = (body: Settings) => isProfession(body) ? body.structure.profession_key : body.key;
export const isIt = (structure: Structure) => structure.profession_key === 'it' || structure.checks.some(check => ['CR-006', 'LOG-001'].includes(check.rule_id));

export function exampleDocument(structure: Structure): ExampleDocument {
  return {
    format_version: '1.0', document_id: id(), version_id: id(), resume_id: id(), candidate_id: id(),
    structure_revision_id: structure.revision_id, sections: Object.fromEntries(structure.sections.map(section => [section.key, []])),
    entities: [], sources: [],
  };
}

export function directionTemplate(type: 'it' | 'teacher' | 'empty'): Profession {
  if (type === 'empty') {
    return {
      structure: {
        format_version: '1.0', definition_id: id(), revision_id: id(), profession_key: 'new_direction', label: '',
        types: { person: { fields: [{ key: 'name', label: 'Имя', type: 'text', required: true }] } },
        sections: [{ key: 'personal', label: 'Основные сведения', entity_type: 'person', required: true, repeatable: false }],
        bindings: {}, checks: [], presentations: ['markdown'],
      },
      parent_id: null, dictionary: [], rules: [], examples: [],
    };
  }
  const template = structuredClone(templates[type]) as unknown as Profession;
  const newIds = new Map<string, string>();
  const replace = (value: string) => {
    if (!newIds.has(value)) newIds.set(value, id());
    return newIds.get(value)!;
  };
  template.structure.definition_id = replace(template.structure.definition_id);
  template.structure.revision_id = replace(template.structure.revision_id);
  for (const example of template.examples) {
    const doc = example.document;
    for (const key of ['document_id', 'resume_id', 'version_id', 'candidate_id', 'structure_revision_id'] as const) doc[key] = replace(doc[key]);
    doc.sections = Object.fromEntries(Object.entries(doc.sections).map(([key, ids]) => [key, ids.map(replace)]));
    for (const source of doc.sources) source.id = replace(source.id);
    for (const entity of doc.entities) {
      entity.id = replace(entity.id);
      entity.source_refs = entity.source_refs.map(replace);
      for (const field of template.structure.types[entity.type].fields) {
        const value = entity.values[field.key];
        if ((field.type === 'children' || field.type === 'reference') && Array.isArray(value)) entity.values[field.key] = value.map(replace);
      }
    }
    example.achievement_reviews = Object.fromEntries(Object.entries(example.achievement_reviews).map(([key, value]) => [replace(key), value]));
  }
  return template;
}

export function newRule(): Rule {
  return {
    rule_id: '', revision_id: id(), statement: '', purpose: '', provenance: 'Ручная настройка оператора',
    severity: 'required', check_method: 'human', override_policy: 'editable', parameters: {}, scope: {}, examples: [], active: true,
  };
}

export type Detail = { path: string; reason: string };
export class SettingsError extends Error {
  constructor(message: string, readonly code: string, readonly details: Detail[]) { super(message); }
}

export async function api<T>(path: string, options?: { method?: string; body?: unknown; signal?: AbortSignal }): Promise<T> {
  const response = await fetch('/api/settings' + path, {
    method: options?.method, signal: options?.signal,
    headers: options?.body ? { 'Content-Type': 'application/json' } : undefined,
    body: options?.body ? JSON.stringify(options.body) : undefined,
  });
  const value = await response.json().catch(() => null);
  if (!response.ok || value === null) throw new SettingsError(value?.message ?? 'Сервис настроек недоступен. Повторите запрос.', value?.code ?? 'NETWORK_ERROR', value?.details ?? []);
  return value;
}
