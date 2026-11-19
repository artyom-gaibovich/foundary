// npm exec --yes --package=playwright -- node docs/admin-ui-execution/04-check-browser.cjs
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const candidates = (process.env.PATH || '').split(path.delimiter).map(item => path.resolve(item, '../playwright'));
const loader = candidates.find(item => require('node:fs').existsSync(path.join(item, 'package.json')));
const { chromium } = require(loader || 'playwright');

const base = process.env.FOUNDRY_04_URL || 'http://127.0.0.1:11185';
const output = process.env.FOUNDRY_04_OUTPUT || '/private/tmp/foundary-review-04';

async function checkWidth(page) {
  const dimensions = await page.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
  assert.ok(dimensions[0] <= dimensions[1], `Горизонтальная прокрутка: ${dimensions.join('/')}`);
}

function stage(page, name) {
  return page.locator('.operation-stage').filter({ hasText: name });
}

async function action(page, title, reason) {
  const detail = page.locator('.operation-detail');
  await detail.getByRole('button', { name: title, exact: true }).click();
  const form = detail.locator('form');
  await form.getByRole('textbox').fill(reason);
  await form.getByRole('button', { name: title, exact: true }).click();
  await form.waitFor({ state: 'hidden' });
}

async function run() {
  await fs.mkdir(output, { recursive: true });
  const browser = await chromium.launch();
  const errors = [];
  const checks = [];
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 940 } });
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(base + '/operations');
    await page.getByRole('heading', { name: 'Операции', exact: true }).waitFor();
    const list = page.getByRole('navigation', { name: 'Сохранённые операции' });
    const detail = page.locator('.operation-detail');
    const failed = list.getByRole('button', { name: /Проверка длинного содержания/ });
    await failed.click();
    const first = stage(page, 'Проверка длинного содержания');
    await first.locator('summary').first().getByText('Ошибка', { exact: true }).waitFor();
    await first.locator('summary').first().click();
    await first.getByText('Попытка 1', { exact: true }).waitFor();
    await first.getByText('Сохранённый вход', { exact: true }).click();
    await first.locator('pre').waitFor();
    await checkWidth(page);
    await page.screenshot({ path: path.join(output, '04-desktop.png') });
    assert.equal(await detail.getByRole('button', { name: 'Принять результат', exact: true }).count(), 0);
    checks.push('Ошибка этапа, история попытки, длинный вход и доступные действия');

    for (const width of [390, 320]) {
      const mobile = await browser.newPage({ viewport: { width, height: 844 }, isMobile: true, hasTouch: true });
      mobile.on('pageerror', error => errors.push(error.message));
      await mobile.goto(page.url());
      const mobileStage = stage(mobile, 'Проверка длинного содержания');
      await mobileStage.locator('summary').first().click();
      await mobileStage.getByText('Сохранённый вход', { exact: true }).click();
      await mobileStage.locator('pre').waitFor();
      await checkWidth(mobile);
      assert.ok((await mobileStage.locator('summary').first().boundingBox()).height >= 44);
      await mobile.screenshot({ path: path.join(output, `04-mobile-${width}.png`) });
      await mobile.close();
    }
    checks.push('Узкие экраны 390 и 320 px без горизонтальной прокрутки');

    await action(page, 'Повторить этап', 'Проверили причину, повторяем с прежним входом');
    await first.getByText('В очереди', { exact: true }).waitFor();
    assert.equal(await detail.getByRole('button', { name: 'Повторить этап', exact: true }).count(), 0);
    checks.push('Ручной повтор с сохранённым вводом');

    await list.getByRole('button', { name: /Ожидает подтверждения структуры/ }).click();
    await detail.getByRole('button', { name: 'Подтвердить и продолжить', exact: true }).waitFor();
    const waitingUrl = page.url();
    assert.ok(waitingUrl.includes('operation='));
    await page.reload();
    assert.equal(page.url(), waitingUrl);
    await detail.getByRole('button', { name: 'Подтвердить и продолжить', exact: true }).waitFor();
    const waitingStage = stage(page, 'Ожидает подтверждения структуры');
    await waitingStage.locator('summary').first().click();
    await waitingStage.getByText('Сохранённый вход', { exact: true }).click();
    await waitingStage.getByText(/Утверждённый вход/).waitFor();
    await action(page, 'Подтвердить и продолжить', 'Проверили тот же сохранённый вход');
    await waitingStage.getByText('В очереди', { exact: true }).waitFor();
    checks.push('Переоткрытие ожидания по ссылке, сохранённый вход и явное продолжение');

    await list.getByRole('button', { name: /Активный этап для отмены/ }).click();
    const active = stage(page, 'Активный этап для отмены');
    await active.getByText('Арендован', { exact: true }).waitFor();
    await action(page, 'Отменить операцию', 'Останавливаем работающего исполнителя');
    await active.locator('summary').first().getByText('Отменено', { exact: true }).waitFor();
    assert.equal(await detail.getByRole('button', { name: 'Отменить операцию', exact: true }).count(), 0);
    await active.locator('summary').first().click();
    assert.equal(await active.getByText('Сохранённый результат', { exact: true }).count(), 0);
    await active.getByText('Попытка 1', { exact: true }).waitFor();
    checks.push('Подтверждённая отмена работающего исполнителя, позднего результата нет');

    await list.getByRole('button', { name: /Черновик резюме/ }).click();
    await detail.getByText('Посмотреть результат перед решением', { exact: true }).waitFor();
    assert.equal(await detail.getByRole('link', { name: 'Открыть принятую версию' }).count(), 0);
    await action(page, 'Принять результат', 'Сверили сохранённый черновик');
    await detail.getByText('Версия сохранена', { exact: true }).waitFor();
    const link = detail.getByRole('link', { name: 'Открыть принятую версию' });
    assert.match(await link.getAttribute('href'), /^\/\?version=[0-9a-f-]{36}$/);
    await link.click();
    await page.getByRole('heading', { name: 'Принятая версия', exact: true }).waitFor();
    await page.getByText('Сверили сохранённый черновик', { exact: true }).first().waitFor();
    checks.push('Сохранение и просмотр принятой версии после доставки');

    await page.route('**/api/operations?*', route => route.abort(), { times: 1 });
    await page.goto(base + '/operations');
    await page.getByRole('alert').getByRole('button', { name: 'Повторить загрузку', exact: true }).click();
    await page.getByRole('navigation', { name: 'Сохранённые операции' }).waitFor();
    checks.push('Ошибка связи при чтении и повтор загрузки');
    assert.deepEqual(errors, []);
    const report = { checks, viewportWidths: [1440, 390, 320], pageErrors: errors, result: 'passed' };
    await fs.writeFile(path.join(output, '04-browser-results.json'), JSON.stringify(report, null, 2) + '\n');
    console.log(JSON.stringify(report, null, 2));
  } finally {
    await browser.close();
  }
}

run().catch(error => { console.error(error); process.exitCode = 1; });
