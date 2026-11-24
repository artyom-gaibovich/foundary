import { useEffect, useMemo, useRef } from 'react';
import { type Citation, type Definition, type EntityInput, type Field } from './model';

export type EditableResume = { sections: Record<string, string[]>; entities: EntityInput[] };
export type EditTarget = { entityId?: string; field?: string; section?: string };

const list = (value: unknown): string[] => Array.isArray(value) ? value.map(String) : [];
const display = (value: unknown) => typeof value === 'boolean' ? value ? 'Да' : 'Нет' : String(value ?? '');

function Input({ field, value, options, set }: {
  field: Field; value: unknown; options: { id: string; label: string }[]; set: (value: unknown) => void;
}) {
  if (field.type === 'reference') {
    return <select multiple value={list(value)} size={Math.max(2, Math.min(options.length, 5))}
      onChange={event => set(Array.from(event.target.selectedOptions, option => option.value))}>
      {options.map(option => <option key={option.id} value={option.id}>{option.label}</option>)}
    </select>;
  }
  if (field.type === 'enum' || field.type === 'boolean') {
    const choices = field.type === 'boolean' ? [{ value: 'true', label: 'Да' }, { value: 'false', label: 'Нет' }]
      : (field.enum_values ?? []).map(entry => ({ value: entry, label: entry }));
    return <select value={String(value ?? '')}
      onChange={event => set(event.target.value === '' ? undefined : field.type === 'boolean' ? event.target.value === 'true' : event.target.value)}>
      <option value="">Не заполнено</option>
      {choices.map(choice => <option value={choice.value} key={choice.value}>{choice.label}</option>)}
    </select>;
  }
  if (field.type === 'date' || field.type === 'month') {
    return <input type={field.type === 'date' ? 'date' : 'text'} placeholder={field.type === 'month' ? 'ГГГГ-ММ или present' : undefined}
      value={String(value ?? '')} onChange={event => set(event.target.value || undefined)} />;
  }
  if (field.type === 'number' || field.type === 'integer') {
    return <input type="number" step={field.type === 'integer' ? 1 : 'any'} value={String(value ?? '')}
      onChange={event => set(event.target.value === '' ? undefined : event.target.valueAsNumber)} />;
  }
  if (field.type === 'text_list') {
    return <textarea rows={Math.min(5, Math.max(2, list(value).length + 1))}
      value={list(value).join('\n')} onChange={event => set(event.target.value === '' ? undefined : event.target.value.split('\n'))}
      placeholder="По одному значению в строке" />;
  }
  return <textarea value={String(value ?? '')} rows={typeof value === 'string' && value.length > 65 ? 4 : 2}
    maxLength={field.max_length ?? 20_000} onChange={event => set(event.target.value || undefined)} />;
}

export function ResumeFields({ definition, graph, change, sources, sourceRefs, text, target }: {
  definition: Definition; graph: EditableResume; change?: (graph: EditableResume) => void;
  sources: Citation[]; sourceRefs: Map<string, string[]>; text?: string; target?: EditTarget;
}) {
  const root = useRef<HTMLDivElement>(null);
  const lookup = useMemo(() => new Map(graph.entities.map(entity => [entity.id, entity])), [graph.entities]);
  const citations = useMemo(() => new Map(sources.map(source => [source.id, source])), [sources]);
  const characters = useMemo(() => text ? Array.from(text) : [], [text]);
  const incoming = useMemo(() => {
    const references = new Map<string, Set<string>>();
    for (const entity of graph.entities) {
      for (const field of definition.types[entity.type].fields) {
        if (field.type !== 'reference') continue;
        for (const id of list(entity.values[field.key])) {
          const owners = references.get(id) ?? new Set<string>();
          owners.add(entity.id);
          references.set(id, owners);
        }
      }
    }
    return references;
  }, [definition.types, graph.entities]);
  const editing = Boolean(change);

  useEffect(() => {
    if (!editing || !target || !root.current) return;
    const { entityId, field, section } = target;
    const entity = entityId && root.current.querySelector<HTMLElement>(`[data-resume-entity="${CSS.escape(entityId)}"]`);
    const namedField = entity && field && entity.querySelector<HTMLElement>(`[data-resume-field="${CSS.escape(field)}"]`);
    const outline = section && root.current.querySelector<HTMLDetailsElement>(`[data-resume-section="${CSS.escape(section)}"]`);
    const anchor = namedField || entity || outline;
    if (!anchor) return;
    let parent: HTMLElement | null = anchor;
    while (parent && parent !== root.current) {
      if (parent instanceof HTMLDetailsElement) parent.open = true;
      parent = parent.parentElement;
    }
    const control = anchor.querySelector<HTMLElement>('input, textarea, select, summary, button') ?? anchor;
    control.focus({ preventScroll: true });
    control.scrollIntoView({ block: 'center', inline: 'nearest' });
  }, [editing, target]);

  function entityLabel(entry: EntityInput) {
    const value = Object.values(entry.values).find(item => typeof item === 'string' && item.trim());
    return (value ? String(value).slice(0, 72) : definition.types[entry.type].label) || entry.type;
  }

  function replaceValue(id: string, key: string, value: unknown) {
    change?.({ ...graph, entities: graph.entities.map(entity => {
      if (entity.id !== id) return entity;
      const values = { ...entity.values };
      if (value === undefined) delete values[key];
      else values[key] = value;
      return { ...entity, values };
    }) });
  }

  function add(type: string, owner: { section: string } | { id: string; field: string }) {
    const id = crypto.randomUUID();
    let next = { ...graph, entities: [...graph.entities, { id, type, values: {} }] };
    if ('section' in owner) next = { ...next, sections: {
      ...next.sections, [owner.section]: [...(next.sections[owner.section] ?? []), id],
    } };
    else next = { ...next, entities: next.entities.map(entity => entity.id === owner.id ? {
      ...entity, values: { ...entity.values, [owner.field]: [...list(entity.values[owner.field]), id] },
    } : entity) };
    change?.(next);
  }

  function subtree(id: string): Set<string> {
    const result = new Set([id]);
    const entity = lookup.get(id);
    if (!entity) return result;
    for (const field of definition.types[entity.type].fields.filter(field => field.type === 'children')) {
      for (const child of list(entity.values[field.key])) for (const entry of subtree(child)) result.add(entry);
    }
    return result;
  }

  function referenced(ids: Set<string>) {
    for (const id of ids) {
      for (const owner of incoming.get(id) ?? []) if (!ids.has(owner)) return true;
    }
    return false;
  }

  function remove(id: string, owner: { section: string } | { id: string; field: string }) {
    const ids = subtree(id);
    if (referenced(ids)) return;
    let next = { ...graph, entities: graph.entities.filter(entity => !ids.has(entity.id)) };
    if ('section' in owner) next = { ...next, sections: { ...next.sections, [owner.section]: next.sections[owner.section].filter(entry => entry !== id) } };
    else next = { ...next, entities: next.entities.map(entity => entity.id === owner.id ? {
      ...entity, values: { ...entity.values, [owner.field]: list(entity.values[owner.field]).filter(entry => entry !== id) },
    } : entity) };
    change?.(next);
  }

  function renderEntity(id: string, owner: { section: string } | { id: string; field: string }, depth = 0) {
    const entity = lookup.get(id);
    if (!entity || depth > 5) return null;
    const schema = definition.types[entity.type];
    const refs = (sourceRefs.get(id) ?? []).map(key => citations.get(key)).filter((entry): entry is Citation => Boolean(entry));
    const blocked = editing && referenced(subtree(id));
    return <div className="resume-entry" key={id} data-resume-entity={id}>
      {schema.fields.map(field => {
        const value = entity.values[field.key];
        if (field.type === 'children') {
          if (!editing && !list(value).length) return null;
          return <div className="resume-owned" key={field.key} data-resume-field={field.key}>
            <h4>{field.label}</h4>
            {list(value).map(child => renderEntity(child, { id, field: field.key }, depth + 1))}
            {editing && depth < 5 && list(value).length < (field.max_items ?? 500) && <button type="button"
              onClick={() => add(field.target_type!, { id, field: field.key })}>Добавить · {definition.types[field.target_type!].label}</button>}
          </div>;
        }
        if (editing) return <label className="resume-control" key={field.key} data-resume-field={field.key}
          data-target={id === target?.entityId && field.key === target?.field}>{field.label}{field.required && <span className="resume-required">обязательно</span>}
          <Input field={field} value={value} options={field.type === 'reference' ? graph.entities
            .filter(option => option.type === field.target_type).map(option => ({ id: option.id, label: entityLabel(option) })) : []}
            set={next => replaceValue(id, field.key, next)} />
        </label>;
        if (value === undefined || Array.isArray(value) && !value.length) return null;
        const shown = field.type === 'reference' ? list(value).map(key => {
          const match = lookup.get(key);
          return match ? entityLabel(match) : key;
        }) : value;
        return <div className="resume-field" key={field.key}>
          <div className="field-label">{field.label}</div>
          {Array.isArray(shown) ? <ul>{shown.map((item, index) => <li key={index}>{display(item)}</li>)}</ul>
            : <p className="preformatted">{display(shown)}</p>}
        </div>;
      })}
      {(!editing || id === target?.entityId) && refs.length > 0 && <details className="resume-evidence"><summary>Фрагменты исходника</summary>
        <ul>{refs.map(source => {
          const match = /^chars:(\d+):(\d+)/.exec(source.locator);
          const quote = match && characters.length ? characters.slice(Number(match[1]), Number(match[2])).join('') : '';
          return <li key={source.id}>{source.kind === 'import' ? <><a href={`/api/files/${source.artifact_ref}`}>Исходный материал</a>
            {quote && <blockquote>{quote}</blockquote>}</> : source.kind === 'operator_edit' ? 'Уточнено оператором' : 'Сохранённый источник'}</li>;
        })}</ul>
      </details>}
      {editing && <div className="resume-actions">
        <button type="button" disabled={blocked} onClick={() => remove(id, owner)}>Удалить запись</button>
        {blocked && <small>Сначала удалите ссылки на эту запись.</small>}
      </div>}
    </div>;
  }

  return <div className="resume-sections" ref={root}>
    {definition.sections.map(section => {
      const ids = graph.sections[section.key] ?? [];
      if (!ids.length && !section.required && !editing) return null;
      return <details className="resume-outline" key={section.key} data-resume-section={section.key}>
        <summary>{section.label} <span>{ids.length || (section.required ? 'Требуется уточнение' : 'Пусто')}</span></summary>
        {ids.map(id => renderEntity(id, { section: section.key }))}
        {editing && (!ids.length || section.repeatable) && ids.length < 500 && <button type="button"
          onClick={() => add(section.entity_type, { section: section.key })}>Добавить · {definition.types[section.entity_type].label}</button>}
      </details>;
    })}
  </div>;
}
