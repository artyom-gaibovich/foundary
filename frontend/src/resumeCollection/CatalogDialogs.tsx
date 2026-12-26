import { useState } from 'react';
import { useResource } from '../resumes/model';
import { ActionButton, DetailPanel, Feedback, FormDialog, FormField } from '../ui/controls';
import { Check, Choices, Codes, DialogButtons, experience, formats, Salary, Select, statuses } from './fields';
import {
  catalog, collection, invalidSalary, jsonHeaders, number, save, timestamp, useAction, useSearch,
  type Filters, type Job, type Run, type Scope, type Selection,
} from './model';

export function FilterPanel({ initial, close, apply }: { initial: Filters; close: () => void; apply: (next: Filters) => void }) {
  const [values, setValues] = useState(initial);
  const [revision, setRevision] = useState(0);
  const [offset, setOffset] = useState(0);
  const [reset, setReset] = useState(0);
  const runs = useResource<{ runs: Run[] }>(collection + '/runs?limit=100&offset=' + offset, revision);
  const jobs = useResource<{ jobs: Job[] }>(collection + '/jobs', revision);
  const update = (patch: Filters) => setValues(prev => ({ ...prev, ...patch }));
  const invalid = invalidSalary(values);
  return <DetailPanel open title="Фильтры каталога" onClose={close}>
    <div className="rc-panel">
      <div className="rc-scroll rc-stack">
        <FormField label="Регион" placeholder="Все регионы" value={values.region || ''} onChange={event => update({ region: event.target.value })} />
        {(runs.error || jobs.error) && <Feedback error retry={() => setRevision(n => n + 1)}>{runs.error || jobs.error}</Feedback>}
        <Select label="Задание" value={values.job_id || ''} change={id => update({ job_id: id || null, run_id: null })}
          options={{ '': 'Все задания', ...Object.fromEntries((jobs.value?.jobs || []).map(job => [job.job_id, job.name])) }} />
        <Select label="Запуск" value={values.run_id || ''} change={id => update({ run_id: id || null })}
          options={{ '': 'Все запуски', ...Object.fromEntries((runs.value?.runs || [])
            .filter(run => !values.job_id || run.job_id === values.job_id)
            .map(run => [run.run_id, run.name + ' · ' + timestamp(run.created_at)])) }} />
        {(!!offset || runs.value?.runs.length === 100) && <div className="rc-row">
          <ActionButton disabled={!offset} onClick={() => setOffset(offset - 100)}>Более новые</ActionButton>
          <ActionButton disabled={runs.value?.runs.length !== 100} onClick={() => setOffset(offset + 100)}>Более ранние</ActionButton>
        </div>}
        <Choices label="Общий опыт" options={experience} values={values.experience} change={experience => update({ experience })} />
        <Choices local label="Формат работы" options={formats} values={values.work_format} change={work_format => update({ work_format })} />
        <Codes key={reset} label="Навыки" values={values.skills} change={skills => update({ skills })} hint="Названия через запятую" />
        <Choices local label="Статус поиска" options={statuses} values={values.status} change={status => update({ status })} />
        <Salary unit="₽" value={values} update={update} />
        <Check label="Только полные карточки" checked={values.only_complete} onChange={only_complete => update({ only_complete })} />
      </div>
      <footer className="rc-footer">
        {invalid && <Feedback error>{invalid}</Feedback>}
        <div className="rc-between">
          <ActionButton variant="text" onClick={() => { setValues({ query: initial.query }); setReset(n => n + 1); }}>Сбросить фильтры</ActionButton>
          <ActionButton variant="contained" disabled={!!invalid} onClick={() => apply(values)}>Применить</ActionButton>
        </div>
      </footer>
    </div>
  </DetailPanel>;
}

export type Editor = { edit?: Selection; ids: string[]; add?: boolean };
export function SelectionDialog({ editor, selections, filters, count, close, done }: {
  editor: Editor; selections: Selection[]; filters: Filters; count: number; close: () => void; done: (value: Selection) => void;
}) {
  const { edit, add, ids } = editor;
  const [name, setName] = useState(edit?.name || '');
  const [manual, setManual] = useState(ids.length > 0);
  const lists = selections.filter(item => item.kind === 'manual');
  const [target, setTarget] = useState(add ? lists[0]?.selection_id || '' : '');
  const action = useAction();
  const taken = selections.some(item => item.selection_id !== edit?.selection_id && item.name.toLowerCase() === name.trim().toLowerCase());
  const existing = edit || lists.find(list => list.selection_id === target);
  const submit = () => action.perform(async () => {
    const title = name.trim();
    const url = catalog + '/selections';
    if (existing) {
      done(await save<Selection>(url + '/' + existing.selection_id,
        { revision: existing.revision, ...(edit ? { name: title } : { add: ids }) }, 'PATCH'));
    } else {
      done(await save<Selection>(url, { name: title, ...(manual ? { ids, kind: 'manual' } : { filters, kind: 'dynamic' }) }));
    }
  });
  return <FormDialog title={edit ? 'Переименовать выборку' : add ? 'Добавить в ручную выборку' : 'Создать выборку'}
    onClose={() => !action.busy && close()}>
    <div className="rc-stack rc-dialog">
      {add && <Select label="Выборка" value={target} change={setTarget}
        options={{ '': 'Новая выборка', ...Object.fromEntries(lists.map(item => [item.selection_id, item.name + ' · ' + number(item.count)])) }} />}
      {!target && <FormField label="Название" value={name} onChange={event => setName(event.target.value)}
        error={taken} helperText={taken ? 'Это название уже занято' : undefined} />}
      {!edit && !add && <>
        <div>
          <Check radio="kind" label="Ручная" checked={manual} onChange={() => setManual(true)} disabled={!ids.length} />
          <small>Сохранить выделенные резюме · {number(ids.length)}. Состав меняете вы.</small>
        </div>
        <div>
          <Check radio="kind" label="Динамическая" checked={!manual} onChange={() => setManual(false)} />
          <small>Сохранить условия поиска по всему каталогу. Состав обновляется автоматически.</small>
          <small>В текущем результате {number(count)} резюме.</small>
        </div>
      </>}
      {add && <small>Выделено {number(ids.length)}. Уже добавленные резюме останутся в одном экземпляре.</small>}
      {action.error && <Feedback error>{action.error}</Feedback>}
      <DialogButtons close={close} busy={action.busy} blocked={!target && (!name.trim() || taken)}
        label={edit ? 'Сохранить' : target ? 'Добавить' : 'Создать выборку'} action={submit} />
    </div>
  </FormDialog>;
}

export type ExportTarget = { label: string; count: number; scope: Scope };
type Coverage = { total: number; complete: number; incomplete: number };
export function ExportDialog({ targets, close }: { targets: ExportTarget[]; close: () => void }) {
  const [index, setIndex] = useState(Math.max(0, targets.findIndex(target => target.count > 0)));
  const [options, setOptions] = useState({ markdown: true, jsonl: true, include_source: false, include_incomplete: false });
  const action = useAction();
  const body = { ...targets[index].scope, ...options };
  const enabled = (options.markdown || options.jsonl) && targets[index].count > 0;
  const preview = useSearch<Coverage>(catalog + '/export/preview', enabled ? body : undefined);
  const coverage = preview.value;
  const count = coverage && (options.include_incomplete ? coverage.total : coverage.complete);
  const check = (key: keyof typeof options, label: string) => <Check label={label} checked={options[key]} disabled={action.busy}
    onChange={value => setOptions({ ...options, [key]: value })} />;
  function download() {
    return action.perform(async () => {
      const result = await fetch(catalog + '/export', { method: 'POST', headers: jsonHeaders, body: JSON.stringify(body) });
      if (!result.ok) {
        const error = await result.json().catch(() => ({}));
        throw new Error(error.message || 'Не удалось скачать архив.');
      }
      const link = document.createElement('a');
      link.href = URL.createObjectURL(await result.blob());
      link.download = 'foundary-resumes.zip';
      document.body.append(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
      close();
    });
  }
  return <FormDialog title="Выгрузка резюме" onClose={() => !action.busy && close()}>
    <div className="rc-stack rc-dialog">
      <div className="rc-choices"><strong>Что выгрузить</strong>
        {targets.map(({ label, count }, i) => <Check key={i} label={label + ' · ' + number(count)} radio="scope"
          checked={index === i} disabled={!count || action.busy} onChange={() => { setIndex(i); setOptions({ ...options, include_incomplete: false }); }} />)}
      </div>
      <div className="rc-choices"><strong>Файлы в архиве ZIP</strong>
        {check('markdown', 'Markdown · отдельный файл для каждого резюме')}
        {check('jsonl', 'JSONL · один файл со всеми резюме')}
      </div>
      {check('include_source', 'Добавить ссылки и идентификаторы hh.ru')}
      {(options.include_incomplete || !!coverage?.incomplete) && check('include_incomplete',
        'Включить неполные карточки' + (coverage ? ' · ' + number(coverage.incomplete) : ''))}
      {!enabled ? <small>{targets[index].count ? 'Выберите хотя бы один формат.' : 'Нет резюме для выгрузки.'}</small>
        : preview.error ? <Feedback error retry={preview.retry}>{preview.error}</Feedback>
          : <div className="rc-banner" role="status">{coverage ? <>
            <strong>В архиве {number(count!)} резюме</strong>
            <small>В исходном списке полных карточек {number(coverage.complete)} · неполных {number(coverage.incomplete)}.</small>
            <small>Последние версии без контактных полей.</small>
          </> : 'Проверяем состав архива…'}</div>}
      {action.error && <Feedback error>{action.error}</Feedback>}
      <DialogButtons close={close} busy={action.busy} blocked={!count} label={action.busy ? 'Подготовка…' : 'Скачать ZIP'} action={download} />
    </div>
  </FormDialog>;
}
