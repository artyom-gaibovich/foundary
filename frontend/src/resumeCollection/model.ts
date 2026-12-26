import { useEffect, useState } from 'react';
import { api } from '../resumes/model';

export const collection = '/api/resume-collection';
export const catalog = '/api/resume-catalog';
export const number = (count: number) => count.toLocaleString('ru-RU');
export const timestamp = (value: string) => new Date(value).toLocaleString('ru-RU', {
  day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit',
});

type Conditions = {
  query?: string; work_format?: string[]; experience?: string[]; salary_from?: number | null; salary_to?: number | null;
};
export type Settings = Conditions & {
  query: string; period_days: number; area?: string; profession_experience?: string; filter_exp_industry?: string;
  filter_exp_period?: string; professional_role?: string; employment_form?: string[]; job_search_status?: string[];
  business_trip_readiness?: string[]; relocation?: string; currency_code?: string; only_with_salary?: boolean;
  skill?: string[]; verified_skills?: string[]; language?: string[]; education_level?: string[]; pos?: string[];
  logic?: string; exp_period?: string; exp_company_size?: string; extra?: string; exclude?: string;
};
export type Draft = {
  name: string; settings: Settings; enabled: boolean; local_time: string; timezone: string; revision: number;
};
export const triggers = { manual: 'Вручную', once: 'Разовый', scheduled: 'По расписанию' };
export const states = {
  queued: 'В очереди', running: 'В работе', succeeded: 'Завершён', failed: 'Ошибка', stopped: 'Остановлен', skipped: 'Пропущен',
};
type State = keyof typeof states;
type Counts = { new: number; updated: number; unchanged: number };
export type Job = Draft & Counts & {
  job_id: string; run_id: string | null; last_state: State | null; last_at?: string; next_at: string | null;
};
export type Origin = { run_id: string; job_id: string | null; name: string; created_at: string; trigger: keyof typeof triggers };
export type Run = Origin & Counts & {
  state: State; resume_at: string | null; search_total: number | null; search_available: number | null;
  found: number | null; unavailable: number; error_message: string | null;
};
export type Filters = Conditions & {
  region?: string; skills?: string[]; status?: string[]; only_complete?: boolean; run_id?: string | null; job_id?: string | null;
};
export type Selection = {
  selection_id: string; name: string; kind: 'manual' | 'dynamic'; filters: Filters; revision: number; count: number;
};
export type Row = {
  hh_id: string; title: string; region?: string; total_experience?: string; complete: boolean;
  updated_at: string | null; collected_at: string; salary?: string | null;
};
export type Result = { total: number; rows: Row[] };
export type Scope = { ids?: string[]; filters?: Filters; selection_id?: string };

export const jsonHeaders = { 'Content-Type': 'application/json' };
export function save<T>(url: string, value?: object, method = 'POST') {
  return api<T>(url, { method, headers: value && jsonHeaders, body: JSON.stringify(value) });
}

export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function perform(action: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      await action();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Не удалось выполнить действие.');
    } finally {
      setBusy(false);
    }
  }
  return { busy, error, clear: () => setError(''), perform };
}

// Ответ предыдущего поиска не должен попадать в счётчик или в выгрузку после изменения условий.
export function useSearch<T>(path: string, data?: object, delay = 0, revision = 0) {
  const body = JSON.stringify(data);
  const [state, setState] = useState<{ body: string; value?: T; error?: string }>();
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (!body) {
      setState(undefined);
      return;
    }
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      try {
        const value = await api<T>(path, { method: 'POST', headers: jsonHeaders, body, signal: controller.signal });
        if (!controller.signal.aborted) setState({ body, value });
      } catch (reason) {
        if (!controller.signal.aborted) setState({ body, error: reason instanceof Error ? reason.message : 'Не удалось загрузить данные.' });
      }
    }, delay);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [body, path, delay, revision, attempt]);
  const current = state?.body === body ? state : undefined;
  return { value: current?.value, error: current?.error, retry: () => { setState(undefined); setAttempt(n => n + 1); } };
}

export function invalidSalary({ salary_from: from, salary_to: to }: Conditions) {
  if ([from, to].some(n => n != null && (!Number.isInteger(n) || n < 0))) return 'Доход указывается целым неотрицательным числом.';
  return from != null && to != null && from > to ? 'Нижняя граница дохода больше верхней.' : '';
}
