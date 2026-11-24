import { useEffect, useRef, useState, type MutableRefObject } from 'react';
import { ActionButton, StatusBadge } from '../ui/controls';
import { Dialog, ErrorNotice, Select, Text } from './controls';
import { EffectiveRules } from './EffectiveRules';
import { ExamplesEditor } from './Examples';
import { Imported } from './Imported';
import { RulesEditor, cleanRule } from './RuleEditor';
import { DictionaryEditor, StructureEditor } from './StructureEditor';
import {
  api, directionTemplate, id, isProfession, keyOf, kindNames, presets, SettingsError, titleOf,
  type History, type Kind, type Pack, type Preset, type Profile, type Rule, type Settings, type Stage, type Summary, type Workspace,
} from './model';
import './settings.css';

type Tab = 'structure' | 'dictionary' | 'examples' | 'rules' | 'imported' | 'history';
type Form = { id: string; kind: Kind; body: Settings; saved?: Workspace };
type Command = { stage: Stage; restore?: History; after?: () => void };
export type NavigationGuard = (next: () => void) => void;

const descriptions: Record<string, string> = {
  structure: 'Состав, порядок и связи разделов резюме.',
  rules: 'Область действия, способ проверки и примеры правил.',
  examples: 'Проверьте структуру на синтетическом резюме.',
  history: 'Сохранённые черновики и утверждённые редакции.',
};

function snapshot(workspace: Workspace): Form {
  return { id: workspace.definition_id, kind: workspace.kind, body: workspace.latest.body, saved: workspace };
}

function blank(kind: 'rule_pack' | 'profile', initial?: Rule): Form {
  const common = { key: initial ? 'imported_rules' : kind === 'profile' ? 'new_profile' : 'new_rules', label: initial ? 'Перенесённые правила' : '', rules: initial ? [initial] : [] };
  return { id: id(), kind, body: kind === 'profile' ? { ...common, preset: 'balance' } : { ...common, placement: 'general' } };
}

function getTabs(kind: Kind): [Tab, string][] {
  const tail: [Tab, string][] = [['imported', 'Перенос'], ['history', 'История']];
  return kind === 'profession'
    ? [['structure', 'Структура'], ['rules', 'Правила'], ['dictionary', 'Словарь'], ['examples', 'Примеры'], ...tail]
    : [['rules', 'Правила'], ...tail];
}

function SavedHistory({ form, open, updated }: { form: Form; open: (entry: History) => void; updated: string | undefined }) {
  const [history, setHistory] = useState<History[]>();
  const [error, setError] = useState<Error>();
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    if (!form.saved) return;
    const controller = new AbortController();
    setError(undefined); setHistory(undefined);
    api<{ revisions: History[] }>(`/workspaces/${form.id}/history`, { signal: controller.signal })
      .then(value => setHistory(value.revisions)).catch(error => { if (!controller.signal.aborted) setError(error); });
    return () => controller.abort();
  }, [form.id, form.saved, updated, retry]);
  if (!form.saved) return <p className="muted">История появится после первого сохранения.</p>;
  if (error) return <ErrorNotice error={error} retry={() => setRetry(value => value + 1)} />;
  if (!history) return <p role="status" className="muted">Загружаем историю…</p>;
  return <ol className="revision-history">{history.map((entry, index) => <li key={entry.revision_id}>
    <div className="revision-title">
      <strong>Редакция {history.length - index} · {entry.stage === 'draft' ? 'Черновик' : 'Утверждение'}</strong>
      {form.saved?.active_revision_id === entry.revision_id && <StatusBadge tone="success">Действует</StatusBadge>}
      {entry.restored_from && <StatusBadge>Восстановление</StatusBadge>}
    </div>
    <p className="muted">{entry.actor} · <time dateTime={entry.created_at}>{new Date(entry.created_at.replace(' ', 'T')).toLocaleString('ru-RU')}</time></p>
    <p>{entry.reason}</p>
    <details className="editor-details">
      <summary>{titleOf(entry.body)} · содержимое редакции</summary>
      {isProfession(entry.body) && <ul>{entry.body.structure.sections.map(section => <li key={section.key}>{section.label}</li>)}</ul>}
      <p className="muted">Правил · {entry.body.rules.length}</p>
      {entry.body.rules.length > 0 && <ul>{entry.body.rules.map(rule => <li key={rule.revision_id}>{rule.rule_id} · {rule.statement}</li>)}</ul>}
      {entry.restored_from && <p className="muted">Источник восстановления · {history.length - history.findIndex(item => item.revision_id === entry.restored_from)}</p>}
    </details>
    {form.saved?.active_revision_id !== entry.revision_id && <button type="button" onClick={() => open(entry)}>Восстановить как новую редакцию</button>}
  </li>)}</ol>;
}

export function SettingsPage({ professions, guard, initialDefinitionId }: {
  professions: boolean; guard: MutableRefObject<NavigationGuard | undefined>; initialDefinitionId?: string;
}) {
  const [catalog, setCatalog] = useState<Summary[]>();
  const [catalogError, setCatalogError] = useState<Error>();
  const [counter, setCounter] = useState(0);
  const [form, setForm] = useState<Form>();
  const [tab, setTab] = useState<Tab>(professions ? 'structure' : 'rules');
  const [screen, setScreen] = useState<'catalog' | 'effective'>('catalog');
  const [busy, setBusy] = useState(false);
  const [command, setCommand] = useState<Command>();
  const [pending, setPending] = useState<{ next: () => void; discard?: () => void }>();
  const [catalogOpen, setCatalogOpen] = useState(false);
  const [reason, setReason] = useState('');
  const [error, setError] = useState<Error>();
  const [conflict, setConflict] = useState<Workspace>();
  const [notice, setNotice] = useState('');
  const initialized = useRef(false);
  const selectedKind = professions ? 'profession' : undefined;
  const candidates = catalog?.filter(item => selectedKind ? item.kind === selectedKind : item.kind !== 'profession') ?? [];
  const dirty = Boolean(form && (!form.saved || JSON.stringify(form.body) !== JSON.stringify(form.saved.latest.body)));
  const refresh = () => setCounter(value => value + 1);

  async function choose(definitionId: string, selectedTab?: Tab) {
    setBusy(true); setError(undefined); setConflict(undefined); setNotice('');
    try {
      const saved = await api<Workspace>(`/workspaces/${definitionId}`);
      setForm(snapshot(saved)); setCatalogOpen(false); setTab(selectedTab ?? (saved.kind === 'profession' ? 'structure' : 'rules'));
    } catch (problem) { setError(problem as Error); }
    finally { setBusy(false); }
  }

  useEffect(() => {
    const controller = new AbortController();
    setCatalogError(undefined);
    api<{ workspaces: Summary[] }>('/workspaces', { signal: controller.signal }).then(value => {
      if (controller.signal.aborted) return;
      setCatalog(value.workspaces);
      if (initialized.current) return;
      initialized.current = true;
      const eligible = value.workspaces.filter(item => professions ? item.kind === 'profession' : item.kind !== 'profession');
      const first = eligible.find(item => item.definition_id === initialDefinitionId) ?? eligible[0];
      if (first) void choose(first.definition_id);
    }).catch(problem => { if (!controller.signal.aborted) setCatalogError(problem); });
    return () => controller.abort();
  }, [counter, professions, initialDefinitionId]);

  function leave(next: () => void, discard?: () => void) {
    if (dirty) setPending({ next, discard });
    else next();
  }

  useEffect(() => {
    guard.current = leave;
    const protect = (event: BeforeUnloadEvent) => {
      if (dirty) { event.preventDefault(); event.returnValue = ''; }
    };
    window.addEventListener('beforeunload', protect);
    return () => { guard.current = undefined; window.removeEventListener('beforeunload', protect); };
  }, [dirty, guard]);

  function start(next: Form, nextTab: Tab) {
    setForm(next); setCatalogOpen(false); setTab(nextTab); setScreen('catalog'); setConflict(undefined); setError(undefined); setNotice('');
  }

  function update(body: Settings) {
    if (form) setForm({ ...form, body });
    setNotice('');
    if (!(error instanceof SettingsError && error.code === 'REVISION_CONFLICT')) setError(undefined);
  }

  function openCommand(next: Command) {
    setReason(''); setError(undefined); setCommand(next);
  }

  async function save() {
    if (!form || !command || !reason.trim()) return;
    setBusy(true); setError(undefined); setNotice('');
    const path = `/workspaces/${form.id}`;
    const audit = { actor: 'Оператор', reason, kind: form.kind, expected_revision_id: form.saved?.latest_revision_id ?? null };
    try {
      const saved = await (command.restore
        ? api<Workspace>(`${path}/restore/${command.restore.revision_id}`, { method: 'POST', body: audit })
        : api<Workspace>(path, { method: 'PUT', body: { ...audit, stage: command.stage, body: { ...form.body, rules: form.body.rules.map(cleanRule) } } }));
      setForm(snapshot(saved)); setCommand(undefined); setConflict(undefined); refresh();
      setNotice(command.restore ? 'Содержимое восстановлено как новая редакция.' : command.stage === 'active' ? 'Редакция утверждена.' : 'Черновик сохранён.');
      command.after?.();
    } catch (problem) {
      setError(problem as Error);
      if (problem instanceof SettingsError && problem.code === 'REVISION_CONFLICT') {
        setCommand(undefined);
        try { setConflict(await api<Workspace>(path)); } catch { refresh(); }
      }
    } finally { setBusy(false); }
  }

  async function validate() {
    if (!form) return;
    setBusy(true); setError(undefined); setNotice('');
    try {
      const checked = await api<{ examples_checked: number }>('/check', { method: 'POST', body: {
        definition_id: form.id, kind: form.kind, body: { ...form.body, rules: form.body.rules.map(cleanRule) },
      } });
      setNotice(form.kind === 'profession' ? `Проверка пройдена. Проверено примеров · ${checked.examples_checked}.` : 'Карточки правил прошли проверку.');
    } catch (problem) { setError(problem as Error); }
    finally { setBusy(false); }
  }

  function copy() {
    if (!form) return;
    const key = keyOf(form.body);
    let suffix = 1;
    const reserved = new Set(candidates.map(item => item.key));
    const copyKey = () => `${key.slice(0, 68)}_copy${suffix}`;
    while (reserved.has(copyKey())) suffix += 1;
    const body = isProfession(form.body)
      ? { ...form.body, structure: { ...form.body.structure, profession_key: copyKey(), label: `${titleOf(form.body)} — копия` } }
      : { ...form.body, key: copyKey(), label: `${titleOf(form.body)} — копия` };
    start({ id: id(), kind: form.kind, body }, tab);
    setNotice('Ваши изменения перенесены в новый черновик. Сохраните его отдельно.');
  }

  function switchScreen(next: 'catalog' | 'effective') {
    if (screen === next) return;
    leave(() => { setScreen(next); setError(undefined); setNotice(''); }, () => {
      if (form) setForm(form.saved ? snapshot(form.saved) : undefined);
    });
  }

  function addDirection(template: 'it' | 'teacher' | 'empty') {
    leave(() => { const body = directionTemplate(template); start({ id: body.structure.definition_id, body, kind: 'profession' }, 'structure'); });
  }

  function adopt(rule: Rule) {
    const local = { ...rule, revision_id: id() };
    if (!form) start(blank('rule_pack', local), 'rules');
    else { update({ ...form.body, rules: [...form.body.rules, local] }); setTab('rules'); }
  }

  const title = professions ? 'Профессиональные направления' : 'Правила и профили';
  const shownTab = form ? getTabs(form.kind) : [];
  return <div className="settings-page" aria-busy={busy}>
    <header className="heading settings-heading">
      <div><h1>{title}</h1><p>{professions ? 'Структура резюме, словарь и правила для профессиональной области.' : 'Настройте подачу и проверьте применимость правил до адаптации.'}</p></div>
      {professions && <ActionButton onClick={() => addDirection('empty')}>Новое направление</ActionButton>}
    </header>
    {!professions && <nav className="settings-tabs workspace-switch" aria-label="Рабочая область правил">
      <button type="button" aria-current={screen === 'catalog' ? 'page' : undefined} onClick={() => switchScreen('catalog')}>Настройки</button>
      <button type="button" aria-current={screen === 'effective' ? 'page' : undefined} onClick={() => switchScreen('effective')}>Эффективные правила</button>
    </nav>}
    {catalogError && <ErrorNotice error={catalogError} retry={refresh} />}
    {!catalog && !catalogError && <p role="status" className="settings-message">Загружаем настройки…</p>}
    {catalog && screen === 'effective' && <EffectiveRules catalog={catalog} changed={refresh} />}
    {catalog && screen === 'catalog' && <div className="settings-layout">
      <aside className={`settings-catalog ${form ? 'has-current' : ''} ${catalogOpen ? 'catalog-open' : ''}`} aria-label={professions ? 'Каталог направлений' : 'Каталог правил и профилей'}>
        {form && <button type="button" className="mobile-catalog-trigger" aria-expanded={catalogOpen} aria-controls="settings-catalog-items"
          onClick={() => setCatalogOpen(!catalogOpen)}>{professions ? 'Выбрать направление' : 'Выбрать настройки'}</button>}
        <div id="settings-catalog-items">
        <h2>{professions ? 'Направления' : 'Рабочие области'}</h2>
        {candidates.length > 0 ? <ul className="settings-list catalog-list">{candidates.map(item => <li key={item.definition_id}>
          <button type="button" aria-current={form?.id === item.definition_id ? 'true' : undefined} disabled={busy} onClick={() => {
            if (form?.id !== item.definition_id) leave(() => void choose(item.definition_id));
          }}>
            <strong>{item.label}</strong>
            <span>{item.active_revision_id ? item.latest_stage === 'draft' ? 'Действует · есть черновик' : 'Действует' : 'Черновик'}</span>
          </button>
        </li>)}</ul> : <p className="muted">{professions ? 'Сохранённых направлений пока нет.' : 'Собственных наборов и профилей пока нет.'}</p>}
        {professions ? <div className="catalog-create">
          <h3>Начать со структуры</h3>
          <button type="button" onClick={() => addDirection('it')}>IT-разработчик</button>
          <button type="button" onClick={() => addDirection('teacher')}>Преподаватель</button>
        </div> : <div className="catalog-create">
          <button type="button" onClick={() => leave(() => start(blank('profile'), 'rules'))}>Новый профиль</button>
          <button type="button" onClick={() => leave(() => start(blank('rule_pack'), 'rules'))}>Новый набор правил</button>
        </div>}
        {!form && <button type="button" onClick={() => setTab('imported')}>Перенесённые настройки</button>}
        </div>
      </aside>
      <section className="settings-panel settings-workbench" aria-label="Редактор настроек">
        {!form && error && <ErrorNotice error={error} retry={() => {
          const first = candidates[0]; if (first) void choose(first.definition_id);
        }} />}
        {!form && busy && <p role="status">Открываем редакцию…</p>}
        {!form && !busy && !error && (tab === 'imported' ? <Imported adopted={[]} profession={professions}
          adopt={rule => professions ? (() => {const body = directionTemplate('it'); start({ id: body.structure.definition_id, kind: 'profession', body: { ...body, rules: [{ ...rule, revision_id: id() }] } }, 'rules');})() : adopt(rule)} /> :
          <div className="settings-empty">
            <h2>{professions ? 'Создайте профессиональное направление' : 'Выберите, что нужно настроить'}</h2>
            <p>{professions ? 'Откройте готовую структуру или начните с пустой. Достаточно синтетического примера.' : 'Профиль задаёт плотность подачи. Набор объединяет правила общего реестра или площадки.'}</p>
            {professions ? <ActionButton variant="contained" onClick={() => addDirection('it')}>Открыть IT-структуру</ActionButton>
              : <ActionButton variant="contained" onClick={() => setScreen('effective')}>Проверить действующие правила</ActionButton>}
          </div>)}
        {form && <>
          <div className="settings-editor-header">
            <div><h2>{titleOf(form.body) || `Новое: ${kindNames[form.kind].toLowerCase()}`}</h2>
              <p className="muted">{descriptions[tab] ?? (tab === 'imported' ? 'Настройки, перенесённые из прежнего хранилища.' : 'Термины и варианты написания.')}</p>
            </div>
            <span role="status">
              <StatusBadge tone={dirty ? 'warning' : form.saved?.latest_stage === 'active' ? 'success' : 'default'}>
                {dirty ? 'Есть несохранённые изменения' : form.saved?.latest_stage === 'active' ? 'Действующая редакция' : 'Черновик сохранён'}
              </StatusBadge>
            </span>
          </div>
          <nav className="settings-tabs" aria-label="Разделы редактора">
            {shownTab.map(([key, label]) => <button key={key} type="button" aria-current={tab === key ? 'page' : undefined} onClick={() => setTab(key)}>{label}</button>)}
          </nav>
          <footer className="settings-editor-footer">
            <div className="settings-actions">
              <ActionButton disabled={busy} onClick={validate}>Проверить</ActionButton>
              <ActionButton disabled={busy || !dirty} onClick={() => openCommand({ stage: 'draft' })}>Сохранить черновик</ActionButton>
            </div>
            <ActionButton variant="contained" disabled={busy || (!dirty && form.saved?.latest_stage === 'active')}
              onClick={() => openCommand({ stage: 'active' })}>Утвердить редакцию</ActionButton>
          </footer>
          {error && !command && <ErrorNotice error={error} />}
          {conflict && <div className="settings-message settings-warning" role="status">
            <strong>В хранилище есть новая редакция</strong>
            <p>Ваш ввод сохранён в форме. Последняя запись в хранилище · {conflict.label} ({conflict.latest_revision_id.slice(0, 8)}).</p>
            <div className="settings-actions"><button type="button" onClick={() => leave(() => void choose(conflict.definition_id, tab))}>Загрузить сохранённое</button>
              <button type="button" onClick={copy}>Сохранить копию</button></div>
          </div>}
          {notice && <p className="settings-message settings-success" role="status">{notice}</p>}
          <div className="settings-editor-body" key={form.id}>
            {tab === 'structure' && isProfession(form.body) && <StructureEditor body={form.body} change={update} parents={candidates} saved={Boolean(form.saved)} definitionId={form.id} />}
            {tab === 'dictionary' && isProfession(form.body) && <DictionaryEditor body={form.body} change={update} />}
            {tab === 'examples' && isProfession(form.body) && <ExamplesEditor body={form.body} change={update} />}
            {tab === 'imported' && <Imported profession={professions} adopted={form.body.rules} adopt={adopt} />}
            {tab === 'history' && <SavedHistory form={form} updated={form.saved?.latest_revision_id} open={restore => leave(() => openCommand({ stage: 'active', restore }))} />}
            {tab === 'rules' && <>
              {!isProfession(form.body) && <SettingsMeta body={form.body} saved={Boolean(form.saved)} change={update} />}
              <RulesEditor rules={form.body.rules} change={rules => update({ ...form.body, rules })} />
            </>}
          </div>
        </>}
      </section>
    </div>}
    {pending && <Dialog title="Сохранить изменения?" close={() => setPending(undefined)}>
      <p>В редакторе есть несохранённый ввод.</p>
      <div className="settings-actions">
        <ActionButton variant="contained" onClick={() => { openCommand({ stage: 'draft', after: pending.next }); setPending(undefined); }}>Сохранить и перейти</ActionButton>
        <ActionButton onClick={() => setPending(undefined)}>Остаться</ActionButton>
        <ActionButton onClick={() => { const { next, discard } = pending; setPending(undefined); discard?.(); next(); }}>Уйти без сохранения</ActionButton>
      </div>
    </Dialog>}
    {command && <Dialog title={command.restore ? 'Восстановить редакцию' : command.stage === 'active' ? 'Утвердить редакцию' : 'Сохранить черновик'}
      close={() => { if (!busy) { setCommand(undefined); setError(undefined); } }}>
      <p>{command.restore ? 'Будет создана новая действующая редакция с выбранным содержимым. История сохранится.' :
        command.stage === 'active' ? 'Действующая редакция будет использоваться в будущих операциях.' : 'Черновик появится в истории и останется доступен для редактирования.'}</p>
      <Text label="Причина изменения" area value={reason} change={setReason} />
      {error && <ErrorNotice error={error} />}
      <div className="settings-actions">
        <ActionButton variant="contained" disabled={busy || !reason.trim()} onClick={save}>{command.restore ? 'Восстановить' : command.stage === 'active' ? 'Утвердить' : 'Сохранить'}</ActionButton>
        <ActionButton disabled={busy} onClick={() => { setCommand(undefined); setError(undefined); }}>Отмена</ActionButton>
      </div>
    </Dialog>}
  </div>;
}

function SettingsMeta({ body, saved, change }: { body: Profile | Pack; saved: boolean; change: (body: Settings) => void }) {
  return <div className="settings-grid settings-meta">
    <Text label="Название" value={body.label} change={label => change({ ...body, label })} />
    <Text label="Код" value={body.key} disabled={saved} change={key => change({ ...body, key })} />
    {'preset' in body
      ? <Select label="Плотность подачи" value={body.preset} options={Object.entries(presets)} change={value => change({ ...body, preset: value as Preset })} />
      : <Select label="Область набора" value={body.placement} options={[[ 'general', 'Общий реестр' ], [ 'platform', 'Площадка' ]]} change={value => change({ ...body, placement: value as Pack['placement'] })} />}
  </div>;
}
