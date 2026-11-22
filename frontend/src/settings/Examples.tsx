import { useState, type ReactNode } from 'react';
import { Check, NumberField, Select, Text, lines, withItem } from './controls';
import {
  exampleDocument, id, isIt, type Entity, type Example, type ExampleDocument, type Field, type Profession, type Structure, type Value,
} from './model';

function entityName(entity: Entity, structure: Structure) {
  const fields = structure.types[entity.type]?.fields ?? [];
  const values = fields.filter(field => !['children', 'reference'].includes(field.type))
    .map(field => entity.values[field.key]);
  return values.find(value => typeof value === 'string' && value.trim()) as string | undefined ?? 'Новая запись';
}

export function DocumentPreview({ structure, document }: { structure: Structure; document: ExampleDocument }) {
  const byId = new Map(document.entities.map(entity => [entity.id, entity]));
  function render(id: string, ancestors: string[] = []): ReactNode {
    const entity = byId.get(id);
    if (!entity || ancestors.includes(id) || ancestors.length >= 6) return null;
    const fields = (structure.types[entity.type]?.fields ?? []).filter(field => entity.values[field.key] !== undefined);
    return <div className="sample-entry" key={id}>
      {fields.map(field => {
        const value = entity.values[field.key];
        if (Array.isArray(value) && field.type === 'children') return <div className="sample-children" key={field.key}>
          <h4>{field.label}</h4>{value.map(child => render(child, [...ancestors, id]))}
        </div>;
        if (Array.isArray(value) && field.type === 'reference') return <p key={field.key}><span>{field.label}</span>{value.map(ref => {
          const target = byId.get(ref);
          return target ? entityName(target, structure) : 'Запись отсутствует';
        }).join(', ')}</p>;
        const label = ['name', 'title', 'company', 'institution'].includes(field.key);
        const text = Array.isArray(value) ? value.join(', ') : typeof value === 'boolean' ? value ? 'Да' : 'Нет' : value;
        return label ? <h4 key={field.key}>{text}</h4> : <p key={field.key}><span>{field.label}</span>{text}</p>;
      })}
    </div>;
  }
  return <article className="sample-document" aria-label="Предпросмотр резюме">
    {structure.sections.filter(section => document.sections[section.key]?.length).map((section, index) => <section key={index}>
      <h3>{section.label}</h3>{document.sections[section.key].map(entry => render(entry))}
    </section>)}
    {!document.entities.length && <p>Добавьте записи, чтобы увидеть резюме.</p>}
  </article>;
}

type DocumentEditorProps = { example: Example; structure: Structure; change: (example: Example) => void };

function DocumentEditor({ example, structure, change }: DocumentEditorProps) {
  const doc = example.document;
  const achievementPath = isIt(structure) ? structure.bindings.achievements?.split('.') : undefined;
  const byId = new Map(doc.entities.map(entity => [entity.id, entity]));
  const referenced = new Set(doc.entities.flatMap(entity => (structure.types[entity.type]?.fields ?? [])
    .filter(field => field.type === 'reference').flatMap(field => entity.values[field.key] ?? [])));

  function editValue(entityId: string, key: string, value: Value | undefined) {
    change({ ...example, document: { ...doc, entities: doc.entities.map(entity => {
      if (entity.id !== entityId) return entity;
      const values = { ...entity.values };
      if (value === undefined) delete values[key];
      else values[key] = value;
      return { ...entity, values };
    }) } });
  }

  function add(type: string, section: string, owner?: string, field?: string) {
    const entity = { id: id(), type, values: {}, source_refs: [] };
    const parents = owner && field ? doc.entities.map(parent => parent.id === owner
      ? { ...parent, values: { ...parent.values, [field]: [...(parent.values[field] as string[] ?? []), entity.id] } }
      : parent) : doc.entities;
    const sections = owner ? doc.sections : { ...doc.sections, [section]: [...(doc.sections[section] ?? []), entity.id] };
    change({ ...example, document: { ...doc, entities: [...parents, entity], sections } });
  }

  function descendants(entityId: string, visited = new Set<string>()) {
    if (visited.has(entityId)) return visited;
    visited.add(entityId);
    const entity = byId.get(entityId);
    if (!entity) return visited;
    for (const field of structure.types[entity.type]?.fields ?? []) {
      const values = entity.values[field.key];
      if (field.type === 'children' && Array.isArray(values)) values.forEach(value => descendants(value, visited));
    }
    return visited;
  }

  function remove(entityId: string) {
    const removed = descendants(entityId);
    const achievement_reviews = Object.fromEntries(Object.entries(example.achievement_reviews).filter(([key]) => !removed.has(key)));
    const entities = doc.entities.filter(entity => !removed.has(entity.id)).map(entity => {
      const values = { ...entity.values };
      for (const field of (structure.types[entity.type]?.fields ?? [])) {
        const current = values[field.key];
        if (field.type === 'children' && Array.isArray(current)) values[field.key] = current.filter(value => !removed.has(value));
      }
      return { ...entity, values };
    });
    const sections = Object.fromEntries(Object.entries(doc.sections).map(([key, ids]) => [key, ids.filter(value => !removed.has(value))]));
    change({ ...example, achievement_reviews, document: { ...doc, sections, entities } });
  }

  function render(id: string, section: string, ancestors: string[] = []): ReactNode {
    const entity = byId.get(id);
    if (!entity || ancestors.includes(id) || ancestors.length >= 6) return null;
    const fields = structure.types[entity.type]?.fields ?? [];
    const blocked = Array.from(descendants(id)).some(value => referenced.has(value));
    const review = example.achievement_reviews[id];
    return <details key={id} className="editor-details">
      <summary>{entityName(entity, structure)}</summary>
      <div className="editor-fields">
        {fields.map((field, index) => {
          const value = entity.values[field.key];
          if (field.type === 'children') {
            const children = Array.isArray(value) ? value : [];
            return <div className="owned-records" key={index}>
              <div className="settings-section-heading"><h4>{field.label}</h4>
                <button type="button" disabled={children.length >= (field.max_items ?? 500) || ancestors.length >= 5 || !field.target_type}
                  onClick={() => add(field.target_type!, section, id, field.key)}>Добавить запись</button>
              </div>
              {children.map(child => render(child, section, [...ancestors, id]))}
            </div>;
          }
          if (field.type === 'reference') {
            const selected = Array.isArray(value) ? value : [];
            const targets = doc.entities.filter(candidate => candidate.type === field.target_type);
            return <fieldset className="field-references" key={index}>
              <legend>{field.label}</legend>
              {!targets.length && <small>Сначала добавьте связанные записи в их раздел.</small>}
              {targets.map(target => <Check key={target.id} label={entityName(target, structure)} checked={selected.includes(target.id)}
                change={on => editValue(id, field.key, on ? [...selected, target.id] : selected.filter(ref => ref !== target.id))} />)}
            </fieldset>;
          }
          return <ValueField key={index} field={field} value={value} change={next => editValue(id, field.key, next)} />;
        })}
        {achievementPath?.[0] === entity.type && <fieldset className="field-references">
          <legend>Разбор IT-достижения</legend>
          <small>Отметьте три цитаты в порядке появления. Смысл и связь между ними оценивает оператор.</small>
          {([['what', 'Что сделано'], ['how', 'Как именно'], ['result', 'Результат']] as const).map(([key, label]) =>
            <Text key={key} label={label} value={review?.[key] ?? ''} change={value => change({
              ...example, achievement_reviews: { ...example.achievement_reviews, [id]: { ...{ what: '', how: '', result: '' }, ...review, [key]: value } },
            })} />)}
        </fieldset>}
      </div>
      <button type="button" className="settings-remove" disabled={blocked} onClick={() => remove(id)}>Убрать запись</button>
      {blocked && <small>Сначала уберите ссылки на эту запись.</small>}
    </details>;
  }

  return <div className="sample-edit">
    {structure.sections.map((section, index) => {
      const entries = doc.sections[section.key] ?? [];
      return <div className="sample-edit-section" key={index}>
        <div className="settings-section-heading"><h4>{section.label}</h4>
          <button type="button" disabled={!section.repeatable && entries.length > 0} onClick={() => add(section.entity_type, section.key)}>Добавить запись</button>
        </div>
        {entries.map(entry => render(entry, section.key))}
        {!entries.length && <small>{section.required ? 'Нужна хотя бы одна запись.' : 'Записей пока нет.'}</small>}
      </div>;
    })}
  </div>;
}

function ValueField({ field, value, change }: { field: Field; value: Value | undefined; change: (value: Value | undefined) => void }) {
  const label = field.label + (field.required ? ' · обязательное' : '');
  if (field.type === 'enum' || field.type === 'boolean') {
    const options = field.type === 'enum' ? (field.enum_values ?? []).map(item => [item, item] as const) : [['true', 'Да'], ['false', 'Нет']] as const;
    return <Select label={label} value={value === undefined ? '' : String(value)} options={[[ '', 'Не заполнено' ], ...options]}
      change={next => change(next === '' ? undefined : field.type === 'boolean' ? next === 'true' : next)} />;
  }
  if (field.type === 'integer' || field.type === 'number') return <NumberField label={label} value={typeof value === 'number' ? value : undefined} change={change} />;
  if (field.type === 'text_list') return <label className="settings-field">{label}
    <textarea rows={3} defaultValue={Array.isArray(value) ? value.join('\n') : ''} onBlur={event => change(lines(event.target.value))} />
    <small>Одна строка на значение.</small>
  </label>;
  return <Text label={label} area={field.type === 'text' && (typeof value === 'string' ? value.length > 80 : false)} value={typeof value === 'string' ? value : ''} change={next => change(next === '' ? undefined : next)} />;
}

export function ExamplesEditor({ body, change }: { body: Profession; change: (body: Profession) => void }) {
  const [selected, setSelected] = useState(0);
  const [editing, setEditing] = useState(false);
  const index = Math.min(selected, body.examples.length - 1);
  const example = body.examples[index];
  const update = (value: Example) => change({ ...body, examples: withItem(body.examples, index, value) });
  return <div>
    <div className="settings-section-heading"><h3>Синтетические примеры</h3>
      <button type="button" disabled={body.examples.length >= 8} onClick={() => {
        change({ ...body, examples: [...body.examples, { label: 'Новый пример', document: exampleDocument(body.structure), achievement_reviews: {} }] });
        setSelected(body.examples.length); setEditing(true);
      }}>Добавить пример</button>
    </div>
    {example ? <>
      <div className="sample-controls">
        <Select label="Пример для предпросмотра" value={String(index)} options={body.examples.map((item, i) => [String(i), item.label])} change={value => setSelected(Number(value))} />
        <button type="button" aria-pressed={editing} onClick={() => setEditing(!editing)}>{editing ? 'Свернуть редактирование' : 'Редактировать пример'}</button>
      </div>
      <div className={editing ? 'sample-layout' : 'sample-layout preview-only'} key={example.document.document_id}>
        {editing && <div>
          <Text label="Название примера" value={example.label} change={label => update({ ...example, label })} />
          <DocumentEditor example={example} structure={body.structure} change={update} />
          <button type="button" className="settings-remove" onClick={() => change({ ...body, examples: body.examples.filter((_, i) => i !== index) })}>Убрать пример</button>
        </div>}
        <DocumentPreview structure={body.structure} document={example.document} />
      </div>
    </> : <p className="muted">Добавьте пример, чтобы проверить заполнение и порядок разделов.</p>}
  </div>;
}
