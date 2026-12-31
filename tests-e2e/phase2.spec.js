// End-to-end for the Phase 2 "trust and daily comfort" flows, on the seeded demo shop.
// The rules (who may undo, what is locked, what is copied) are covered by the backend tests;
// these prove each screen works end to end in a real browser. Each test makes its own data
// through the API so the tests don't depend on one another or on the order they run in.
const fs = require('fs');
const path = require('path');
const { test, expect } = require('@playwright/test');
const { demoAdminPassword } = require('./demo-credentials');

const EMAIL = process.env.E2E_ADMIN_EMAIL || 'admin@repairos.dev';
const PASS = process.env.E2E_ADMIN_PASS || demoAdminPassword();
const RUN = Date.now().toString(36);   // keeps names unique when the suite re-runs on one database

// One sign-in per run, shared through a file: the server allows 10 sign-ins per user per
// 5 minutes, and Playwright starts a fresh worker after every failure (and on CI retries).
// The file lives in test-results/, which Playwright empties at the start of each run.
const TOKEN_FILE = path.join(__dirname, 'test-results', '.phase2-admin-token');
let token = null;
async function api(request) {
  if (!token && fs.existsSync(TOKEN_FILE)) token = fs.readFileSync(TOKEN_FILE, 'utf8').trim() || null;
  if (!token) {
    const r = await request.post('/api/auth/token', { form: { username: EMAIL, password: PASS } });
    expect(r.ok(), `sign-in failed: ${r.status()}`).toBeTruthy();
    token = (await r.json()).access_token;
    fs.mkdirSync(path.dirname(TOKEN_FILE), { recursive: true });
    fs.writeFileSync(TOKEN_FILE, token, { mode: 0o600 });
  }
  const headers = { Authorization: `Bearer ${token}` };
  const ok = async (r) => { expect(r.ok(), `${r.url()} → ${r.status()} ${await r.text()}`).toBeTruthy(); return r.json(); };
  return {
    get: async (url) => ok(await request.get(url, { headers })),
    post: async (url, data) => ok(await request.post(url, { headers, data })),
  };
}

async function signIn(page) {
  await api(page.request);
  await page.addInitScript((t) => localStorage.setItem('ros_token', t), token);
}

async function firstOrder(a) {
  const list = await a.get('/api/orders?limit=50');
  const items = Array.isArray(list) ? list : list.items;
  expect(items.length, 'the demo seed should have work orders').toBeGreaterThan(1);
  return items;
}

async function openJob(page, number) {
  await page.goto('/orders');
  await page.getByRole('row').filter({ hasText: number }).getByText(number, { exact: true }).filter({ visible: true }).first().click();
  await expect(page.getByRole('dialog', { name: `Work order ${number}` })).toBeVisible();
}

// A 1×1 PNG: uploads are checked by their bytes, so the receipt has to be a real image.
const PNG = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==',
  'base64',
);

test.beforeEach(async ({ page }) => { await signIn(page); });

test('bulk change on work orders shows a preview, applies, and can be undone', async ({ page }) => {
  await page.goto('/orders');
  await page.getByRole('checkbox', { name: /^Select WO-/ }).nth(0).check();
  await page.getByRole('checkbox', { name: /^Select WO-/ }).nth(1).check();
  await expect(page.getByText('2 selected')).toBeVisible();

  // Pick a priority that at least one of the two doesn't have yet, so something changes.
  // The bar's own button: the sortable Priority column heading is a button too.
  const priority = page.getByRole('region', { name: 'Selected work orders' }).getByRole('button', { name: 'Priority', exact: true });
  await priority.click();
  const menu = page.getByRole('menu');
  let applied = false;
  for (const level of ['High', 'Normal', 'Urgent, same day']) {
    await menu.getByRole('button', { name: level, exact: true }).click();
    const go = page.getByRole('button', { name: /^Change \d+ work orders?$/ });
    // The preview loads from the server; give it a moment before deciding nothing would change.
    if (await go.waitFor({ state: 'visible', timeout: 5000 }).then(() => true, () => false)) {
      await expect(page.getByText(/\d+ will change/)).toBeVisible();
      await expect(page.getByText('You can undo this for 24 hours.')).toBeVisible();
      await go.click();
      applied = true;
      break;
    }
    await page.getByRole('button', { name: 'Cancel' }).click();
    await priority.click();
  }
  expect(applied, 'one of the priorities should change something').toBeTruthy();

  await expect(page.getByText(/Priority changed on \d+ work orders?/)).toBeVisible();
  await page.getByRole('button', { name: 'Undo', exact: true }).click();

  // The Activity log keeps one line for the bulk change and says it was undone.
  await expect.poll(async () => {
    const runs = await (await api(page.request)).get('/api/bulk-runs?limit=1');
    return runs.items[0]?.undone_at ? 'undone' : 'not yet';
  }).toBe('undone');
  await page.goto('/activity');
  await expect(page.getByText(/Set priority .* on \d+ work orders?/).first()).toBeVisible();
  await expect(page.getByText(/Undone by/).first()).toBeVisible();
});

test('a deleted contact can be restored from Recently deleted', async ({ page }) => {
  const a = await api(page.request);
  const name = `E2E Restore ${RUN}`;
  await a.post('/api/clients', { name, phone: `+4477009${String(Date.now()).slice(-5)}` });

  await page.goto('/clients');
  await page.getByPlaceholder(/search/i).first().fill(name);
  await page.getByRole('button', { name: `More actions for ${name}` }).click();
  await page.getByRole('menuitem', { name: 'Delete' }).click();
  const confirm = page.getByRole('alertdialog', { name: `Delete ${name}?` });
  await expect(confirm.getByText('You can restore it from Recently deleted for 30 days.')).toBeVisible();
  await confirm.getByRole('button', { name: 'Delete', exact: true }).click();
  await expect(page.getByRole('button', { name: `More actions for ${name}` })).toHaveCount(0);

  await page.getByPlaceholder(/search/i).first().fill('');
  await page.getByRole('button', { name: 'Recently deleted' }).click();
  const row = page.getByTestId('deleted-row').filter({ hasText: name });
  await row.getByRole('button', { name: 'Restore' }).click();
  await expect(page.getByText(`Restored ${name}.`)).toBeVisible();
});

test('a team note shows on the job and never reaches the customer portal', async ({ page }) => {
  const a = await api(page.request);
  const order = (await firstOrder(a)).find((o) => o.client?.id);
  expect(order, 'a seeded job with a customer').toBeTruthy();
  const note = `E2E team note ${RUN}: check the charging port`;

  await openJob(page, order.order_number);
  await page.getByPlaceholder('Add a note for your team…').fill(note);
  await page.getByRole('button', { name: 'Add note for your team', exact: true }).click();
  await expect(page.getByTestId('team-note').filter({ hasText: note })).toBeVisible();
  await expect(page.getByText('Team notes can be shown to the customer if they ask for their data.')).toBeVisible();

  // The customer's own portal view of that job must not carry the note.
  const { portal_token } = await a.post(`/api/clients/${order.client.id}/portal-link`);
  const portal = await page.request.get(`/api/public/portal/${portal_token}/order/${order.id}`);
  expect(portal.ok()).toBeTruthy();
  const body = await portal.text();
  expect(body).not.toContain(note);
  expect(body).not.toContain('charging port');
});

test('a transaction can be recategorised with a receipt, and the change is kept in its history', async ({ page }) => {
  const a = await api(page.request);
  const accounts = await a.get('/api/cash/accounts');
  const account = (Array.isArray(accounts) ? accounts : accounts.items).find((x) => /bank/i.test(x.name))
    || (Array.isArray(accounts) ? accounts : accounts.items)[0];
  const comment = `E2E screws ${RUN}`;
  await a.post('/api/cash/transactions', { account_id: account.id, txn_type: 'expense', amount: 4.5, comment });

  await page.goto('/finance');
  await page.getByRole('tab', { name: 'Cashboxes' }).click();
  await page.getByText(account.name, { exact: true }).filter({ visible: true }).first().click();
  const row = page.getByRole('row').filter({ hasText: comment });
  await row.getByRole('button', { name: 'Edit' }).click();

  const drawer = page.getByRole('dialog', { name: /Transaction|Money out/ });
  await expect(drawer.getByText(/Money out ·/)).toBeVisible();
  await drawer.getByLabel('Comment').fill(`${comment} (Toolstation)`);
  await drawer.getByRole('button', { name: 'Save changes' }).click();
  await expect(drawer.getByRole('region', { name: 'History' }).getByText(/Comment: .* → .*Toolstation/)).toBeVisible();

  await drawer.getByLabel('Choose receipt files').setInputFiles({ name: 'receipt.png', mimeType: 'image/png', buffer: PNG });
  await expect(drawer.getByTestId('attachment-count')).toHaveText(/^1 of 10 files$/);
  await expect(drawer.getByRole('button', { name: /^Open receipt/ })).toBeVisible();
});

test('a closed job shows its profit line', async ({ page }) => {
  const a = await api(page.request);
  const closed = (await firstOrder(a)).find((o) => /done|delivered|closed/i.test(`${o.status} ${o.status_name || ''}`));
  expect(closed, 'the demo seed should have a finished job').toBeTruthy();

  await openJob(page, closed.order_number);
  await page.getByRole('tab', { name: /Work & parts/ }).or(page.getByRole('button', { name: /Work & parts/ })).first().click();
  await expect(page.getByText(/^(Job profit|This job lost money)$/)).toBeVisible();
  await expect(page.getByText(/Price .* = .*(profit|loss)/)).toBeVisible();
});
