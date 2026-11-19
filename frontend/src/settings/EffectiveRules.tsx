import { useState } from 'react';
import { Dialog, ErrorNotice, Select, Text, separated } from './controls';
import { RuleFields, cleanRule } from './RuleEditor';
import { api, dimensions, id, methods, newRule, policies, presets, type Dimension, type Policy, type Preset, type Rule, type Summary, type Workspace } from './model';

type Source = { rule: Rule; source: string; layer: string; source_revision_id: string | null };
type Conflict = { code: string; status: 'blocked' | 'unreviewed'; reason: string; rules: Source[] };
type Review = { revision_ids: string[]; reason: string };
type Resolution = {
  can_start: boolean; max_skills: number; effective_rules: Source[]; excluded: (Source & { reason: string; dimensions: Dimension[] })[];
  overrides: { from: Source; to: Source; reason: string }[]; conflicts: Conflict[]; omitted_conflicts?: number;
  policy_exceptions: { rule_id: string; inject: string[]; reason: string }[]; candidates: string[]; inject: string[];
};
const labels: Record<string, string> = { inactive: 'Правило отключено', out_of_scope: 'Другая область', needs_context: 'Не хватает контекста' };
const sourceLabels: Record<string, string> = {
  system: 'Инвариант', general: 'Общий реестр', parent: 'Родительское направление', profession: 'Направление',
  platform: 'Площадка', profile: 'Профиль подачи', one_off: 'Разовая правка',
};
const builtInProfiles = Object.entries(presets).map(([key, label]) => [key, label] as const);

function RuleSource({ entry }: { entry: Source }) {
  const { rule, source, layer, source_revision_id } = entry;
  return <details className="editor-details effective-card">
    <summary><strong>{rule.rule_id}</strong> <small>{sourceLabels[layer]} · {source}</small></summary>
    <p>{rule.statement}</p><p className="muted">{rule.purpose}</p>
    <dl className="settings-facts">
      <div><dt>Критичность</dt><dd>{rule.severity === 'required' ? 'Обязательное' : 'Рекомендация'}</dd></div>
      <div><dt>Способ проверки</dt><dd>{methods[rule.check_method]}</dd></div>
      <div><dt>Происхождение</dt><dd>{rule.provenance}</dd></div>
      <div><dt>Редакция правила</dt><dd>{rule.revision_id}</dd></div>
      {source_revision_id && <div><dt>Редакция источника</dt><dd>{source_revision_id}</dd></div>}
      {Object.entries(rule.scope).map(([key, values]) => <div key={key}><dt>{dimensions[key as Dimension]}</dt><dd>{values.join(', ')}</dd></div>)}
    </dl>
    {rule.examples.length > 0 && <ul>{rule.examples.map(example => <li key={example}>{example}</li>)}</ul>}
  </details>;
}

export function EffectiveRules({ catalog, changed }: { catalog: Summary[]; changed: () => void }) {
  const directions = catalog.filter(item => item.kind === 'profession' && item.active_revision_id);
  const profiles = catalog.filter(item => item.kind === 'profile' && item.active_revision_id);
  const [direction, setDirection] = useState('');
  const [presentation, setPresentation] = useState<string>('balance');
  const [mode, setMode] = useState('niche');
  const [policy, setPolicy] = useState<Policy>('honest');
  const [custom, setCustom] = useState<Partial<Record<Dimension, string>>>({});
  const [gap, setGap] = useState('');
  const [operationId, setOperationId] = useState(id);
  const [oneOff, setOneOff] = useState<Rule>();
  const [result, setResult] = useState<Resolution>();
  const [reviews, setReviews] = useState<Review[]>([]);
  const [review, setReview] = useState<Conflict>();
  const [reviewReason, setReviewReason] = useState('');
  const [temporarySource, setTemporarySource] = useState('');
  const [reuse, setReuse] = useState(false);
  const [target, setTarget] = useState('');
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error>();
  const [notice, setNotice] = useState('');

  const selectedDirection = directions.find(item => item.definition_id === direction) ?? directions[0];
  const selectedProfile = profiles.find(item => item.definition_id === presentation);
  const recipients = catalog.filter(item => ['profession', 'profile'].includes(item.kind));
  const inputChanged = () => { setResult(undefined); setError(undefined); setNotice(''); };

  async function calculate(decisions = reviews) {
    setBusy(true); setError(undefined);
    try {
      const context = { ...Object.fromEntries(Object.entries(custom).filter(([key, value]) => value.trim() && (key !== 'profession' || !selectedDirection))), mode };
      setResult(await api<Resolution>('/resolve', { method: 'POST', body: {
        profession_id: selectedDirection?.definition_id ?? null, profile_id: selectedProfile?.definition_id ?? null,
        profile: selectedProfile ? 'balance' : presentation as Preset, context,
        policy: mode === 'point' ? policy : null, gap: mode === 'point' ? separated(gap) : [],
        operation_id: operationId, one_off: oneOff ? [cleanRule(oneOff)] : [], semantic_reviews: decisions,
      } }));
    } catch (problem) {
      setError(problem as Error); setResult(undefined);
    } finally { setBusy(false); }
  }

  async function saveForReuse() {
    const recipient = recipients.find(item => item.definition_id === target);
    if (!recipient || !oneOff) return;
    setBusy(true); setError(undefined);
    try {
      const stored = await api<Workspace>(`/workspaces/${target}/reuse-rule`, { method: 'POST', body: {
        rule: cleanRule(oneOff), expected_revision_id: recipient.latest_revision_id, operation_id: operationId, actor: 'Оператор', reason,
      } });
      setReuse(false); setNotice(`Правка сохранена в черновик «${stored.label}». Утвердите редакцию для будущих адаптаций.`);
      changed();
    } catch (problem) { setError(problem as Error); } finally { setBusy(false); }
  }

  return <div className="effective-layout">
    <section className="settings-panel settings-scope" aria-label="Контекст расчёта">
      <h2>Контекст</h2>
      <Select label="Направление" value={selectedDirection?.definition_id ?? ''}
        options={directions.length ? directions.map(item => [item.definition_id, item.active_label ?? item.label]) : [['', 'Нет утверждённых направлений']]}
        change={value => { setDirection(value); inputChanged(); }} />
      {!selectedDirection && <Text label="Код направления для проверки общих правил" value={custom.profession ?? ''} placeholder="Например, it"
        change={value => { setCustom({ ...custom, profession: value }); inputChanged(); }} />}
      <Select label="Режим адаптации" value={mode} options={[[ 'niche', 'По нише' ], [ 'point', 'Под одну вакансию' ]]}
        change={value => { setMode(value); inputChanged(); }} />
      <Select label="Профиль подачи" value={presentation} options={[...builtInProfiles, ...profiles.map(item => [item.definition_id, item.active_label ?? item.label] as const)]}
        change={value => { setPresentation(value); inputChanged(); }} />
      {mode === 'point' && <>
        <Select label="Политика дополнений" value={policy} options={Object.entries(policies)}
          change={value => { setPolicy(value as Policy); inputChanged(); }} />
        <Text label="Неподтверждённые требования" value={gap} change={value => { setGap(value); inputChanged(); }}
          hint="Перечислите требования через запятую." placeholder="Например, Docker" />
      </>}
      <details className="editor-details">
        <summary>Уточнить применимость</summary>
        <div className="settings-grid">
          {Object.entries(dimensions).filter(([key]) => !['mode', 'profession'].includes(key)).map(([key, label]) =>
            <Text key={key} label={label} value={custom[key as Dimension] ?? ''}
              change={value => { setCustom({ ...custom, [key]: value }); inputChanged(); }} />)}
        </div>
      </details>
      <button type="button" className="settings-primary" disabled={busy} onClick={() => calculate()}>{busy ? 'Проверяем…' : 'Рассчитать правила'}</button>
    </section>
    <div className="effective-content">
      <section className="settings-panel" aria-label="Результат расчёта">
        <h2>Действующие правила</h2>
        {error && !reuse && <ErrorNotice error={error} retry={() => calculate()} />}
        {notice && <p role="status" className="settings-message settings-success">{notice}</p>}
        {!result && !error && <p className="muted">Выберите контекст, чтобы увидеть действующие правила, их источники и причины исключений.</p>}
        {result && <>
          <div className={`settings-message ${result.can_start ? 'settings-success' : 'settings-warning'}`} role="status">
            <strong>{result.can_start ? 'Обязательные условия выполнены' : 'Запуск заблокирован'}</strong>
            <p>{result.effective_rules.length} действующих правил · до {result.max_skills} профессиональных навыков</p>
          </div>
          {result.conflicts.length > 0 && <section className="effective-block">
            <h3>Что блокирует запуск</h3>
            {result.conflicts.map((item, index) => <div key={index} className="effective-conflict">
              <strong>{item.status === 'unreviewed' ? 'Нужна смысловая проверка' : 'Конфликт правил'}</strong>
              <p>{item.reason}</p>
              {item.rules.map((entry, entryIndex) => <RuleSource key={entryIndex} entry={entry} />)}
              {item.status === 'unreviewed' && <button type="button" onClick={() => { setReview(item); setReviewReason(''); }}>Подтвердить совместимость</button>}
            </div>)}
            {Boolean(result.omitted_conflicts) && <p>Есть ещё {result.omitted_conflicts} конфликтов. Уточните контекст и повторите расчёт.</p>}
          </section>}
          {result.policy_exceptions.map(exception => <div className="settings-message" key={exception.rule_id}>
            <strong>Дополнение разрешено политикой</strong><p>{exception.inject.join(', ')}. {exception.reason}</p>
          </div>)}
          {result.candidates.length > 0 && <div className="settings-message"><strong>Вопросы к кандидату</strong><p>{result.candidates.join(', ')}. До подтверждения сведения не добавляются в текст.</p></div>}
          {result.effective_rules.map(entry => <RuleSource key={entry.rule.revision_id} entry={entry} />)}
          {!!result.overrides.length && <section className="effective-block">
            <h3>Переопределения</h3>
            <ol>{result.overrides.map((item, index) => <li key={index}><strong>{item.from.rule.rule_id}</strong><p>{item.from.source} → {item.to.source}. {item.reason}</p></li>)}</ol>
          </section>}
          {!!result.excluded.length && <details className="editor-details effective-block">
            <summary>Исключённые правила · {result.excluded.length}</summary>
            <ul>{result.excluded.map((entry, index) => <li key={index}>{entry.rule.rule_id} · {entry.source}. {labels[entry.reason]}
              {entry.dimensions.length > 0 && ` (${entry.dimensions.map(key => dimensions[key]).join(', ')})`}</li>)}</ul>
          </details>}
        </>}
      </section>
      <section className="settings-panel">
        <div className="settings-section-heading"><h2>Разовая правка</h2>
          {oneOff && <button type="button" onClick={() => { setOneOff(undefined); setOperationId(id()); setReviews([]); inputChanged(); }}>Новая операция</button>}
        </div>
        <p className="muted">Правка действует только в текущем расчёте. Сохранение в направление или профиль выполняется отдельно.</p>
        {!oneOff && <>
          {result && <Select label="Исходное правило" value={temporarySource} options={[[ '', 'Новая инструкция' ], ...result.effective_rules
            .filter(({ rule }) => rule.override_policy !== 'locked').map(({ rule, source }) => [rule.revision_id, `${rule.rule_id} · ${source}`] as const)]}
            change={setTemporarySource} />}
          <button type="button" onClick={() => {
            const original = result?.effective_rules.find(entry => entry.rule.revision_id === temporarySource)?.rule;
            setOneOff(original ? { ...original, revision_id: id(), overrides_revision_id: original.revision_id, provenance: 'Разовая правка оператора' } : newRule());
            inputChanged();
          }}>Добавить разовую правку</button>
        </>}
        {oneOff && <>
          <RuleFields rule={oneOff} change={rule => { setOneOff(rule); inputChanged(); }} />
          <div className="settings-actions">
            <button type="button" className="settings-primary" disabled={busy} onClick={() => calculate()}>Рассчитать с правкой</button>
            <button type="button" disabled={!result?.can_start || busy || !recipients.length}
              onClick={() => { setTarget(recipients[0].definition_id); setReason(''); setReuse(true); }}>Сохранить для повторного использования</button>
          </div>
        </>}
      </section>
    </div>
    {review && <Dialog title="Подтверждение совместимости" close={() => setReview(undefined)}>
      <p>{review.rules.map(entry => entry.rule.rule_id).join(' и ')}</p>
      <Text label="Почему инструкции совместимы" area value={reviewReason} change={setReviewReason} />
      <div className="settings-actions"><button className="settings-primary" type="button" disabled={!reviewReason.trim()} onClick={() => {
        const decisions = [...reviews, { revision_ids: review.rules.map(entry => entry.rule.revision_id), reason: reviewReason }];
        setReviews(decisions); setReview(undefined); calculate(decisions);
      }}>Подтвердить для этой операции</button><button type="button" onClick={() => setReview(undefined)}>Отмена</button></div>
    </Dialog>}
    {reuse && <Dialog title="Сохранить для повторного использования" close={() => !busy && setReuse(false)}>
      <p>Будет создана редакция черновика. Действующие настройки изменятся после утверждения.</p>
      <Select label="Куда сохранить" value={target} options={recipients.map(item => [item.definition_id, item.label])}
        change={setTarget} />
      <Text label="Причина изменения" area value={reason} change={setReason} />
      {error && <ErrorNotice error={error} />}
      <div className="settings-actions"><button type="button" className="settings-primary" disabled={!reason.trim() || busy} onClick={saveForReuse}>Сохранить в черновик</button>
        <button type="button" disabled={busy} onClick={() => setReuse(false)}>Отмена</button></div>
    </Dialog>}
  </div>;
}
