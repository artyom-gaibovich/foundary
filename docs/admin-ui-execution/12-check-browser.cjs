const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const locations = (process.env.PATH || '').split(path.delimiter).map(item => path.resolve(item, '../playwright'));
const loader = locations.find(item => require('node:fs').existsSync(path.join(item, 'package.json')));
const { chromium } = require(loader || 'playwright');

const base = process.env.FOUNDARY_BROWSER_URL;
const output = process.env.FOUNDARY_BROWSER_OUTPUT;

async function checkExport(page, fixture) {
  await page.goto(`${base}/?version=${fixture.export_version}`);
  const panel = page.locator('.export-panel');
  await panel.locator('summary').click();
  const preview = panel.getByRole('region', { name: 'Предпросмотр содержания' });
  await preview.waitFor();
  assert.ok((await preview.innerText()).includes('Конец раздела.'));
  await preview.getByRole('heading', { name: 'Курсы' }).waitFor();
  const layout = await panel.getByRole('link', { name: 'Открыть макет PDF' }).getAttribute('href');
  const pdf = await page.request.get(base + layout);
  assert.equal(pdf.status(), 200);
  assert.equal(pdf.headers()['content-disposition'], 'inline');

  for (const [format, extension, title] of [['markdown', 'md', 'Markdown'], ['pdf', 'pdf', 'PDF'], ['docx', 'docx', 'DOCX']]) {
    await panel.getByLabel('Формат').selectOption(format);
    await panel.getByRole('button', { name: 'Подготовить файл' }).click();
    const link = panel.getByRole('status').getByRole('link', { name: `Скачать ${title}` });
    const [download] = await Promise.all([page.waitForEvent('download'), link.click()]);
    assert.equal(download.suggestedFilename(), `resume-${fixture.export_version}.${extension}`);
    await download.saveAs(path.join(output, `sample.${extension}`));
  }
  await page.screenshot({ path: path.join(output, 'export-desktop.png') });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.reload();
  await panel.locator('summary').click();
  await panel.getByRole('heading', { name: 'Сохранённые файлы' }).waitFor();
  assert.equal(await panel.getByRole('link', { name: /^Скачать/ }).count(), 3);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390);
  assert.equal(await preview.evaluate(node => node.scrollWidth), await preview.evaluate(node => node.clientWidth));
  await panel.locator('summary').scrollIntoViewIfNeeded();
  await page.screenshot({ path: path.join(output, 'export-mobile.png') });

  await page.goto(`${base}/?version=${fixture.imported_version}`);
  await page.getByRole('heading', { name: 'Принятая исходная версия' }).waitFor();
  await panel.locator('summary').click();
  await preview.waitFor();
  assert.equal(await panel.count(), 1);
}

async function checkAdaptation(page, fixture) {
  await page.goto(`${base}/adaptation?operation=${fixture.operation}`);
  const launch = page.getByRole('button', { name: 'Подтвердить и запустить' });
  await launch.waitFor();
  assert.equal(await launch.isEnabled(), true);
  const { connection_id, name, adapter_type, revision_id, endpoint } = fixture.provider;
  const changed = await page.request.put(`${base}/api/connections/${connection_id}`, {
    data: { name, adapter_type, endpoint, model: 'fixture-model-new', expected_revision: revision_id },
  });
  assert.equal(changed.status(), 200, await changed.text());
  await launch.click();
  await page.getByText('Входы изменились. Подготовьте новый план.', { exact: true }).waitFor();
  assert.equal(await launch.isDisabled(), true);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390);
  await page.screenshot({ path: path.join(output, 'adaptation-stale.png') });

  await page.route('**/api/connections', route => route.fulfill({
    status: 503, json: { code: 'EXECUTOR_UNAVAILABLE', message: 'Проверочная ошибка загрузки подключений.' },
  }));
  await page.goto(`${base}/adaptation`);
  await page.getByRole('alert').getByText('Проверочная ошибка загрузки подключений.').waitFor();
  await page.unroute('**/api/connections');
  await page.getByRole('button', { name: 'Повторить загрузку' }).click();
  await page.getByLabel('Исполнитель').locator('option', { hasText: 'fixture-model-new' }).waitFor({ state: 'attached' });
}

async function run() {
  await fs.mkdir(output, { recursive: true });
  const fixture = JSON.parse(await fs.readFile(process.env.FOUNDARY_BROWSER_FIXTURE, 'utf8'));
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 970 } });
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  try {
    await checkExport(page, fixture);
    await page.goto(`${base}/profession-design`);
    await page.getByRole('heading', { name: 'Сессий пока нет' }).waitFor();
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390);
    await checkAdaptation(page, fixture);
    assert.deepEqual(errors, []);
    const result = { result: 'PASS', desktop: 1440, mobile: 390, page_errors: 0, checks: {
      'Направления': 'Пустой список сессий на узком экране.',
      'Резюме': 'Длинный раздел, три скачивания, история, экспорт принятого импорта и одна панель на версию.',
      'Адаптация': 'Замена модели инвалидирует план. Ошибка загрузки подключений и повтор показаны в интерфейсе.',
    } };
    await fs.writeFile(path.join(output, 'browser-results.json'), JSON.stringify(result, null, 2) + '\n');
    console.log(JSON.stringify(result));
  } finally {
    await browser.close();
  }
}

run().catch(error => { console.error(error); process.exitCode = 1; });
