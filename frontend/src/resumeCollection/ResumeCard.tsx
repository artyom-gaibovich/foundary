import { useState } from 'react';
import { useResource } from '../resumes/model';
import { Feedback, StatusBadge } from '../ui/controls';
import { Tabs } from './fields';
import { catalog, number, timestamp, triggers, type Origin, type Selection } from './model';

type Skill = { name: string; level?: string };
type Resume = {
  title?: string; region?: string; total_experience?: string; job_search_status?: string; about?: string;
  salary?: { amount: number; currency: string; text?: string }; work_format?: string[]; employment?: string[];
  relocation?: string; business_trips?: string; specializations?: string[]; courses?: string[]; certificates?: string[];
  skills?: Skill[]; languages?: Skill[];
  education?: { year?: string; institution?: string; program?: string; level?: string }[];
  experience?: { company?: string; industry?: string; period?: string; position?: string; description?: string }[];
};
type Version = { version: number; collected_at: string; updated_at?: string; published_at?: string; complete: boolean; resume: Resume };
type Card = {
  hh_id: string; url: string; first_seen: string; last_seen: string; runs: Origin[]; available: boolean;
  published_at?: string; updated_at?: string;
  selections: Pick<Selection, 'selection_id' | 'name' | 'kind'>[]; versions: Version[];
};

const line = (...parts: (string | undefined)[]) => parts.filter(Boolean).join(' · ');
const date = (value: string) => new Date(value).toLocaleDateString('ru-RU');

function Contents({ version }: { version: Version }) {
  const d = version.resume;
  const conditions = line(d.specializations?.join(', '), d.employment?.join(', '), d.job_search_status, d.relocation, d.business_trips);
  return <>
    {!version.complete && <Feedback>Неполная карточка. Доступны только данные выдачи.</Feedback>}
    <h3>{line('Опыт работы', d.total_experience)}</h3>
    {d.experience?.map((work, i) => <section key={i}>
      <strong>{line(work.position, work.company)}</strong>
      <small>{line(work.period, work.industry)}</small>
      {work.description && <p className="preformatted">{work.description}</p>}
    </section>)}
    {!!d.skills?.length && <div className="rc-row">{d.skills.map((skill, i) =>
      <StatusBadge key={i}>{line(skill.name, skill.level)}</StatusBadge>)}</div>}
    {d.about && <section><h3>Обо мне</h3><p className="preformatted">{d.about}</p></section>}
    {!!d.education?.length && <section><h3>Образование</h3>
      {d.education.map((item, i) => <div key={i}>{line(item.year, item.institution, item.program, item.level)}</div>)}</section>}
    {!!d.courses?.length && <section><h3>Курсы</h3>{d.courses.map((course, i) => <div key={i}>{course}</div>)}</section>}
    {!!d.certificates?.length && <section><h3>Сертификаты</h3>{d.certificates.map((item, i) => <div key={i}>{item}</div>)}</section>}
    {!!d.languages?.length && <section><h3>Языки</h3>{d.languages.map((item, i) => <div key={i}>{line(item.name, item.level)}</div>)}</section>}
    {conditions && <section><h3>Условия работы</h3>{conditions}</section>}
  </>;
}

export function ResumeCard({ id, revision, add, download, next, openList, openRun }: {
  id: string; revision: number; add: () => void; download: () => void; next?: () => void;
  openList: (id: string) => void; openRun: (id: string) => void;
}) {
  const [attempt, retry] = useState(0);
  const [tab, setTab] = useState(0);
  const [version, setVersion] = useState<number>();
  const result = useResource<Card>(catalog + '/cards/' + encodeURIComponent(id), revision + attempt);
  const card = result.value;
  const current = card?.versions.find(v => v.version === version) || card?.versions[0];
  if (result.error) return <Feedback error retry={() => retry(n => n + 1)}>{result.error}</Feedback>;
  if (!card || !current) return <p role="status">{result.loading ? 'Открываем резюме…' : 'Версии резюме недоступны.'}</p>;
  const d = current.resume;
  const latest = current === card.versions[0];
  const updated = (latest && card.updated_at) || current.updated_at;
  const published = (latest && card.published_at) || current.published_at;
  const salary = d.salary?.text || (d.salary?.amount != null ? number(d.salary.amount) + ' ' + d.salary.currency : 'Доход не указан');
  const jobCount = new Set(card.runs.map(run => run.job_id).filter(Boolean)).size;
  return <article className="rc-sheet rc-card">
    <div className="rc-scroll rc-stack">
      <div className="rc-between"><h2>{d.title || 'Без названия'}</h2>
        <a href={card.url} target="_blank" rel="noreferrer">На hh.ru ↗</a></div>
      <small>{line(d.region, salary, d.work_format?.join(', '))}</small>
      <Tabs labels={['Резюме', 'Задания · ' + jobCount, 'Выборки · ' + card.selections.length]} active={tab} change={setTab} />
      {tab === 0 && <>
        <div className="rc-between">
          <small>{updated ? 'Обновлено ' + date(updated) : 'Дата обновления неизвестна'}</small>
          <select aria-label="История версий" value={current.version} onChange={event => setVersion(Number(event.target.value))}>
            {card.versions.map((v, index) => <option key={v.version} value={v.version}>
              Версия {v.version} · {index ? date(v.collected_at) : 'текущая'}
            </option>)}
          </select>
        </div>
        {card.available === false && <Feedback>При последней проверке резюме на hh.ru было недоступно.</Feedback>}
        <Contents version={current} />
        <small>{line(published ? 'Опубликовано ' + date(published) : undefined,
          'Версия сохранена ' + timestamp(current.collected_at))}</small>
      </>}
      {tab === 1 && <>
        <strong>История сбора</strong>
        <small>Первый сбор {timestamp(card.first_seen)} · последний {timestamp(card.last_seen)}</small>
        {card.runs.map(run => <div key={run.run_id}>
          <button className="rc-link" onClick={() => openRun(run.run_id)}>{run.name}</button>
          <small>{triggers[run.trigger]} · {timestamp(run.created_at)}</small>
        </div>)}
      </>}
      {tab === 2 && <>
        {!card.selections.length && 'Резюме пока не входит в выборки.'}
        {card.selections.map(list => <div className="rc-between" key={list.selection_id}>
          <button className="rc-link" onClick={() => openList(list.selection_id)}>{list.name}</button>
          <small>{list.kind === 'manual' ? 'Ручная' : 'Динамическая'}</small>
        </div>)}
      </>}
    </div>
    <footer className="rc-between rc-pager">
      <button className="rc-link" onClick={add}>В выборку</button>
      <button className="rc-link" onClick={download}>Выгрузить</button>
      <button className="rc-link" disabled={!next} onClick={next}>Следующее →</button>
    </footer>
  </article>;
}
