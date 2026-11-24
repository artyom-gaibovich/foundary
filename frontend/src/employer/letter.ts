import { api } from '../resumes/model';

export type LetterEntry = {
  operation_id: string;
  version_id: string;
  status: string;
  vacancy: VacancyCard;
  result_id: string | null;
  error_message: string | null;
  letter: string | null;
  letter_revision: number;
  result: { text?: string } | null;
};

export type VacancyCard = {
  key: string;
  title: string | null;
  employer: string | null;
  url: string | null;
  fields: Record<string, string | null>;
};

export const letterStatuses: Record<string, string> = {
  preparing: 'Подготавливаем запуск', queued: 'В очереди', running: 'Исполнитель готовит письмо',
  waiting_decision: 'Черновик готов', succeeded: 'Письмо сохранено', failed: 'Не удалось подготовить письмо',
  cancelled: 'Операция отменена', cancel_requested: 'Операция отменяется',
};

export function originalVacancyLink(value: string | null | undefined) {
  try {
    const url = new URL(value?.trim() ?? '');
    if (url.protocol === 'https:' && (url.hostname === 'hh.ru' || url.hostname.endsWith('.hh.ru'))
      && !url.port && !url.username && !url.password && /^\/vacancy\/[0-9]{1,20}\/?$/.test(url.pathname)) {
      return url.origin + url.pathname.replace(/\/$/, '');
    }
  } catch {
    return undefined;
  }
  return undefined;
}

export function saveLetter(operationId: string, resultId: string, expectedRevision: number, text: string) {
  return api<{ revision: number }>(`/api/employer/${operationId}/letter`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ result_id: resultId, expected_revision: expectedRevision, text }),
  });
}
