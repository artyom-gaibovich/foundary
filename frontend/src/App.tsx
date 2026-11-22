import { useEffect, useRef, useState } from 'react';
import { SettingsPage, type NavigationGuard } from './settings/SettingsPage';
import { OperationsPage } from './operations/OperationsPage';
import { ConnectionsPage } from './connections/ConnectionsPage';
import { ProfessionDesignPage } from './design/ProfessionDesignPage';

type Entity = { id: string; type: string; values: Record<string, unknown>; source_refs: string[] };
type Document = { version_id: string; sections: Record<string, string[]>; entities: Entity[]; structure_revision_id: string };
type Version = { version_id: string; body: Document; actor: string; reason: string; accepted_at: string };
type Definition = { sections: { key: string; label: string }[]; types: Record<string, { fields: { key: string; label: string; type: string }[] }> };
type Vacancy = { vacancy_id: string; title: string | null; employer: string | null; description: string | null; key_skills: string | null };
type Storage = { backend: 'pending' | 'postgres'; versions: number; demand_source: string; unavailable_references: number };
type State<T> = { loading: boolean; value?: T; error?: string };
const labels: Record<string, string> = { resume: 'Основные сведения', experience: 'Опыт работы', education: 'Образование', language: 'Языки', skill: 'Профессиональные навыки', contact_other: 'Дополнительные контакты', resume_specialization: 'Специализации', resume_employment_type: 'Занятость', full_name: 'Имя', company: 'Компания', position: 'Должность', name: 'Название', description: 'Описание', text: 'Достижение', technology: 'Технология', about_summary: 'О себе', about_motivation: 'Мотивация', desired_title: 'Желаемая должность', period_start: 'Начало', period_end: 'Окончание', institution: 'Учебное заведение', specialty: 'Специальность', graduation_year: 'Год окончания', level: 'Уровень', city: 'Город', phone: 'Телефон', email: 'Электронная почта', value: 'Значение', professional: 'Профессиональные навыки', personal: 'Личные сведения', skills: 'Навыки', languages: 'Языки', about: 'О себе' };
const label = (key: string, fallback?: string) => labels[key] ?? fallback ?? key;

async function request<T>(url: string, signal?: AbortSignal): Promise<T> {
  const result = await fetch(url, { signal });
  if (!result.ok) {
    const error = await result.json().catch(() => ({}));
    throw new Error(error.message ?? 'Не удалось получить данные. Проверьте локальные сервисы и повторите.');
  }
  return result.json();
}

function useData<T>(url: string, revision: number): State<T> {
  const [state, setState] = useState<State<T>>({ loading: true });
  useEffect(() => {
    const controller = new AbortController();
    setState({ loading: true });
    request<T>(url, controller.signal).then(value => setState({ loading: false, value })).catch(error => {
      if (!controller.signal.aborted) setState({ loading: false, error: error.message });
    });
    return () => controller.abort();
  }, [url, revision]);
  return state;
}

function StateMessage({ state, retry }: { state: State<unknown>; retry: () => void }) {
  if (state.loading) return <p role="status" className="notice">Загружаем сохранённые сведения…</p>;
  if (state.error) return <div role="alert" className="notice error"><p>{state.error}</p><button onClick={retry}>Повторить загрузку</button></div>;
  return null;
}

function ResumeDocument({ version }: { version: Version }) {
  const definition = useData<{ body: Definition }>(`/api/settings/revisions/${version.body.structure_revision_id}`, 0);
  const [technical, setTechnical] = useState(false);
  const entities = new Map(version.body.entities.map(entity => [entity.id, entity]));
  const renderEntity = (id: string, depth = 0): React.ReactNode => {
    const entity = entities.get(id);
    if (!entity || depth > 6) return <p key={id} className="error">Не удалось прочитать связанный элемент.</p>;
    const fields = definition.value?.body.types[entity.type]?.fields ?? Object.keys(entity.values).map(key => ({ key, label: key, type: 'text' }));
    return <div className="entry" key={id}>{fields.map(field => {
      const value = entity.values[field.key];
      if (value === undefined || (!technical && ['id', 'resume_id', 'experience_id', 'project_id', 'ord', 'position', 'version_label', 'candidate_slug', 'schema_version', 'source_format', 'parsed_at'].includes(field.key) && typeof value !== 'string')) return null;
      if (field.type === 'children' && Array.isArray(value)) return <div key={field.key} className="children">{value.map(child => renderEntity(String(child), depth + 1))}</div>;
      if (field.type === 'reference' && Array.isArray(value)) return <p key={field.key}><strong>{label(field.key, field.label)}: </strong>{value.map(ref => Object.values(entities.get(String(ref))?.values ?? {}).find(v => typeof v === 'string') ?? ref).join(', ')}</p>;
      if (Array.isArray(value)) return <div key={field.key}><h3>{label(field.key, field.label)}</h3><ul>{value.map((item, i) => <li key={i}>{String(item)}</li>)}</ul></div>;
      return <p key={field.key}><span className="field-label">{label(field.key, field.label)}</span><span>{typeof value === 'boolean' ? (value ? 'Да' : 'Нет') : String(value)}</span></p>;
    })}</div>;
  };
  return <article className="document"><div className="document-heading"><h2>Принятая версия</h2><time dateTime={version.accepted_at}>{new Date(version.accepted_at).toLocaleString('ru-RU')}</time></div>
    <StateMessage state={definition} retry={() => window.location.reload()} />
    {(definition.value?.body.sections ?? Object.keys(version.body.sections).map(key => ({ key, label: key }))).map(section => <section key={section.key}><h2>{label(section.key, section.label)}</h2>{version.body.sections[section.key]?.map(id => renderEntity(id))}</section>)}
    <details><summary>Происхождение версии</summary><p>{version.reason}</p><p>Автор: {version.actor}</p><label className="checkbox"><input type="checkbox" checked={technical} onChange={event => setTechnical(event.target.checked)} />Показать служебные идентификаторы источника</label></details>
  </article>;
}

type Route = 'resume' | 'demand' | 'design' | 'professions' | 'rules' | 'operations' | 'connections';
const routes: Record<Route, { title: string; path: string }> = {
  resume: { title: 'Резюме', path: '/' },
  design: { title: 'Направления', path: '/profession-design' },
  professions: { title: 'Редактор направлений', path: '/settings/professions' },
  rules: { title: 'Правила и профили', path: '/settings/rules' },
  demand: { title: 'Вакансии и выборки', path: '/demand' },
  operations: { title: 'Операции', path: '/operations' },
  connections: { title: 'Подключения', path: '/connections' },
};
const currentRoute = () => (Object.keys(routes) as Route[]).find(route => routes[route].path === location.pathname) ?? 'resume';

export function App() {
  const [route, setRoute] = useState<Route>(currentRoute);
  const guard = useRef<NavigationGuard>();
  function navigate(next: Route, definitionId?: string) {
    const change = () => {
      const path = routes[next].path + (definitionId ? '?direction=' + encodeURIComponent(definitionId) : '');
      if (path !== location.pathname + location.search && next !== route) history.pushState(null, '', path);
      setRoute(next); setMenu(false);
    };
    if (route !== next && guard.current) guard.current(change);
    else change();
  }
  useEffect(() => {
    const pop = () => {
      const next = currentRoute();
      if (next === route) return;
      if (guard.current) {
        history.pushState(null, '', routes[route].path);
        guard.current(() => { history.replaceState(null, '', routes[next].path); setRoute(next); setMenu(false); });
      } else { setRoute(next); setMenu(false); }
    };
    window.addEventListener('popstate', pop);
    return () => window.removeEventListener('popstate', pop);
  }, [route]);
  const [revision, setRevision] = useState(0);
  const [selected, setSelected] = useState(() => new URLSearchParams(location.search).get('version') ?? undefined);
  const [menu, setMenu] = useState(false);
  const status = useData<Storage>('/api/storage', revision);
  const resumes = useData<{ versions: Version[] }>('/api/versions', revision);
  const vacancies = useData<{ vacancies: Vacancy[] }>(route === 'demand' ? '/api/vacancies' : '/api/versions', revision);
  const versions = resumes.value?.versions ?? [];
  const current = versions.find(version => version.version_id === selected) ?? versions[0];
  const retry = () => setRevision(value => value + 1);
  const editing = route === 'professions' || route === 'rules';
  return <><a className="skip-link" href="#main">К содержимому</a><div className={`shell ${menu ? 'menu-open' : ''}`}>
    <aside className="sidebar" id="navigation"><div className="brand">foundary</div><nav aria-label="Основная навигация">{(Object.keys(routes) as Route[]).filter(key => key !== 'professions').map(key => <button key={key} aria-current={route === key || route === 'professions' && key === 'design' ? 'page' : undefined} onClick={() => navigate(key)}>{routes[key].title}</button>)}</nav><p className="sidebar-footer">Локальное рабочее пространство<br />Один оператор</p></aside>
    <div className="workspace"><header className="toolbar"><button className="menu-button" aria-controls="navigation" aria-expanded={menu} onClick={() => setMenu(!menu)}>Навигация</button><span>Рабочее пространство</span><span className="status">{status.value?.backend === 'postgres' ? 'Данные сохранены локально' : status.loading ? 'Проверяем хранение…' : 'Перенос ожидает проверки'}</span></header>
      <main id="main" tabIndex={-1}>{route === 'operations' ? <OperationsPage /> : route === 'connections' ? <ConnectionsPage /> : route === 'design' ?
        <ProfessionDesignPage guard={guard} openEditor={definitionId => navigate('professions', definitionId)} openConnections={() => navigate('connections')}
          candidates={versions.map(version => ({
            id: version.version_id,
            label: String(version.body.entities.find(entity => ['resume', 'person'].includes(entity.type))?.values.full_name
              ?? version.body.entities.find(entity => entity.type === 'person')?.values.name ?? version.reason),
          }))} /> : editing ? <SettingsPage key={route} professions={route === 'professions'} guard={guard}
        initialDefinitionId={new URLSearchParams(location.search).get('direction') ?? undefined} /> : <><div className="heading"><div><h1>{route === 'resume' ? 'Сохранённые резюме' : 'Готовые вакансии'}</h1><p>{route === 'resume' ? 'Принятые версии, содержание и происхождение.' : 'Спрос из существующего источника вакансий.'}</p></div><button onClick={retry}>Обновить</button></div>
      <StateMessage state={status} retry={retry} />{status.value?.backend === 'pending' && <div className="notice" role="status">Перенос ещё не проверен. Сохранение новых данных станет доступно после сверки источника.</div>}
      {Boolean(status.value?.unavailable_references) && <div className="notice" role="status">В исходной истории {status.value?.unavailable_references} ссылок на отсутствующие версии. Все исходные метки сохранены. <a href="/api/history/unavailable" target="_blank" rel="noreferrer">Просмотреть недоступные ссылки</a></div>}
      {route === 'resume' ? <><StateMessage state={resumes} retry={retry} />{!resumes.loading && !resumes.error && (versions.length ? <div className="resume-layout"><nav aria-label="Принятые версии" className="versions">{versions.map(version => <button aria-current={current?.version_id === version.version_id ? 'true' : undefined} key={version.version_id} onClick={() => setSelected(version.version_id)}><strong>{String(version.body.entities.find(e => e.type === 'resume' || e.type === 'person')?.values.full_name ?? version.body.entities.find(e => e.type === 'person')?.values.name ?? 'Резюме')}</strong><time dateTime={version.accepted_at}>{new Date(version.accepted_at).toLocaleDateString('ru-RU')}</time><span>{version.reason}</span></button>)}</nav>{current && <ResumeDocument key={current.version_id} version={current} />}</div> : <section className="empty"><h2>Пока нет принятых резюме</h2><p>Здесь появятся версии после переноса исходных данных или принятия резюме.</p><button onClick={retry}>Проверить наличие данных</button></section>)}</> : <><StateMessage state={vacancies} retry={retry} />{!vacancies.loading && !vacancies.error && (vacancies.value?.vacancies?.length ? <div className="vacancies">{vacancies.value.vacancies.map(v => <article key={v.vacancy_id}><h2>{v.title ?? 'Без названия'}</h2><p className="muted">{v.employer ?? 'Работодатель не указан'}</p><p>{v.key_skills}</p><details><summary>Описание вакансии</summary><p className="preformatted">{v.description ?? 'Описание отсутствует.'}</p></details></article>)}</div> : <section className="empty"><h2>В источнике нет вакансий</h2><p>Обновите список после подготовки данных.</p></section>)}</>}
      </>}</main></div></div></>;
}
