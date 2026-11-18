// Проверка проектного макета FNDR-008, без сервера/провайдера/реальных данных.
// npm exec --yes --package=playwright -- node docs/admin-ui-execution/01-check-browser.cjs
const fs = require('node:fs');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const assert = require('node:assert/strict');
const candidates = (process.env.PATH || '').split(path.delimiter).map(p => path.resolve(p, '../playwright'));
const modulePath = candidates.find(p => fs.existsSync(path.join(p, 'package.json')));
const { chromium } = require(modulePath || 'playwright');
const root = __dirname;
const output = process.env.FOUNDRY_REVIEW_OUT ? path.resolve(process.env.FOUNDRY_REVIEW_OUT) : root;
fs.mkdirSync(output,{recursive:true});
const findings = [];
const checks = [];
const url = pathToFileURL(path.join(root, '01-mockup.html')).href;
let browser;
async function main() {
  browser = await chromium.launch({headless:true});
  const context = await browser.newContext({viewport:{width:1440,height:1000}, reducedMotion:'reduce'});
  const page = await context.newPage();
  page.on('pageerror', e => findings.push(e.message));
  const action = name => page.locator(`[data-action="${name}"]`);
  const route = name => page.locator(`nav [data-route="${name}"]`).click();
  async function check(name, fn) { await fn(); checks.push(name); }
  async function noOverflow() {
    const result = await page.evaluate(() => ({width:innerWidth,scroll:document.documentElement.scrollWidth}));
    assert.ok(result.scroll <= result.width + 1, JSON.stringify(result));
  }
  async function capture(name) {
    await page.locator('#toast').evaluate(el=>{el.textContent=''});
    await page.evaluate(()=>scrollTo(0,0));
    await page.screenshot({path:path.join(output,name),fullPage:true});
  }
  await page.goto(url);
  await check('Направление не требует кандидата; desktop 1440',async()=>{
    assert.match(await page.locator('main').innerText(),/Кандидат не требуется/);
    await noOverflow();
    await capture('01-desktop.png');
  });
  await check('Несохранённый ввод: Esc сохраняет, save-and-leave сохраняет локально',async()=>{
    await page.locator('#profession-name').fill('Преподаватель математики — синтетический');
    await route('resume');
    assert.equal(await page.locator('#unsaved').isVisible(),true);
    await page.keyboard.press('Escape');
    assert.equal(await page.locator('#profession-name').inputValue(),'Преподаватель математики — синтетический');
    await route('resume');
    await page.locator('#save-leave').click();
    await route('profession');
    assert.equal(await page.locator('#profession-name').inputValue(),'Преподаватель математики — синтетический');
  });
  await check('Предложение, запрет executable, утверждение и восстановление как новая редакция',async()=>{
    await page.locator('#conversation-input').fill('Добавить проверяемые результаты курса.');
    await action('send').click();
    assert.match(await page.locator('.conversation').innerText(),/Добавить проверяемые/);
    await page.getByText('Порядок и связи',{exact:true}).click();
    await page.locator('#construction').selectOption('unsupported');
    await action('check').click();
    assert.equal(await action('approve-definition').isDisabled(),true);
    assert.match(await page.locator('#draft-status').innerText(),/STRUCTURE_INVALID/);
    await page.locator('#construction').selectOption('supported');
    await action('check').click();
    await action('approve-definition').click();
    await page.locator('[data-tab="examples"]').click();
    assert.match(await page.locator('main').innerText(),/Два курса/);
    await page.locator('[data-tab="history"]').click();
    await page.locator('[data-restore="0"]').click();
    assert.equal(await page.locator('[data-restore]').count(),2);
  });
  await check('Резюме: fail блокирует, weak объясняется, pass принимает исходник',async()=>{
    await route('resume');
    await page.locator('#gate').selectOption('fail');
    assert.equal(await action('accept-source').isDisabled(),true);
    await page.locator('#gate').selectOption('weak');
    assert.equal(await action('accept-source').isEnabled(),true);
    assert.match(await page.locator('#gate-status').innerText(),/ограничениями/);
    await page.locator('#gate').selectOption('pass');
    await action('accept-source').click();
  });
  await check('Спрос: исключение из выборки и отдельные источники одной вакансии',async()=>{
    await page.locator('[data-vacancy="103"]').uncheck();
    assert.match(await page.locator('#sample-count').innerText(),/2 вакансии/);
    await page.locator('input[name="mode"][value="point"]').check();
    await page.locator('#point-source').selectOption('text');
    assert.match(await page.locator('main').innerText(),/Приблизительный разбор/);
    await page.locator('#point-source').selectOption('url');
    assert.match(await page.locator('main').innerText(),/браузерного входа/);
    await page.locator('#point-source').selectOption('id');
    await action('save-demand').click();
  });
  await check('Политика и профиль независимы; правка инвалидирует подтверждение',async()=>{
    await page.locator('#profile').selectOption('techie');
    await page.locator('#policy').selectOption('overreach');
    assert.match(await page.locator('main').innerText(),/Добавление сверх опыта/);
    await action('approve-plan').click();
    assert.equal(await action('to-execution').isEnabled(),true);
    await page.locator('#profile').selectOption('balance');
    assert.equal(await action('to-execution').isDisabled(),true);
    assert.equal(await page.locator('#policy').inputValue(),'overreach');
    await action('approve-plan').click();
    await capture('01-plan.png');
    await action('to-execution').click();
  });
  await check('Нет исполнителя: запуск заблокирован, recovery явно открывает подключения',async()=>{
    await page.locator('#scenario').selectOption('offline');
    assert.equal(await action('run').isDisabled(),true);
    await action('recover').click();
    assert.match(await page.locator('h1').innerText(),/Подключения/);
    await page.locator('#key').fill('synthetic-never-saved');
    await action('save-connection').click();
    assert.equal(await page.locator('#key').inputValue(),'');
    const stored=await page.evaluate(()=>JSON.stringify(localStorage));
    assert.ok(!stored.includes('synthetic-never-saved'));
    await action('check-connection').click();
    await route('resume');
    await page.locator('[data-stage="2"]').click();
    await action('approve-plan').click();
    await action('to-execution').click();
  });
  await check('Отмена и поздний ответ не создают результат',async()=>{
    await action('run').click();
    await action('cancel').click();
    await action('late').click();
    assert.match(await page.locator('#toast').innerText(),/ATTEMPT_STALE/);
    assert.equal(await action('to-diff').isDisabled(),true);
    await page.locator('#scenario').selectOption('cancelled');
    await action('recover').click();
    await action('run').click();
    await action('respond').click();
    await action('to-diff').click();
  });
  await check('Точечная правка сохраняет пункт 2 и факты; принятие и экспорт',async()=>{
    await page.locator('#point-edit').fill('Проверил сообщения по схеме; некорректный ввод возвращается с объяснением.');
    await action('point-edit').click();
    assert.match(await page.locator('.after').innerText(),/Пункт 2: ограничил очередь/);
    assert.match(await page.locator('.after').innerText(),/Компания А · 2021–2023/);
    await action('to-accept').click();
    await action('accept-result').click();
    assert.equal(await action('accept-result').isDisabled(),true);
    await action('to-release').click();
    const accepted = await page.locator('.document').innerText();
    assert.match(accepted,/Docker — добавлено сверх опыта/);
    for(const format of ['pdf','docx','markdown']) {
      await page.locator('#format').selectOption(format);
      assert.equal(await page.locator('.document').innerText(),accepted);
    }
    const downloadPromise=page.waitForEvent('download');
    await action('export').click();
    const download=await downloadPromise;
    assert.equal(download.suggestedFilename(),'synthetic-demo-v2.md');
    const file=await download.path();
    assert.match(fs.readFileSync(file,'utf8'),/Проверил сообщения по схеме/);
    assert.match(fs.readFileSync(file,'utf8'),/Docker — добавлено сверх опыта/);
    for(const name of ['letter','rejection','publication'])await action(name).click();
    assert.match(await page.locator('#employer-result').innerText(),/без отправки/);
    await capture('01-release.png');
  });
  await check('Все состояния: пустота/загрузка/ошибка/конфликт/устаревший план/длинный текст',async()=>{
    await route('profession');
    for(const scenario of ['empty','loading','error','conflict','stale','long']) {
      await page.locator('#scenario').selectOption(scenario);
      await noOverflow();
      assert.ok((await page.locator('main').innerText()).length>40);
      if(scenario==='conflict') {
        await action('copy-draft').click();
        assert.equal(await page.locator('#profession-name').count(),0); // Вкладка истории остаётся выбранной.
      }
    }
    await page.locator('#scenario').selectOption('normal');
    await page.locator('[data-tab="structure"]').click();
  });
  await check('Узкие экраны 390 и 320: навигация, длинный текст, все семь этапов',async()=>{
    for(const width of [390,320]) {
      await page.setViewportSize({width,height:844});
      await noOverflow();
      if(width===390) await capture('01-mobile.png');
      await page.locator('#menu').click();
      assert.equal(await page.locator('.sidebar').isVisible(),true);
      await route('resume');
      for(let i=0;i<7;i++) {await page.locator(`[data-stage="${i}"]`).click();await noOverflow();}
      await page.locator('#menu').click();
      await route('profession');
      await page.locator('#scenario').selectOption('long');
      await noOverflow();
      await page.locator('#scenario').selectOption('normal');
    }
  });
  await check('Клавиатурный фокус и названия интерактивных элементов',async()=>{
    await page.keyboard.press('Tab');
    const focused=await page.evaluate(()=>document.activeElement.tagName);
    assert.notEqual(focused,'BODY');
    const unnamed=await page.locator('button').evaluateAll(bs=>bs.filter(b=>!b.textContent.trim()&&!b.getAttribute('aria-label')).length);
    assert.equal(unnamed,0);
  });
  assert.deepEqual(findings,[]);
  const result={checked_at:new Date().toISOString(),scope:'проектный макет, без сервера и реальных исполнителей',checks,console_errors:findings,screenshots:['01-desktop.png','01-mobile.png','01-plan.png','01-release.png']};
  fs.writeFileSync(path.join(output,'01-browser-results.json'),JSON.stringify(result,null,2)+'\n');
  console.log(JSON.stringify(result,null,2));
  await browser.close();
}
main().catch(async error=>{console.error(error);if(browser)await browser.close();process.exitCode=1});
