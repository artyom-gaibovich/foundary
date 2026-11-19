import { useState } from 'react';
import { Check, NumberField, Select, Text, separated, withItem } from './controls';
import { detectors, methods, type Detector, type Field, type FieldType, type Method, type Profession, type Section, type Structure, type Summary } from './model';

const fieldTypes: Record<FieldType, string> = {
  text: 'Текст', text_list: 'Список текста', integer: 'Целое число', number: 'Число', boolean: 'Да или нет',
  date: 'Дата', month: 'Месяц', enum: 'Выбор из списка', children: 'Вложенные записи', reference: 'Ссылки на записи',
};
const bindings = { professional_skills: 'Профессиональные навыки', experience: 'Опыт', achievements: 'Достижения', summary: 'Краткое описание' };
const formatNames = { markdown: 'Markdown', pdf: 'PDF', docx: 'DOCX', hh: 'hh.ru' };
const typeNames: Record<string, string> = {
  person: 'Основные сведения', job: 'Место работы', project: 'Проект', achievement: 'Достижение', skill: 'Навык', about: 'О себе',
  education: 'Образование', language: 'Язык', course: 'Курс', outcome: 'Учебный результат', material: 'Материал', qualification: 'Квалификация',
};

function typeOptions(structure: Structure) {
  return Object.keys(structure.types).map(key => [key, typeNames[key] ?? key] as const);
}

type Props = { body: Profession; change: (body: Profession) => void; parents: Summary[]; definitionId: string; saved: boolean };

export function StructureEditor({ body, change, parents, definitionId, saved }: Props) {
  const [type, setType] = useState('');
  const [newType, setNewType] = useState('');
  const [sectionIndex, setSectionIndex] = useState<number>();
  const def = body.structure;
  const typeList = typeOptions(def);
  const selectedType = def.types[type] ? type : typeList[0]?.[0];
  const edit = (patch: Partial<Structure>) => change({ ...body, structure: { ...def, ...patch } });
  const selected = sectionIndex === undefined ? undefined : def.sections[sectionIndex];

  function updateSection(index: number, next: Section) {
    const previous = def.sections[index];
    if (previous.key === next.key || def.sections.some((entry, i) => i !== index && entry.key === next.key)) {
      edit({ sections: withItem(def.sections, index, next) });
      return;
    }
    const examples = body.examples.map(example => {
      const sections = { ...example.document.sections };
      sections[next.key] = sections[previous.key] ?? [];
      delete sections[previous.key];
      return { ...example, document: { ...example.document, sections } };
    });
    change({ ...body, examples, structure: { ...def, sections: withItem(def.sections, index, next) } });
  }

  function addSection() {
    const base = 'section_';
    let counter = def.sections.length + 1;
    while (def.sections.some(item => item.key === base + counter)) counter += 1;
    const key = base + counter;
    const section = { key, label: 'Новый раздел', entity_type: typeList[0]?.[0] ?? '', required: false, repeatable: true };
    change({
      ...body, structure: { ...def, sections: [...def.sections, section] },
      examples: body.examples.map(example => ({ ...example, document: { ...example.document, sections: { ...example.document.sections, [key]: [] } } })),
    });
    setSectionIndex(def.sections.length);
  }

  function moveSection(index: number, offset: number) {
    const sections = [...def.sections];
    const target = index + offset;
    [sections[index], sections[target]] = [sections[target], sections[index]];
    edit({ sections });
    setSectionIndex(target);
  }

  function deleteSection(index: number) {
    const key = def.sections[index].key;
    const examples = body.examples.map(example => {
      const sections = { ...example.document.sections };
      delete sections[key];
      return { ...example, document: { ...example.document, sections } };
    });
    change({ ...body, examples, structure: { ...def, sections: def.sections.filter((_, i) => i !== index) } });
    setSectionIndex(undefined);
  }

  return <>
    <div className="settings-grid">
      <Text label="Название направления" value={def.label} change={label => edit({ label })} />
      <Text label="Код направления" disabled={saved} value={def.profession_key} change={profession_key => edit({ profession_key })} />
      <Select label="Наследовать правила направления" value={body.parent_id ?? ''}
        options={[[ '', 'Без родителя' ], ...parents.filter(item => item.definition_id !== definitionId && item.active_revision_id).map(item => [item.definition_id, item.active_label ?? item.label] as const)]}
        change={value => change({ ...body, parent_id: value || null })} />
    </div>
    <section className="editor-section">
      <div className="settings-section-heading"><h3>Разделы и порядок</h3><button type="button" onClick={addSection}>Добавить раздел</button></div>
      <ol className="section-order">
        {def.sections.map((section, index) => <li key={index}>
          <button className="section-select" type="button" aria-expanded={sectionIndex === index} onClick={() => setSectionIndex(sectionIndex === index ? undefined : index)}>
            <strong>{section.label || section.key}</strong>
            <small>{typeNames[section.entity_type] ?? section.entity_type} · {section.repeatable ? 'Повторяемый' : 'Одна запись'}{section.required && ' · Обязательный'}</small>
          </button>
          <div className="section-movement">
            <button type="button" aria-label={`Поднять раздел «${section.label}»`} disabled={index === 0} onClick={() => moveSection(index, -1)}>Выше</button>
            <button type="button" aria-label={`Опустить раздел «${section.label}»`} disabled={index === def.sections.length - 1} onClick={() => moveSection(index, 1)}>Ниже</button>
          </div>
        </li>)}
      </ol>
      {selected && sectionIndex !== undefined && <div className="editor-inset" key={sectionIndex}>
        <div className="settings-grid">
          <Text label="Название раздела" value={selected.label} change={label => updateSection(sectionIndex, { ...selected, label })} />
          <Text label="Код раздела" value={selected.key} change={key => updateSection(sectionIndex, { ...selected, key })} />
          <Select label="Тип записи в разделе" value={selected.entity_type} options={typeList} change={entity_type => updateSection(sectionIndex, { ...selected, entity_type })} />
        </div>
        <div className="settings-actions">
          <Check label="Обязательный раздел" checked={selected.required} change={required => updateSection(sectionIndex, { ...selected, required })} />
          <Check label="Допускать несколько записей" checked={selected.repeatable} change={repeatable => updateSection(sectionIndex, { ...selected, repeatable })} />
          <button type="button" className="settings-remove" disabled={body.examples.some(example => example.document.sections[selected.key]?.length)} onClick={() => deleteSection(sectionIndex)}>Убрать раздел</button>
        </div>
        {body.examples.some(example => example.document.sections[selected.key]?.length) && <small>Перед удалением очистите этот раздел в примерах.</small>}
      </div>}
    </section>
    <details className="editor-section">
      <summary>Типы записей и поля</summary>
      <div className="settings-grid">
        <Select label="Тип записи" value={selectedType ?? ''} options={typeList} change={setType} />
        <div className="settings-inline settings-inline-end">
          <Text label="Код нового типа" value={newType} change={setNewType} placeholder="Например, course" />
          <button type="button" disabled={!/^[a-z][a-z0-9_]*$/.test(newType) || Boolean(def.types[newType])} onClick={() => {
            edit({ types: { ...def.types, [newType]: { fields: [] } } }); setType(newType); setNewType('');
          }}>Добавить тип</button>
        </div>
      </div>
      {selectedType && <TypeFields structure={def} type={selectedType} update={fields => edit({ types: { ...def.types, [selectedType]: { fields } } })} />}
    </details>
    <details className="editor-section">
      <summary>Роли содержания, проверки и представления</summary>
      <div className="settings-grid">
        {Object.entries(bindings).map(([key, label]) => <Select key={key} label={label} value={def.bindings[key] ?? ''}
          options={[[ '', 'Без привязки' ], ...typeList.flatMap(([typeKey, name]) => def.types[typeKey].fields.map(field => [
            `${typeKey}.${field.key}`, `${name} · ${field.label}`,
          ] as const))]}
          change={value => {
            const next = { ...def.bindings };
            if (value) next[key] = value;
            else delete next[key];
            edit({ bindings: next });
          }} />)}
      </div>
      <h3>Проверки структуры</h3>
      {def.checks.map((rule, index) => <div key={index} className="editor-inset settings-grid">
        <Text label="Код проверяемого правила" value={rule.rule_id} change={rule_id => edit({ checks: withItem(def.checks, index, { ...rule, rule_id }) })} />
        <Select label="Метод проверки" value={rule.method} options={Object.entries(methods)} change={value => {
          const method = value as Method;
          const detector = ['mixed', 'deterministic'].includes(method) ? rule.detector ?? 'required_fields' : undefined;
          edit({ checks: withItem(def.checks, index, { ...rule, method, detector }) });
        }} />
        {rule.detector && <Select label="Детектор структуры" value={rule.detector} options={Object.entries(detectors)} change={value => edit({ checks: withItem(def.checks, index, { ...rule, detector: value as Detector }) })} />}
        <button type="button" className="settings-remove" onClick={() => edit({ checks: def.checks.filter((_, i) => i !== index) })}>Убрать проверку</button>
      </div>)}
      <button type="button" onClick={() => edit({ checks: [...def.checks, { rule_id: '', method: 'human' }] })}>Добавить проверку</button>
      <h3>Представления</h3>
      <div className="settings-actions">{Object.entries(formatNames).map(([key, label]) => <Check key={key} label={label}
        checked={def.presentations.includes(key)} change={on => edit({ presentations: on ? [...def.presentations, key] : def.presentations.filter(item => item !== key) })} />)}</div>
    </details>
  </>;
}

function TypeFields({ structure, type, update }: { structure: Structure; type: string; update: (fields: Field[]) => void }) {
  const fields = structure.types[type].fields;
  const patch = (index: number, value: Partial<Field>) => update(withItem(fields, index, { ...fields[index], ...value }));
  return <div className="type-fields">
    {fields.map((field, index) => <details className="editor-details" key={`${type}:${index}`}>
      <summary>{field.label || field.key} <small>{fieldTypes[field.type]}{field.required && ' · Обязательное'}</small></summary>
      <div className="settings-grid">
        <Text label="Подпись поля" value={field.label} change={label => patch(index, { label })} />
        <Text label="Код поля" value={field.key} change={key => patch(index, { key })} />
        <Select label="Формат значения" value={field.type} options={Object.entries(fieldTypes)} change={value => {
          const next = value as FieldType;
          const edge = next === 'children' || next === 'reference';
          patch(index, { type: next, target_type: edge ? field.target_type ?? Object.keys(structure.types)[0] : undefined,
            enum_values: next === 'enum' ? field.enum_values ?? ['вариант'] : undefined, min_items: undefined, max_items: undefined, max_length: undefined });
        }} />
        <Check label="Обязательное поле" checked={field.required} change={required => patch(index, { required })} />
        {(field.type === 'children' || field.type === 'reference') &&
          <Select label="Связанный тип" value={field.target_type ?? ''} options={typeOptions(structure)} change={target_type => patch(index, { target_type })} />}
        {field.type === 'enum' && <label className="settings-field">Варианты выбора
          <input defaultValue={field.enum_values?.join(', ')} onBlur={event => patch(index, { enum_values: separated(event.target.value) })} />
        </label>}
        {(field.type === 'text' || field.type === 'text_list') && <NumberField label="Максимальная длина текста" value={field.max_length} change={max_length => patch(index, { max_length })} />}
        {['children', 'reference', 'text_list'].includes(field.type) && <>
          <NumberField label="Минимум элементов" value={field.min_items} change={min_items => patch(index, { min_items })} />
          <NumberField label="Максимум элементов" value={field.max_items} change={max_items => patch(index, { max_items })} />
        </>}
      </div>
      <button type="button" className="settings-remove" onClick={() => update(fields.filter((_, i) => i !== index))}>Убрать поле</button>
    </details>)}
    <button type="button" onClick={() => update([...fields, { key: `field_${fields.length + 1}`, label: 'Новое поле', type: 'text', required: false }])}>Добавить поле</button>
  </div>;
}

export function DictionaryEditor({ body, change }: Pick<Props, 'body' | 'change'>) {
  return <section>
    <div className="settings-section-heading"><h3>Словарь направления</h3>
      <button type="button" onClick={() => change({ ...body, dictionary: [...body.dictionary, { term: '', aliases: [] }] })}>Добавить термин</button>
    </div>
    <p className="muted">Соберите профессиональные термины и варианты их написания.</p>
    {body.dictionary.map((entry, index) => <div className="editor-inset" key={index}>
      <div className="settings-grid">
        <Text label="Термин" value={entry.term} change={term => change({ ...body, dictionary: withItem(body.dictionary, index, { ...entry, term }) })} />
        <label className="settings-field">Варианты через запятую
          <input defaultValue={entry.aliases.join(', ')} onBlur={event => change({ ...body, dictionary: withItem(body.dictionary, index, { ...entry, aliases: separated(event.target.value) }) })} />
        </label>
      </div>
      <button type="button" className="settings-remove" onClick={() => change({ ...body, dictionary: body.dictionary.filter((_, i) => i !== index) })}>Убрать термин</button>
    </div>)}
  </section>;
}
