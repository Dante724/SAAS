// Phone widths (390 and 360): every button at the top of a purchase order, and the stock count's
// Count button, is on the screen and can be tapped. The bottom buttons of the work order, invoice, sale,
// product and purchase order are drawn 44px high, in two rows at most. On a desktop the order's buttons stay one row,
// in their usual order from the left, with Close in the corner above them.
const { test, expect } = require('@playwright/test');
const { demoAdminPassword } = require('./demo-credentials');

const EMAIL = process.env.E2E_ADMIN_EMAIL || 'admin@repairos.dev';
const PASS = process.env.E2E_ADMIN_PASS || demoAdminPassword();
const PHONES = [390, 360].map((width) => ({ viewport: { width, height: 844 }, isMobile: true, hasTouch: true }));
const DESKTOP = { viewport: { width: 1440, height: 900 }, isMobile: false, hasTouch: false };
const PO_BUTTONS = ['Edit PO', 'Send to supplier', 'Print or PDF', 'Cancel order'];

let token, po, links;
test.beforeAll(async ({ request }) => {
  const r = await request.post('/api/auth/token', { form: { username: EMAIL, password: PASS } });
  expect(r.ok(), `sign-in failed: ${r.status()}`).toBeTruthy();
  token = (await r.json()).access_token;
  const headers = { Authorization: `Bearer ${token}` };
  const get = async (p) => (await (await request.get(p, { headers })).json()).items;
  const [loc] = await get('/api/staff/locations');
  const [sup] = await get('/api/suppliers');
  const [part] = await get('/api/catalog/products');
  const made = await request.post('/api/inventory/po', { headers, data: {
    supplier_id: sup.id, location_id: loc.id, lines: [{ part_id: part.id, qty_ordered: 1, unit_cost: 5 }] } });
  expect(made.ok(), await made.text()).toBeTruthy();
  po = (await made.json()).po_number;
  const [account] = await get('/api/cash/accounts');
  const sale = await request.post('/api/sales', { headers, data: { location_id: loc.id, account_id: account.id,
    lines: [{ kind: 'custom', description: 'Small job', qty: 1, unit_price: 5 }] } });
  expect(sale.ok(), await sale.text()).toBeTruthy();
  const { items: [job] } = await (await request.get('/api/orders?limit=1', { headers })).json();
  links = { 'Work order': `/orders?open=${job.id}`, Sale: `/sales?sale=${(await sale.json()).id}`, Product: `/inventory?open=${part.id}` };
});

test.beforeEach(({}, info) => test.skip(info.project.name !== 'mobile', 'one run is enough; devices are set per test'));

async function open(browser, baseURL, device) {
  const page = await (await browser.newContext({ ...device, baseURL })).newPage();
  await page.addInitScript((t) => localStorage.setItem('ros_tok', t), token);
  await page.goto('/inventory');
  return page;
}

async function openPO(browser, baseURL, device) {
  const page = await open(browser, baseURL, device);
  await page.getByRole('tab', { name: 'Purchase orders', exact: true }).click();
  await page.getByRole('cell', { name: po }).getByRole('button', { name: po, exact: true }).click();
  const drawer = page.getByRole('dialog', { name: `Purchase order ${po}` });
  await expect(drawer.getByRole('button', { name: 'Edit PO' })).toBeAttached();
  await settled(drawer);
  return { page, drawer };
}

// The panel slides in; wait for it to stop before measuring.
const settled = (drawer) => drawer.evaluate((el) => Promise.all(el.getAnimations({ subtree: true })
  .filter((a) => a.effect.getTiming().iterations !== Infinity).map((a) => a.finished)));

// The corner button; the other Close is in the bar at the bottom.
const closeOf = (drawer) => drawer.getByRole('button', { name: 'Close', exact: true }).first();

// On the screen, and nothing covers its middle.
async function reachable(page, button, name) {
  const b = await button.boundingBox();
  const width = page.viewportSize().width;
  expect(b, `${name} is not drawn`).toBeTruthy();
  expect(b.x, `${name} starts off the left edge`).toBeGreaterThanOrEqual(0);
  expect(b.x + b.width, `${name} ends off the right edge`).toBeLessThanOrEqual(width);
  expect(await button.evaluate((el) => {
    const r = el.getBoundingClientRect();
    return el.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
  }), `${name} is covered`).toBe(true);
  return b;
}

for (const device of PHONES) {
  const w = device.viewport.width;
  test(`purchase order header @ ${w}`, async ({ browser, baseURL }) => {
    const { page, drawer } = await openPO(browser, baseURL, device);
    for (const name of [...PO_BUTTONS, 'Close']) {
      const b = await reachable(page, name === 'Close' ? closeOf(drawer) : drawer.getByRole('button', { name, exact: true }), name);
      expect(Math.min(b.width, b.height), `${name} is too small to tap`).toBeGreaterThanOrEqual(44);
    }
    await drawer.getByRole('button', { name: 'Send to supplier' }).click();
    for (const name of ['Email', 'SMS', 'WhatsApp']) await reachable(page, page.getByRole('button', { name, exact: true }), name);   // a menu over the page
    await closeOf(drawer).click();
    await expect(drawer).toBeHidden();
    await page.context().close();
  });

  test(`bottom buttons of every drawer @ ${w}`, async ({ browser, baseURL }) => {
    const page = await open(browser, baseURL, device);
    const check = async (name) => {
      const foot = page.locator('.drawer-foot').last();
      await expect(foot.getByRole('button').first(), `${name}: no bottom buttons`).toBeVisible();
      await settled(page.getByRole('dialog').last());
      await page.waitForLoadState('networkidle');
      const rows = new Set();
      for (const button of await foot.getByRole('button').all()) {
        const label = `${name}: ${await button.evaluate((el) => el.getAttribute('aria-label') || el.innerText)}`;
        if (await button.isEnabled()) await reachable(page, button, label);
        const b = await button.boundingBox();
        rows.add(Math.round(b.y));
        expect(Math.round(b.height), `${label} is not 44px high`).toBe(44);      // one line of text, drawn for a thumb
        expect(Math.round(b.width), `${label} is too narrow`).toBeGreaterThanOrEqual(44);
        expect(await button.evaluate((el) => el.scrollWidth - el.clientWidth), `${label} is cut off`).toBeLessThanOrEqual(1);
      }
      expect(rows.size, `${name}: the bottom buttons take too many rows`).toBeLessThanOrEqual(2);
      expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), `${name} scrolls sideways`).toBeLessThanOrEqual(0);
    };
    for (const [name, url] of Object.entries(links)) { await page.goto(url); await check(name); }
    await page.goto('/invoices');
    await page.locator('main.app-main').getByText(/^INV-/).locator('visible=true').first().click();
    await check('Invoice');
    await page.context().close();
    const order = await openPO(browser, baseURL, device);
    await expect(order.drawer.locator('.drawer-foot').getByRole('button', { name: /^Receive/ })).toBeVisible();
    for (const button of await order.drawer.locator('.drawer-foot').getByRole('button').all()) {
      const b = await reachable(order.page, button, 'Purchase order');
      expect(Math.round(b.height)).toBe(44);
    }
    await order.page.context().close();
  });

  test(`stock count row @ ${w}`, async ({ browser, baseURL }) => {
    const page = await open(browser, baseURL, device);
    await page.locator('main.app-main').getByRole('button', { name: 'More', exact: true }).click();
    await page.getByRole('menuitem', { name: /^Stock takes/ }).click();
    await page.getByRole('button', { name: 'New stock take' }).click();
    const drawer = page.getByRole('dialog', { name: 'Stock take' });
    await drawer.getByRole('radio', { name: /Partial count/ }).check();
    await drawer.getByRole('button', { name: 'Start count' }).click();
    const box = drawer.getByLabel('Code to count');
    await expect(box).toBeVisible();
    await settled(drawer);
    await reachable(page, drawer.getByRole('button', { name: 'Count', exact: true }), 'Count');
    await reachable(page, drawer.getByRole('button', { name: 'Count with the camera' }), 'Camera');
    const b = await reachable(page, box, 'Code to count');
    expect(b.width, 'no room to read a typed code').toBeGreaterThanOrEqual(180);
    await page.context().close();
  });
}

test('the numbers over Stock and Purchase orders stay at one height on a tablet', async ({ browser, baseURL }) => {
  const page = await open(browser, baseURL, { viewport: { width: 768, height: 1024 }, isMobile: false, hasTouch: true });
  for (const width of [768, 820, 1100, 1440]) {
    await page.setViewportSize({ width, height: 1024 });
    const at = [];
    for (const tab of ['Stock', 'Purchase orders']) {
      await page.getByRole('tab', { name: tab, exact: true }).click();
      at.push(await page.getByRole('group', { name: /at a glance$/ }).getByRole('button', { name: /^On its way/ }).boundingBox());
    }
    expect(Math.abs(at[0].y - at[1].y), `"On its way" moves at ${width}`).toBeLessThanOrEqual(1);
    expect(Math.abs(at[0].x - at[1].x), `"On its way" moves at ${width}`).toBeLessThanOrEqual(1);
  }
  await page.context().close();
});

test('purchase order header stays one row on a desktop', async ({ browser, baseURL }) => {
  const { page, drawer } = await openPO(browser, baseURL, DESKTOP);
  const boxes = [];
  for (const name of PO_BUTTONS) boxes.push(await reachable(page, drawer.getByRole('button', { name, exact: true }), name));
  expect(boxes.map((b) => [b.height, b.y])).toEqual(boxes.map(() => [34, boxes[0].y]));
  expect(boxes.map((b) => b.x)).toEqual([...boxes].map((b) => b.x).sort((x, y) => x - y));
  const close = await reachable(page, closeOf(drawer), 'Close');
  expect([close.width, close.height]).toEqual([36, 36]);
  expect(close.x + close.width).toBe(1440 - 28);
  await page.context().close();
});
