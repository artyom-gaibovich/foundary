// npm exec --yes --package=playwright -- node docs/admin-ui-execution/03-check-browser.cjs
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const locations = (process.env.PATH || '').split(path.delimiter).map(item => path.resolve(item, '../playwright'));
const locator = locations.find(item => require('node:fs').existsSync(path.join(item, 'package.json')));
const { chromium } = require(locator || 'playwright');

const base = process.env.FOUNDRY_03_URL || 'http://127.0.0.1:11184';
const output = process.env.FOUNDRY_03_OUTPUT || '/private/tmp/foundary-review-03';

async function read(page, url) {
  const response = await page.request.get(base + url);
  assert.ok(response.ok(), `${url} · ${response.status()}`);
  return response.json();
}

async function save(page, button, reason, confirmation) {
  await page.getByRole('button', { name: button, exact: true }).click();
  const modal = page.getByRole('dialog');
  await modal.getByLabel('Причина изменения').fill(reason);
  await modal.getByRole('button', { name: confirmation, exact: true }).click();
  await modal.waitFor({ state: 'hidden' });
}

async function noOverflow(page) {
  const dimensions = await page.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
  assert.ok(dimensions[0] <= dimensions[1], `Горизонтальная прокрутка: ${dimensions.join('/')}`);
}

async function run() {
  await fs.mkdir(output, { recursive: true });
  const browser = await chromium.launch();
  const errors = [];
  const checks = [];
  const desktop = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  function observe(page) { page.on('pageerror', error => errors.push(error.message)); }
  try {
    const first = await desktop.newPage();
    observe(first);
    await first.goto(base + '/settings/professions');
    await first.getByRole('heading', { name: 'Создайте профессиональное направление' }).waitFor();
    await first.screenshot({ path: path.join(output, '03-empty.png') });
    checks.push('Пустые настройки');
    await first.getByRole('button', { name: 'Преподаватель', exact: true }).click();
    const approve = first.getByRole('button', { name: 'Утвердить редакцию', exact: true });
    const box = await approve.boundingBox();
    assert.ok(box && box.y + box.height < 1000);
    await first.getByRole('button', { name: 'Словарь', exact: true }).click();
    await first.getByRole('button', { name: 'Добавить термин' }).click();
    await first.getByLabel('Термин', { exact: true }).fill('Алгоритмы');
    await first.getByLabel('Варианты через запятую').fill('Алгоритмика, проектирование алгоритмов');
    await first.getByRole('button', { name: 'Примеры', exact: true }).click();
    await first.getByRole('article', { name: 'Предпросмотр резюме' }).getByRole('heading', { name: 'Преподавание' }).waitFor();
    await first.screenshot({ path: path.join(output, '03-teacher.png'), fullPage: true });
    await first.getByRole('button', { name: 'Структура', exact: true }).click();
    await first.screenshot({ path: path.join(output, '03-desktop.png') });
    await first.getByLabel('Название направления').fill('');
    await first.getByRole('button', { name: 'Проверить', exact: true }).click();
    await first.getByRole('alert').waitFor();
    await first.screenshot({ path: path.join(output, '03-error.png') });
    await first.getByLabel('Название направления').fill('Преподаватель');
    await first.getByRole('button', { name: 'Проверить', exact: true }).click();
    await first.getByText('Проверка пройдена.', { exact: false }).waitFor();
    checks.push('Редактор структуры, словарь, ясная ошибка, предпросмотр преподавателя');

    await first.getByRole('navigation', { name: 'Основная навигация' }).getByRole('button', { name: 'Правила и профили' }).click();
    await first.getByRole('dialog', { name: 'Сохранить изменения?' }).getByRole('button', { name: 'Остаться', exact: true }).click();
    assert.equal(await first.getByLabel('Название направления').inputValue(), 'Преподаватель');
    checks.push('Защита несохранённого ввода');

    await save(first, 'Сохранить черновик', 'Синтетический черновик', 'Сохранить');
    const catalog = await read(first, '/api/settings/workspaces');
    const direction = catalog.workspaces.find(item => item.key === 'teacher');
    assert.equal(direction.latest_stage, 'draft');
    assert.equal(direction.active_revision_id, null);
    const second = await desktop.newPage();
    observe(second);
    await second.goto(base + '/settings/professions');
    await second.getByLabel('Название направления').fill('Преподаватель — второй редактор');
    await first.getByLabel('Название направления').fill('Преподаватель — первый редактор');
    await first.getByRole('button', { name: 'Поднять раздел «Преподавание»' }).click();
    await save(first, 'Утвердить редакцию', 'Утверждение в первом редакторе', 'Утвердить');
    await save(second, 'Сохранить черновик', 'Попытка сохранения устаревшего черновика', 'Сохранить');
    await second.getByText('В хранилище есть новая редакция').waitFor();
    assert.equal(await second.getByLabel('Название направления').inputValue(), 'Преподаватель — второй редактор');
    await second.screenshot({ path: path.join(output, '03-conflict.png') });
    const active = await read(first, `/api/settings/workspaces/${direction.definition_id}`);
    assert.equal(active.label, 'Преподаватель — первый редактор');
    assert.equal(active.active.body.structure.sections[0].key, 'courses');
    await first.getByRole('button', { name: 'История', exact: true }).click();
    await first.getByRole('button', { name: 'Восстановить как новую редакцию' }).click();
    const restore = first.getByRole('dialog', { name: 'Восстановить редакцию' });
    await restore.getByLabel('Причина изменения').fill('Синтетическое восстановление');
    await restore.getByRole('button', { name: 'Восстановить', exact: true }).click();
    await first.getByText('Содержимое восстановлено как новая редакция.').waitFor();
    const history = await read(first, `/api/settings/workspaces/${direction.definition_id}/history`);
    assert.equal(history.revisions.length, 3);
    assert.equal(history.revisions[0].restored_from, history.revisions[2].revision_id);
    assert.equal(history.revisions[1].body.structure.label, 'Преподаватель — первый редактор');
    assert.equal(history.revisions[0].body.dictionary[0].term, 'Алгоритмы');
    await first.screenshot({ path: path.join(output, '03-history.png'), fullPage: true });
    checks.push('Сохранение черновика, утверждение, stale-конфликт двух вкладок, неизменяемая история и восстановление');

    await first.getByRole('button', { name: 'IT-разработчик', exact: true }).click();
    await first.getByRole('button', { name: 'Примеры', exact: true }).click();
    await first.getByRole('article', { name: 'Предпросмотр резюме' }).getByText('Устранил повторную обработку запроса', { exact: false }).waitFor();
    await first.getByRole('button', { name: 'Проверить', exact: true }).click();
    await first.getByText('Проверка пройдена.', { exact: false }).waitFor();
    await first.screenshot({ path: path.join(output, '03-it.png'), fullPage: true });
    checks.push('Предпросмотр и проверка синтетической IT-структуры');

    await first.getByRole('navigation', { name: 'Основная навигация' }).getByRole('button', { name: 'Правила и профили' }).click();
    await first.getByRole('dialog').getByRole('button', { name: 'Уйти без сохранения' }).click();
    await first.getByRole('button', { name: 'Эффективные правила', exact: true }).click();
    await first.getByLabel('Режим адаптации').selectOption('point');
    await first.getByLabel('Политика дополнений').selectOption('overreach');
    await first.getByLabel('Неподтверждённые требования').fill('Docker');
    await first.getByLabel('Профиль подачи').selectOption('techie');
    await first.getByRole('button', { name: 'Рассчитать правила' }).click();
    await first.getByText('Дополнение разрешено политикой').waitFor();
    await first.getByText('до 20 профессиональных навыков', { exact: false }).waitFor();
    await first.getByLabel('Исходное правило').selectOption('profile:techie:cap:1');
    await first.getByRole('button', { name: 'Добавить разовую правку' }).click();
    await first.getByLabel('Максимум навыков').fill('24');
    await first.getByRole('button', { name: 'Рассчитать с правкой' }).click();
    await first.getByText('Запуск заблокирован', { exact: true }).waitFor();
    await first.screenshot({ path: path.join(output, '03-rules.png'), fullPage: true });
    await first.getByLabel('Максимум навыков').fill('12');
    await first.getByRole('button', { name: 'Рассчитать с правкой' }).click();
    await first.getByText('до 12 профессиональных навыков', { exact: false }).waitFor();
    await first.getByRole('button', { name: 'Новая операция' }).click();
    await first.getByRole('button', { name: 'Рассчитать правила' }).click();
    await first.getByText('до 20 профессиональных навыков', { exact: false }).waitFor();
    checks.push('Контекст, независимая политика, происхождение переопределения, блокировка и разовая правка');

    for (const width of [390, 320]) {
      const mobile = await browser.newPage({ viewport: { width, height: 844 }, isMobile: true, deviceScaleFactor: 1 });
      observe(mobile);
      await mobile.goto(base + '/settings/professions');
      await mobile.getByLabel('Название направления').waitFor();
      assert.equal(await mobile.getByRole('button', { name: 'Выбрать направление' }).getAttribute('aria-expanded'), 'false');
      await noOverflow(mobile);
      await mobile.getByRole('button', { name: 'Примеры', exact: true }).click();
      await mobile.getByRole('article', { name: 'Предпросмотр резюме' }).waitFor();
      await noOverflow(mobile);
      await mobile.screenshot({ path: path.join(output, `03-mobile-${width}.png`) });
      await mobile.close();
    }
    checks.push('Узкий экран 390 и 320 CSS px');
    assert.deepEqual(errors, []);
    const result = { result: 'PASS', checks, page_errors: errors.length, desktop: [1440, 1000], mobile: [390, 320] };
    await fs.writeFile(path.join(output, '03-browser-results.json'), JSON.stringify(result, null, 2) + '\n');
    console.log(JSON.stringify(result));
    await second.close();
  } finally {
    await browser.close();
  }
}

run().catch(error => { console.error(error); process.exitCode = 1; });
