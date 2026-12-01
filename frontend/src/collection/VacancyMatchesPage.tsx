import { useState, type FormEvent } from 'react';
import { post, useResource } from '../resumes/model';
import { ActionButton, Feedback } from '../ui/controls';
import { VacancySubscriptions } from './VacancySubscriptions';
import { VacancyPush } from './VacancyPush';
import '../employer/cover-letter.css';

type Match = {
  hh_id: string;
  card: { title: string; employer: string; url: string };
  skipped: boolean;
  versions: { version_id: string; name: string; result: {
    score: number; reason: string; matches: { vacancy: string; resume: string }[]; gaps: string[];
  } }[] | null;
};
const matchId = new URLSearchParams(location.search).get('match');

export function VacancyMatchesPage() {
  const [revision, reload] = useState(0);
  const [offset, setOffset] = useState(0);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const list = useResource<{ matches: Match[] }>('/api/vacancy-matches?offset=' + offset, revision);
  const highlighted = useResource<Match>(matchId ? '/api/vacancy-matches/' + encodeURIComponent(matchId) : undefined, revision);
  const refresh = () => reload(value => value + 1);

  async function run(action: () => Promise<unknown>) {
    setPending(true); setError('');
    try { await action(); refresh(); }
    catch (failure) { setError(failure instanceof Error ? failure.message : 'Действие не удалось.'); }
    finally { setPending(false); }
  }

  const rows = (list.value?.matches ?? []).filter(item => item.hh_id !== highlighted.value?.hh_id);
  return <div className="cover-letter-page">
    <h1>Совпадения с вакансиями</h1>
    <div className="cover-letter-flow">
      <VacancyPush />
      <section className="cover-letter-section" aria-labelledby="match-feed-heading">
        <h2 id="match-feed-heading">Лента</h2>
        <ActionButton onClick={refresh} disabled={list.loading}>Обновить</ActionButton>
        {list.loading && !list.value && <p role="status">Загружаем совпадения…</p>}
        {(highlighted.error || list.error) && <Feedback error retry={refresh}>{highlighted.error || list.error}</Feedback>}
        {!list.loading && list.value && !rows.length && !highlighted.value && <p>Совпадений пока нет.</p>}
        {error && <Feedback error>{error}</Feedback>}
        {[...(highlighted.value ? [highlighted.value] : []), ...rows].map(item => <article className="cover-letter-vacancy" key={item.hh_id}>
          <h3>{item.card.title}</h3>
          <p className="muted">{item.card.employer}{item.skipped ? ' · Пропущена' : ''}</p>
          <div className="cover-letter-actions">
            <a href={item.card.url} target="_blank" rel="noreferrer">Открыть на hh.ru</a>
            {!item.skipped && <ActionButton disabled={pending} onClick={() => void run(() => post('/api/vacancy-matches/' + item.hh_id + '/skip', {}))}>Пропустить</ActionButton>}
          </div>
          {item.versions?.map((version, index) => <details key={version.version_id} open={index === 0}>
            <summary>{index === 0 ? 'Рекомендуемая версия' : 'Альтернативная версия'} · {version.name} · {version.result.score}/100</summary>
            <p>{version.result.reason}</p>
            {version.result.matches.map((pair, index) => <p key={index}>Вакансия: «{pair.vacancy}» · Резюме: «{pair.resume}»</p>)}
            {version.result.gaps.length > 0 && <p>Пробелы: {version.result.gaps.join(' · ')}</p>}
            <a href={'/cover-letter?' + new URLSearchParams({ match_id: item.hh_id, version_id: version.version_id })}>Подготовить письмо</a>
          </details>)}
        </article>)}
        <div className="cover-letter-actions">
          {offset > 0 && <ActionButton onClick={() => setOffset(offset - 50)}>Назад</ActionButton>}
          {list.value?.matches.length === 50 && <ActionButton onClick={() => setOffset(offset + 50)}>Дальше</ActionButton>}
        </div>
      </section>
      <VacancySubscriptions />
    </div>
  </div>;
}
