import { useEffect, useState, type FormEvent } from 'react';
import { ActionButton, Feedback, FormField, SelectField } from '../ui/controls';
import { post, ResumeRequestError, running, useResource, type Connection, type Direction, type Status } from '../resumes/model';
import { PlanPanel } from './PlanPanel';
import { ResultPanel } from './ResultPanel';
import { ReleasePanel } from '../employer/ReleasePanel';
import { adaptationUrl, dates, operationUrl, policies, profiles, reviewUrl, type Adaptation, type Choices, type Context, type Evidence, type Review } from './model';
import './adaptation.css';

const stages = ['Входы', 'План', 'Выполнение', 'Сравнение', 'Принятие'];
const statuses: Record<string, string> = { queued: 'Запрос в очереди', running: 'Исполнитель готовит резюме',
  failed: 'Исполнитель завершил этап с ошибкой', cancel_requested: 'Останавливаем выполнение', cancelled: 'Операция отменена',
  preparing: 'Подготовка выполнения' };
const audit = (reason: string) => ({ actor: 'local_operator', reason });

function parseList(source: string, name: string) {
  const parts = JSON.parse(source || '[]');
  if (!Array.isArray(parts)) throw new Error(`${name}. Введите список в формате JSON.`);
  return parts;
}

export function AdaptationPage() {
  const query = new URLSearchParams(location.search);
  const preferredDemand = query.get('demand') ?? '';
  const [operationId, setOperationId] = useState(query.get('operation') ?? '');
  const [source, setSource] = useState(query.get('source') ?? '');
  const [demandId, setDemandId] = useState(preferredDemand);
  const [connection, setConnection] = useState('');
  const [profile, setProfile] = useState('balance');
  const [policy, setPolicy] = useState<keyof typeof policies>('honest');
  const [role, setRole] = useState('');
  const [grade, setGrade] = useState('');
  const [specialization, setSpecialization] = useState('');
  const [platform, setPlatform] = useState('');
  const [oneOff, setOneOff] = useState('');
  const [semanticReviews, setSemanticReviews] = useState('');
  const [evidence, setEvidence] = useState<Evidence[]>([]);
  const [changed, setChanged] = useState(false);
  const [pending, setPending] = useState(false);
  const [revision, setRevision] = useState(0);
  const [inputsRevision, setInputsRevision] = useState(0);
  const [error, setError] = useState('');
  const demandQuery = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(preferredDemand)
    ? '?demand_id=' + preferredDemand : '';
  const choices = useResource<Choices>(`${adaptationUrl}/inputs${demandQuery}`, inputsRevision);
  const connectionList = useResource<{ connections: Connection[] }>('/api/connections', inputsRevision);
  const workspaceList = useResource<{ workspaces: Direction[] }>('/api/settings/workspaces', inputsRevision);
  const operation = useResource<Adaptation>(operationId ? operationUrl(operationId) : undefined, revision);
  const op = operation.value?.operation_type === 'reviewed_resume_adaptation' ? operation.value : undefined;
  const stage = op?.stages[0];
  const plan = stage?.input.plan;
  const report = useResource<Review | null>(stage?.result && op ? reviewUrl(op.operation_id) : undefined, revision);
  const context = useResource<Context>(op ? `/api/runs/snapshots/${op.snapshot_id}` : undefined, 0);
  const demand = choices.value?.demand.find(item => item.snapshot_id === demandId);
  const readError = choices.error || connectionList.error || workspaceList.error || operation.error || report.error || context.error;
  const polling = Boolean(op && (running(op.status) || ['pending', 'retrying'].includes(op.acceptance?.status ?? '')));
  const refresh = () => setRevision(value => value + 1);
  useEffect(() => {
    if (!polling) return;
    const timer = window.setInterval(() => setRevision(value => value + 1), 1600);
    return () => window.clearInterval(timer);
  }, [polling]);

  function open(next: Adaptation) {
    setOperationId(next.operation_id);
    setChanged(false);
    const url = new URL(location.href);
    url.searchParams.set('operation', next.operation_id);
    history.replaceState(null, '', url);
    refresh();
  }
  async function action(callback: () => Promise<unknown>) {
    setPending(true);
    setError('');
    try { await callback(); }
    catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Повторите действие.');
      if (failure instanceof ResumeRequestError && failure.code === 'PLAN_STALE') {
        setChanged(true);
        setInputsRevision(value => value + 1);
      }
      refresh();
    }
    finally { setPending(false); }
  }
  function prepare(event?: FormEvent, newEvidence = evidence) {
    event?.preventDefault();
    if (!source || !demand || !connection) return;
    void action(async () => {
      const preset = Object.hasOwn(profiles, profile);
      const prepared = await post<Adaptation>(`${adaptationUrl}/plans`, {
        source_version_id: source, demand_snapshot_id: demandId, connection_id: connection,
        profile: preset ? profile : 'balance', profile_id: preset ? null : profile,
        policy: demand.mode === 'point' ? policy : null, role: role.trim() || null, grade: grade.trim() || null,
        specialization: specialization.trim() || null, platform: platform.trim() || null,
        one_off: parseList(oneOff, 'Разовые правила'), semantic_reviews: parseList(semanticReviews, 'Решения о совместимости'),
        evidence: newEvidence,
      });
      setEvidence(newEvidence);
      open(prepared);
    });
  }
  function decide(kind: 'approve' | 'accept') {
    if (!op?.decision_target || !plan) return;
    const reason = kind === 'approve' ? 'Подтверждён план адаптации' : 'Принят проверенный результат адаптации';
    const request = { ...op.decision_target, ...audit(reason), action: kind, decision_id: crypto.randomUUID(),
      selection: kind === 'approve' ? { plan_id: plan.plan_id, approval_hash: plan.approval_hash } : {} };
    void action(async () => { await post(operationUrl(op.operation_id) + '/decisions', request); refresh(); });
  }
  function submitReview(status: Status, reason: string) {
    if (!op || !report.value) return;
    const request = { status, reason, expected_revision: op.revision, result_id: report.value.result_id };
    void action(async () => { await post(reviewUrl(op.operation_id), request); refresh(); });
  }
  function createOperation(path: string, args: object) {
    if (!op) return;
    void action(async () => open(await post<Adaptation>(`${adaptationUrl}/${op.operation_id}/${path}`, { expected_revision: op.revision, ...args })));
  }

  const readyToAccept = op?.actions.includes('accept') && report.value && report.value.body.status !== 'fail'
    && report.value.human?.status !== 'fail' && (report.value.human || Object.keys(report.value.body.human_rules).length === 0);
  const activeStep = op?.acceptance?.status === 'delivered' ? 4 : stage?.result ? 3 : polling || op?.status === 'failed' ? 2 : plan ? 1 : 0;
  const update = (setter: (value: string) => void, value: string, resetEvidence = false) => {
    setter(value); setChanged(true); setError('');
    if (resetEvidence) setEvidence([]);
  };

  return <div className="adaptation-page">
    <div className="heading"><div><h1>Адаптация резюме</h1><p>Проверьте основания для изменений, подтвердите план и примите результат после сравнения.</p></div></div>
    <ol className="adapt-steps" aria-label="Этапы адаптации">{stages.map((item, index) => <li key={item}
      aria-current={index === activeStep ? 'step' : undefined} data-complete={index < activeStep}>{item}</li>)}</ol>
    {readError && <Feedback error retry={() => { refresh(); setInputsRevision(value => value + 1); }}>{readError}</Feedback>}
    {error && <Feedback error>{error}</Feedback>}
    <details className="adapt-inputs" open={!plan || changed ? true : undefined}>
      <summary>Входы адаптации</summary>
      <form onSubmit={prepare}>
        {(choices.loading || connectionList.loading) && <p role="status">Загружаем сохранённые входы…</p>}
        {choices.value && !choices.value.sources.length && <div className="notice">
          <p>Для адаптации нужен исходник, принятый после входной проверки.</p>
          <a href="/?view=review">Подготовить исходную версию</a>
        </div>}
        {choices.value && !choices.value.demand.length && <p>Зафиксируйте <a href="/demand">выборку вакансий или точечный спрос</a>.</p>}
        {connectionList.value && !connectionList.value.connections.length && <p>Добавьте <a href="/connections">подключение исполнителя</a>.</p>}
        <div className="adapt-fields">
          <SelectField label="Исходное резюме" required value={source} onChange={event => update(setSource, event.target.value, true)}>
            <option value="">Выберите принятую версию</option>
            {choices.value?.sources.map(item => <option key={item.version_id} value={item.version_id}>
              {item.label ?? 'Кандидат'} · {item.profession} · {dates(item.accepted_at)}{item.gate === 'weak' ? ' · Есть ограничения' : ''}
            </option>)}
          </SelectField>
          <SelectField label="Снимок спроса" required value={demandId} onChange={event => update(setDemandId, event.target.value, true)}>
            <option value="">Выберите снимок спроса</option>
            {choices.value?.demand.map(item => <option key={item.snapshot_id} value={item.snapshot_id}>
              {item.mode === 'niche' ? 'Ниша' : 'Одна вакансия'} · {item.label ?? dates(item.created_at)} · ред. {item.revision}
            </option>)}
          </SelectField>
          <SelectField label="Исполнитель" required value={connection} onChange={event => update(setConnection, event.target.value)}>
            <option value="">Выберите подключение</option>
            {connectionList.value?.connections.map(item => <option key={item.connection_id} value={item.connection_id}>{item.name} · {item.model}</option>)}
          </SelectField>
          <SelectField label="Профиль подачи" value={profile} onChange={event => update(setProfile, event.target.value)}>
            {Object.entries(profiles).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
            {workspaceList.value?.workspaces.filter(item => item.kind === 'profile' && item.active_revision_id).map(item =>
              <option key={item.definition_id} value={item.definition_id}>{item.active_label ?? item.label}</option>)}
          </SelectField>
          {demand?.mode === 'point' && <SelectField label="Политика дополнений" value={policy}
            onChange={event => update(value => setPolicy(value as keyof typeof policies), event.target.value)}>
            {Object.entries(policies).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
          </SelectField>}
          <FormField label="Целевая роль" value={role} slotProps={{ htmlInput: { maxLength: 200 } }}
            onChange={event => update(setRole, event.target.value)} />
        </div>
        <details className="adapt-fold"><summary>Контекст и разовые правила</summary>
          <div className="adapt-fields">
            <FormField label="Грейд" value={grade} slotProps={{ htmlInput: { maxLength: 200 } }} onChange={event => update(setGrade, event.target.value)} />
            <FormField label="Специализация" value={specialization} slotProps={{ htmlInput: { maxLength: 200 } }}
              onChange={event => update(setSpecialization, event.target.value)} />
            <FormField label="Площадка" value={platform} slotProps={{ htmlInput: { maxLength: 200 } }}
              onChange={event => update(setPlatform, event.target.value)} />
          </div>
          <FormField fullWidth multiline label="Разовые правила в JSON" value={oneOff} minRows={3}
            onChange={event => update(setOneOff, event.target.value)} />
          <FormField fullWidth multiline label="Решения о совместимости правил в JSON" value={semanticReviews} minRows={3}
            onChange={event => update(setSemanticReviews, event.target.value)} />
        </details>
        <ActionButton type="submit" variant="contained" disabled={pending || !source || !demand || !connection}>Подготовить план</ActionButton>
      </form>
    </details>
    {plan && op && <div className="adapt-workspace">
      <div className="adapt-workspace-main">
        {report.value && <ResultPanel key={report.value.result_id} operation={op} review={report.value} context={context.value} pending={pending}
          submitReview={submitReview} refine={value => createOperation('refinements', value)} />}
        {op.acceptance?.status === 'delivered' && op.acceptance.version_id && context.value &&
          <ReleasePanel key={op.acceptance.version_id} versionId={op.acceptance.version_id}
            preferredDemand={context.value.snapshot.body.demand.snapshot_id} preferredConnection={context.value.snapshot.body.executor?.connection_id} />}
        <PlanPanel plan={plan} pending={pending} evidence={source && demand && connection && !changed && !plan.refinement && !stage?.result
          ? item => prepare(undefined, [...evidence.filter(entry => entry.term !== item.term), item]) : undefined} />
      </div>
      <aside className="adapt-action" aria-label="Действия с операцией">
        <h2>Текущий этап</h2><p className="muted">{op.model} · {plan.mode === 'niche' ? 'Нишевая адаптация' : 'Одна вакансия'}</p>
        {context.value?.snapshot.body.adaptation.target.role && <p>{context.value.snapshot.body.adaptation.target.role}</p>}
        {op.actions.includes('approve') && <><p role="status">{changed ? 'Входы изменились. Подготовьте новый план.' : 'Ожидает подтверждения плана'}</p>
          <ActionButton variant="contained" disabled={pending || changed} onClick={() => decide('approve')}>Подтвердить и запустить</ActionButton></>}
        {statuses[op.status] && <p role="status">{statuses[op.status]}</p>}
        {stage?.error_message && <p role="alert" className="error">{stage.error_message}</p>}
        {op.actions.includes('accept') && <ActionButton variant="contained" disabled={pending || !readyToAccept} onClick={() => decide('accept')}>Принять версию</ActionButton>}
        {op.actions.includes('accept') && report.value?.body.status !== 'fail' && !report.value?.human && report.value &&
          Object.keys(report.value.body.human_rules).length > 0 && <a href="#adapt-human-review">К ручной проверке</a>}
        {op.acceptance && <p role="status">{op.acceptance.status === 'delivered' ? 'Версия принята и сохранена.' : op.acceptance.error_message ?? 'Сохраняем принятую версию…'}</p>}
        {op.acceptance?.version_id && <a href={'/?version=' + op.acceptance.version_id}>Открыть принятую версию</a>}
        {op.actions.includes('retry') && <button disabled={pending} onClick={() => void action(async () => {
          await post(operationUrl(op.operation_id) + '/retry', audit('Повтор выполнения')); refresh();
        })}>Повторить этап</button>}
        {op.actions.includes('cancel') && <button disabled={pending} onClick={() => void action(async () => {
          await post(operationUrl(op.operation_id) + '/cancel', audit('Отмена оператором')); refresh();
        })}>Отменить операцию</button>}
        {(stage?.result || op.status === 'failed') && <button disabled={pending} onClick={() => createOperation('regenerations', { reason: 'Полная регенерация по запросу оператора' })}>Подготовить полную регенерацию</button>}
        <a href={'/?version=' + plan.base_version_id}>Открыть исходную версию</a>
        {context.value && <a href={'/demand?snapshot=' + context.value.snapshot.body.demand.snapshot_id}>Открыть снимок спроса</a>}
        <a href="/operations">Журнал операций</a>
      </aside>
    </div>}
  </div>;
}
