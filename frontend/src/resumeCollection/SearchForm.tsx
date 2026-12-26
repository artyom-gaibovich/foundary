import { useState, type ReactNode } from 'react';
import { ActionButton, Feedback, FormField } from '../ui/controls';
import { collection, invalidSalary, number, useSearch, type Draft, type Settings } from './model';
import { Check, Choices, Codes, DialogButtons, Dictionary, experience, formats, Salary, Select, statuses, type Options } from './fields';

const initial: Settings = { query: '', period_days: 30 };
const periods = { '': 'За всё время', last_year: 'За последний год', last_three_years: 'За последние 3 года', last_six_years: 'За последние 6 лет' };
const groups = {
  'Расширенный поиск': ['pos', 'logic', 'extra', 'exclude', 'exp_period', 'exp_company_size'],
  'Опыт и специализация': ['professional_role', 'filter_exp_industry', 'filter_exp_period'],
  'Условия работы': ['job_search_status', 'employment_form', 'business_trip_readiness', 'relocation', 'salary_from', 'salary_to', 'currency_code', 'only_with_salary'],
  'Навыки, языки и образование': ['skill', 'verified_skills', 'language', 'education_level'],
} satisfies Record<string, (keyof Settings)[]>;
type Group = keyof typeof groups;
const labels: Partial<Record<keyof Settings, Options>> = {
  experience, work_format: formats,
  pos: { position: 'Название резюме', education: 'Образование', keywords: 'Ключевые навыки',
    workplace_organization: 'Компании и отрасли', workplace_position: 'Должности', workplace_description: 'Обязанности' },
  logic: { normal: 'Все слова', any: 'Любое из слов', phrase: 'Точная фраза', except: 'Не встречаются' },
  exp_period: periods, exp_company_size: { '': 'Любой', small: 'До 100 человек', medium: 'До 1000 человек', large: 'От 1000 человек' },
  professional_role: { '': 'Любая', '96': 'Программист, разработчик' },
  filter_exp_industry: { '': 'Любая отрасль', '7': 'Информационные технологии' },
  filter_exp_period: { '': 'За всё время', last_three_years: 'За последние 3 года' },
  job_search_status: statuses,
  employment_form: { FULL: 'Постоянная работа', PART_TIME: 'Подработка', INTERNSHIP: 'Стажировка', VOLUNTEER: 'Волонтёрство' },
  business_trip_readiness: { ready: 'Готов', sometimes: 'Готов к редким командировкам', never: 'Не готов' },
  relocation: { '': 'Живут или готовы переехать', living: 'Живут в регионе' },
  currency_code: { '': 'Рубли', USD: 'Доллары США', EUR: 'Евро' },
  skill: { '18315': 'Node.js' }, verified_skills: { '1252': 'SQL' },
  language: { 'eng.b2': 'Английский B2' }, education_level: { higher: 'Высшее', bachelor: 'Бакалавр' },
};

function summary(settings: Settings, key: keyof Settings) {
  const value = settings[key];
  if (key === 'pos' && !settings.pos?.length) return 'Всё резюме';
  if (key === 'logic' && !value) return 'Все слова';
  if (value == null || value === '' || value === false) return '';
  if (key === 'salary_from') return 'от ' + value;
  if (key === 'salary_to') return 'до ' + value;
  if (key === 'only_with_salary') return 'Указан доход';
  if (key === 'exclude') return 'Без слов «' + value + '»';
  return (Array.isArray(value) ? value : [String(value)]).map(code => labels[key]?.[code] || code).join(', ');
}

function normalize(settings: Settings): Settings {
  const pos = settings.pos?.flatMap(code => code === 'full_text' ? [] : code === 'workplaces'
    ? ['workplace_organization', 'workplace_position', 'workplace_description'] : code);
  return { ...settings, pos, exp_period: settings.exp_period === 'all_time' ? '' : settings.exp_period,
    exp_company_size: settings.exp_company_size === 'any' ? '' : settings.exp_company_size,
    filter_exp_period: settings.filter_exp_period === 'all_time' ? '' : settings.filter_exp_period,
    relocation: settings.relocation === 'living_or_relocation' ? '' : settings.relocation,
    currency_code: ['RUR', 'RUB'].includes(settings.currency_code || '') ? '' : settings.currency_code };
}

function validate(settings: Settings) {
  const numeric = [settings.area, settings.filter_exp_industry, settings.professional_role, ...settings.skill || [], ...settings.verified_skills || []];
  if (numeric.some(code => code && !/^\d{1,12}$/.test(code))) return 'Укажите числовой код из ссылки hh.ru.';
  if (settings.profession_experience && !/^\d{1,12}(\.[a-z_0-9]{1,40})?$/.test(settings.profession_experience)) return 'Проверьте код профессии и стажа.';
  if (settings.language?.some(code => !/^[a-z]{3}\.[a-z0-9]{1,12}$/.test(code))) return 'Укажите язык и уровень, например eng.b2.';
  if (settings.education_level?.some(code => !/^[a-zA-Z_]{1,40}$/.test(code))) return 'Проверьте коды образования.';
  if ([settings.query, settings.extra, settings.exclude].some(s => s && s.length > 500)) return 'В поисковой строке допустимо до 500 символов.';
  if (Math.max(settings.salary_from || 0, settings.salary_to || 0) > 1e10) return 'Проверьте сумму дохода.';
  if ((settings.skill?.length ?? 0) > 50 || (settings.verified_skills?.length ?? 0) > 50 ||
      (settings.language?.length ?? 0) > 20 || (settings.education_level?.length ?? 0) > 10) {
    return 'Допустимо до 50 навыков каждого типа, 20 языков и 10 уровней образования.';
  }
  return invalidSalary(settings);
}

export function SearchForm({ job, once, close, submit, busy, error, account, verified }: {
  job?: Draft; once: boolean; close: () => void; submit: (draft: Draft) => void; busy: boolean; error: string;
  account: ReactNode; verified: boolean;
}) {
  const [name, setName] = useState(job?.name ?? '');
  const [daily, setDaily] = useState(job?.enabled ?? false);
  const [time, setTime] = useState(job?.local_time.slice(0, 5) ?? '09:00');
  const [zone, setZone] = useState(job?.timezone ?? 'Europe/Moscow');
  const [settings, setSettings] = useState(() => normalize(job?.settings ?? initial));
  const [group, setGroup] = useState<Group>();
  const [expanded, setExpanded] = useState<string>();
  const [generation, reset] = useState(0);
  const update = (patch: Partial<Settings>) => setSettings(current => ({ ...current, ...patch }));
  const invalid = validate(settings);
  const { value, error: countError, retry } = useSearch<{ total: number; available: number }>(
    collection + '/preview', invalid ? undefined : settings, 1200, Number(verified));
  const disabled = !!invalid || (once ? !value?.available : !name.trim() || (daily && !time));
  const submitLabel = once ? value ? 'Собрать ' + number(value.available) + ' резюме' : 'Собрать резюме' : 'Сохранить задание';
  const unit = settings.currency_code || '₽';
  const work = settings.pos?.some(key => key.startsWith('workplace'));
  function multiple(key: 'experience' | 'work_format', title: string) {
    return <button className="rc-multiple" aria-expanded={expanded === key} onClick={() => setExpanded(expanded === key ? undefined : key)}>
      <span>{title}</span>{summary(settings, key) || 'Любой'}</button>;
  }
  function block(title: Group, children: ReactNode) {
    const keys = groups[title];
    const open = group === title;
    return <div>
      <button className="rc-fold rc-between" aria-expanded={open} onClick={() => setGroup(open ? undefined : title)}>
        <strong>{title}</strong><small>{keys.map(key => summary(settings, key)).filter(Boolean).join(' · ') || 'Без ограничений'}</small>
      </button>
      {open && <div className="rc-stack rc-section">{children}
        <ActionButton variant="text" onClick={() => {
          const next = { ...settings };
          keys.forEach(key => delete next[key]);
          setSettings(next);
          setGroup(undefined);
        }}>Сбросить группу</ActionButton>
      </div>}
    </div>;
  }
  return <div className="rc-panel">
    <div className="rc-stack rc-scroll" key={generation}>
      {!once && <FormField label="Название задания" value={name} onChange={e => setName(e.target.value)}
        slotProps={{ htmlInput: { maxLength: 100 } }} />}
      <FormField label="Поисковый запрос" value={settings.query} onChange={e => update({ query: e.target.value })} />
      <div className="rc-grid">
        <Dictionary label="Регион" field="area" value={settings.area} change={area => update({ area })}
          options={{ '': 'Все регионы', '1': 'Москва' }} />
        <Select label="Период" value={String(settings.period_days)} change={days => update({ period_days: Number(days) })}
          options={{ 1: 'За сутки', 3: 'За три дня', 7: 'За неделю', 30: 'За месяц', 365: 'За год', 0: 'Любой период' }} />
        <Dictionary label="Профессия" field="profession_experience" value={settings.profession_experience}
          change={profession_experience => update({ profession_experience })}
          options={{ '': 'Любая профессия', '48.at_least_one': 'Разработчик Node.js · от года' }} />
        {multiple('experience', 'Общий опыт')}{multiple('work_format', 'Формат работы')}
        {!once && <Select label="Периодичность" value={daily ? 'daily' : ''} change={v => setDaily(!!v)}
          options={{ '': 'Без расписания', daily: 'Ежедневно' }} />}
      </div>
      {expanded === 'experience' && <Choices label="Общий опыт" options={experience} values={settings.experience}
        change={experience => update({ experience })} />}
      {expanded === 'work_format' && <Choices label="Формат работы" options={formats} values={settings.work_format}
        change={work_format => update({ work_format })} />}
      <div>
        {block('Расширенный поиск', <>
          <Choices label="Область поиска · по умолчанию всё резюме" options={labels.pos!} values={settings.pos}
            change={pos => update({ pos, ...(!pos.some(p => p.startsWith('workplace')) && { exp_period: '', exp_company_size: '' }) })} />
          <Select label="Логика" options={labels.logic!} value={settings.logic || 'normal'} change={logic => update({ logic })} />
          <FormField label="Дополнительные слова" value={settings.extra || ''} onChange={e => update({ extra: e.target.value })} />
          <FormField label="Исключить слова" value={settings.exclude || ''} onChange={e => update({ exclude: e.target.value })} />
          {work && <div className="rc-grid">
            <Select label="Период работы" options={periods} value={settings.exp_period} change={exp_period => update({ exp_period })} />
            <Select label="Размер компании" options={labels.exp_company_size!} value={settings.exp_company_size}
              change={exp_company_size => update({ exp_company_size })} />
          </div>}
        </>)}
        {block('Опыт и специализация', <>
          <Dictionary label="Специализация" field="professional_role" options={labels.professional_role!}
            value={settings.professional_role} change={professional_role => update({ professional_role })} />
          <Dictionary label="Опыт в отрасли" field="filter_exp_industry" options={labels.filter_exp_industry!}
            value={settings.filter_exp_industry} change={filter_exp_industry => update({ filter_exp_industry, ...(!filter_exp_industry && { filter_exp_period: '' }) })} />
          {settings.filter_exp_industry && <Select label="Период работы в отрасли" options={labels.filter_exp_period!}
            value={settings.filter_exp_period} change={filter_exp_period => update({ filter_exp_period })} />}
        </>)}
        {block('Условия работы', <>
          <Choices label="Статус поиска" options={statuses} values={settings.job_search_status}
            change={job_search_status => update({ job_search_status })} />
          <Choices label="Тип занятости" options={labels.employment_form!} values={settings.employment_form}
            change={employment_form => update({ employment_form })} />
          <Choices label="Готовность к командировкам" options={labels.business_trip_readiness!} values={settings.business_trip_readiness}
            change={business_trip_readiness => update({ business_trip_readiness })} />
          <div className="rc-grid">
            <Select label="Переезд" options={labels.relocation!} value={settings.relocation} change={relocation => update({ relocation })} />
            <Select label="Валюта" options={labels.currency_code!} value={settings.currency_code} change={currency_code => update({ currency_code })} />
          </div>
          <Salary unit={unit} value={settings} update={update} />
          <Check label="Указан доход" checked={settings.only_with_salary} onChange={only_with_salary => update({ only_with_salary })} />
        </>)}
        {block('Навыки, языки и образование', <>
          <small>Вставьте ссылку на поиск hh.ru или коды из неё через запятую.</small>
          <Codes label="Навыки" field="skill" values={settings.skill} change={skill => update({ skill })} hint="Node.js — 18315" />
          <Codes label="Подтверждённые навыки" field="verified_skills" values={settings.verified_skills}
            change={verified_skills => update({ verified_skills })} hint="SQL — 1252" />
          <Codes label="Языки" field="language" values={settings.language} change={language => update({ language })} hint="Английский B2 — eng.b2" />
          <Codes label="Образование" field="education_level" values={settings.education_level}
            change={education_level => update({ education_level })} hint="Высшее — higher, бакалавр — bachelor" />
        </>)}
      </div>
      {account}
      {!once && daily && <div className="rc-grid">
        <FormField label="Время" type="time" value={time} onChange={e => setTime(e.target.value)} slotProps={{ inputLabel: { shrink: true } }} />
        <Select label="Часовой пояс" value={zone} change={setZone} options={{
          'Europe/Moscow': 'Москва · UTC+3', 'Asia/Yekaterinburg': 'Екатеринбург · UTC+5', 'Asia/Novosibirsk': 'Новосибирск · UTC+7', UTC: 'UTC',
        }} />
      </div>}
    </div>
    <footer className="rc-footer">
      {error && <Feedback error>{error}</Feedback>}
      {invalid ? <Feedback error>{invalid}</Feedback> : countError ? <Feedback error retry={retry}>{countError}</Feedback> :
        <div className="rc-between rc-banner" role="status">{value ? <>
          <span>Найдено <strong>{number(value.total)}</strong> резюме</span><strong>Доступно {number(value.available)}</strong>
          {verified && value.available < value.total && <small>hh.ru ограничил выдачу. Соберём только доступные резюме.</small>}
        </> : 'Проверяем доступность резюме…'}</div>}
      <div className="rc-between">
        <ActionButton variant="text" onClick={() => {
          setSettings(initial); setGroup(undefined); setExpanded(undefined); reset(n => n + 1);
        }}>Сбросить фильтры</ActionButton>
        <DialogButtons close={close} busy={busy} blocked={disabled} label={submitLabel}
          action={() => submit({ name: name.trim(), settings, enabled: daily, local_time: time || '09:00', timezone: zone, revision: job?.revision ?? 0 })} />
      </div>
    </footer>
  </div>;
}
