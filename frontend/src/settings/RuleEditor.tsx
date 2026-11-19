import { useState } from 'react';
import { Check, NumberField, Select, Text, lines, separated, withItem } from './controls';
import { detectors, dimensions, id, methods, newRule, type Detector, type Dimension, type Method, type Rule } from './model';

export function RuleFields({ rule, change }: { rule: Rule; change: (rule: Rule) => void }) {
  const update = (patch: Partial<Rule>) => change({ ...rule, ...patch });
  return <div className="editor-fields">
    <div className="settings-grid">
      <Text label="Код правила" value={rule.rule_id} change={rule_id => update({ rule_id })} placeholder="Например, TONE-001" />
      <Select label="Критичность" value={rule.severity} options={[[ 'required', 'Обязательное' ], [ 'advisory', 'Рекомендация' ]]} change={value => update({ severity: value as Rule['severity'] })} />
    </div>
    <Text label="Содержание" area value={rule.statement} change={statement => update({ statement })} />
    <Text label="Назначение" area value={rule.purpose} change={purpose => update({ purpose })} />
    <Text label="Примеры" area hint="Каждый пример с новой строки." value={rule.examples.join('\n')} change={value => update({ examples: value.split('\n') })} />
    <div className="settings-grid">
      <Select label="Способ проверки" value={rule.check_method} options={Object.entries(methods)} change={value => {
        const check_method = value as Method;
        const detector = check_method === 'deterministic' || check_method === 'mixed' ? rule.detector ?? 'required_fields' : undefined;
        update({ check_method, detector, parameters: detector === 'skill_cap' ? rule.parameters : {} });
      }} />
      <Select label="Переопределение" value={rule.override_policy}
        options={[[ 'editable', 'Разрешено' ], [ 'tighten_only', 'Только ужесточение' ], [ 'locked', 'Защищено' ]]}
        change={value => update({ override_policy: value as Rule['override_policy'] })} />
    </div>
    {(rule.check_method === 'deterministic' || rule.check_method === 'mixed') && <div className="settings-grid">
      <Select label="Детектор" value={rule.detector ?? ''} options={Object.entries(detectors)} change={value => update({
        detector: value as Detector, parameters: value === 'skill_cap' ? { max_skills: 30 } : {},
      })} />
      {rule.detector === 'skill_cap' && <NumberField label="Максимум навыков" value={rule.parameters.max_skills}
        change={max_skills => update({ parameters: { max_skills } })} />}
    </div>}
    <Check label="Правило действует в выбранной области" checked={rule.active} change={active => update({ active })} />
    <details className="editor-details">
      <summary>Применимость и происхождение</summary>
      <p className="muted">Пустое поле выбирает все значения. Перечислите нужные значения через запятую. Символ * требует известного значения.</p>
      <div className="settings-grid">
        {(Object.entries(dimensions) as [Dimension, string][]).map(([key, label]) => <label className="settings-field" key={key}>{label}
          <input key={rule.rule_id + key} defaultValue={rule.scope[key]?.join(', ') ?? ''} onBlur={event => {
            const values = separated(event.target.value);
            const scope = { ...rule.scope };
            if (values.length) scope[key] = values;
            else delete scope[key];
            update({ scope });
          }} />
        </label>)}
        <Text label="Происхождение" value={rule.provenance} change={provenance => update({ provenance })} />
        <Text label="Предыдущая редакция правила" value={rule.overrides_revision_id ?? ''}
          change={value => update({ overrides_revision_id: value || undefined })} />
        <label className="settings-field">Конфликтующие коды правил
          <input defaultValue={rule.conflicts_with?.join(', ') ?? ''} onBlur={event => update({ conflicts_with: separated(event.target.value) })} />
        </label>
      </div>
    </details>
  </div>;
}

export function cleanRule(rule: Rule): Rule {
  return { ...rule, examples: lines(rule.examples.join('\n')) };
}

export function RulesEditor({ rules, change }: { rules: Rule[]; change: (rules: Rule[]) => void }) {
  const [selected, setSelected] = useState<string>();
  const index = rules.findIndex(rule => rule.revision_id === selected);
  const current = rules[index];
  const add = () => {
    const rule = newRule();
    change([...rules, rule]);
    setSelected(rule.revision_id);
  };
  return <div className="rule-editor">
    <div className="settings-section-heading"><h3>Карточки правил</h3><button type="button" onClick={add}>Добавить правило</button></div>
    {!rules.length ? <p className="muted">Для этой области собственных правил пока нет. Действующие общие правила доступны в расчёте применимости.</p> :
      <ul className="settings-list">{rules.map(rule => <li key={rule.revision_id}>
        <button type="button" aria-current={selected === rule.revision_id ? 'true' : undefined} onClick={() => setSelected(selected === rule.revision_id ? undefined : rule.revision_id)}>
          <strong>{rule.rule_id || 'Новое правило'}</strong>
          <span>{rule.statement || 'Заполните содержание'}<small>{methods[rule.check_method]} · {rule.active ? 'Действует' : 'Отключено'}</small></span>
        </button>
      </li>)}</ul>}
    {current && <div className="rule-card">
      <div className="settings-section-heading"><h3>{current.rule_id || 'Новое правило'}</h3>
        <button type="button" className="quiet" onClick={() => {
          const next = { ...current, revision_id: id(), overrides_revision_id: current.revision_id };
          change([...rules, next]);
          setSelected(next.revision_id);
        }}>Создать переопределение</button>
      </div>
      <RuleFields key={index} rule={current} change={next => change(withItem(rules, index, next))} />
      <button className="settings-remove" type="button" onClick={() => { change(rules.filter((_, key) => key !== index)); setSelected(undefined); }}>Убрать правило из черновика</button>
    </div>}
  </div>;
}
