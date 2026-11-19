import { useEffect, useState } from 'react';
import { ErrorNotice, Text } from './controls';
import { api, methods, type Method, type Rule, type Section } from './model';

type ImportedRule = { rule: Rule; source_check_method: string; source_detector: string | null; source_severity: string; category: string; issue: string | null };
type Registry = {
  rules: ImportedRule[];
  structures: { revision_id: string; definition_id: string; label: string; sections: Section[] }[];
  roles: { id: string; name: string }[];
  role_packs: { id: number; name: string; seniority: string; role_id: string; description: string | null }[];
};

export function Imported({ profession, adopted, adopt }: { profession?: boolean; adopted: Rule[]; adopt: (rule: Rule) => void }) {
  const [data, setData] = useState<Registry>();
  const [error, setError] = useState<Error>();
  const [retry, setRetry] = useState(0);
  const [query, setQuery] = useState('');
  const [shown, setShown] = useState(20);
  useEffect(() => {
    const controller = new AbortController();
    setError(undefined);
    api<Registry>('/imported', { signal: controller.signal }).then(setData).catch(error => {
      if (!controller.signal.aborted) setError(error);
    });
    return () => controller.abort();
  }, [retry]);
  if (error) return <ErrorNotice error={error} retry={() => setRetry(value => value + 1)} />;
  if (!data) return <p role="status" className="muted">Загружаем перенесённые настройки…</p>;
  if (!data.rules.length && !data.structures.length) return <p className="muted">В этой базе нет перенесённых профессиональных настроек.</p>;
  const searched = query.trim().toLowerCase();
  const matches = data.rules.filter(({ rule, category }) => `${rule.rule_id} ${rule.statement} ${category}`.toLowerCase().includes(searched));
  return <section className="imported-settings">
    <h3>Настройки из прежнего хранилища</h3>
    <p className="muted">Перенесённые разделы сохраняют связь с принятыми резюме. Карточку правила можно добавить в черновик, проверить и утвердить.</p>
    {profession && data.structures.map(structure => <details key={structure.revision_id} className="editor-details">
      <summary>{structure.label}</summary>
      <ul>{structure.sections.map(section => <li key={section.key}>{section.label}</li>)}</ul>
    </details>)}
    {data.role_packs.length > 0 && <details className="editor-details">
      <summary>Исходные пакеты по ролям · {data.role_packs.length}</summary>
      <ul>{data.role_packs.map(pack => <li key={pack.id}><strong>{pack.name}</strong><p className="muted">{data.roles.find(role => role.id === pack.role_id)?.name ?? pack.role_id} · {pack.seniority}</p>{pack.description && <p>{pack.description}</p>}</li>)}</ul>
    </details>}
    <Text label="Поиск по коду, содержанию и категории" value={query} change={value => { setQuery(value); setShown(20); }} />
    <p className="muted" role="status">Правил в реестре · {matches.length}</p>
    {matches.slice(0, shown).map(({ rule, source_check_method, source_detector, source_severity, category, issue }) => <details key={rule.revision_id} className="editor-details imported-rule">
      <summary>{rule.rule_id} <small>{category}</small></summary>
      <p>{rule.statement}</p><p className="muted">{rule.purpose}</p>
      <p className="muted">{methods[source_check_method as Method] ?? source_check_method} · {source_severity}{source_detector && ` · ${source_detector}`}</p>
      {rule.examples.length > 0 && <ul>{rule.examples.map(example => <li key={example}>{example}</li>)}</ul>}
      {issue && <p className="settings-warning">{issue} Карточка переносится выключенной.</p>}
      <button type="button" disabled={adopted.some(item => item.rule_id === rule.rule_id)} onClick={() => adopt(rule)}>Добавить в черновик</button>
    </details>)}
    {shown < matches.length && <button type="button" onClick={() => setShown(shown + 20)}>Показать ещё правила</button>}
  </section>;
}
