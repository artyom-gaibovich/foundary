import { SettingsError, type Method, type Profession, type Workspace } from '../settings/model';

export type SessionSummary = { session_id: string; definition_id: string; title: string; created_at: string };
export type Status = 'preparing' | 'queued' | 'running' | 'waiting_decision' | 'failed' | 'succeeded' | 'cancel_requested' | 'cancelled';
export type Turn = {
  message_id: string; text: string; created_at: string; answered_at: string | null;
  operation_id: string | null; status: Status | null; answer: string | null; decision: 'accept' | 'reject' | null;
  proposal: { expected_revision_id: string | null; changes: Record<string, unknown> } | null;
  base_revision_id: string | null; revision: number | null; stage_id: string | null;
  result_checksum: string | null; snapshot_hash: string | null; model: string | null; error_message?: string;
};
export type Session = SessionSummary & { workspace: Workspace | null; messages: Turn[] };
export type Connection = { connection_id: string; name: string; model: string; readiness?: { ready: boolean; code: string; message: string } };
export type CandidateOption = { id: string; label: string };
export type Review = { revision_ids: string[]; reason: string };
export type Finding = { code: string; reason: string; revision_ids: string[]; rule_ids: string[] };
export type Report = {
  before: Profession | null; after: Profession; examples_checked: number; can_apply: boolean;
  methods: { rule_id: string; method: Method }[]; findings: Finding[];
};

export const root = '/api/profession-design/sessions';
export const operationPath = (id: string) => '/api/operations/' + id;
export const workspacePath = (id: string) => '/api/settings/workspaces/' + id;
export const timeLabel = (date: string) => new Date(date.replace(' ', 'T')).toLocaleString('ru-RU', {
  dateStyle: 'short', timeStyle: 'short',
});
export const live = (status: Turn['status']) => ['preparing', 'queued', 'running', 'cancel_requested'].includes(status ?? '');
export const waiting = (turn?: Turn) => turn?.status === 'waiting_decision';
export const terminal = (status: Turn['status']) => status === 'succeeded' || status === 'cancelled';
export const localOperator = 'local_operator';
export const changes: Record<string, string> = {
  definition: 'Структура', rules: 'Правила', examples: 'Примеры', dictionary: 'Словарь', parent_id: 'Наследование',
};
export const proposalParts = (value: Record<string, unknown>) => Object.keys(changes)
  .filter(key => Object.hasOwn(value, key)).map(key => changes[key]);

export async function request<T>(path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const response = await fetch(path, {
    signal, method: body === undefined ? 'GET' : 'POST',
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const value = await response.json().catch(() => null);
  if (!response.ok || value === null) {
    const details = value?.details?.map((detail: { path: string; reason: string }) => ({
      ...detail, reason: detail.reason === 'additionalProperties' ? 'Есть неподдержанное свойство.' : detail.reason,
    }));
    throw new SettingsError(value?.message ?? 'Не удалось получить данные. Повторите запрос.', value?.code ?? 'NETWORK_ERROR', details ?? []);
  }
  return value;
}
