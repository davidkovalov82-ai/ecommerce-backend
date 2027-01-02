import { expect, test, type Page } from '@playwright/test';

const STOREFRONT_URL = process.env.STOREFRONT_URL ?? 'http://127.0.0.1:58300';
const MAILPIT_URL = process.env.MAILPIT_URL ?? 'http://127.0.0.1:58025';
const PROD_GW_80 = process.env.GATEWAY_PROD_URL ?? 'http://127.0.0.1:58090';
const PROD_GW_3000 = process.env.GATEWAY_PROD_STOREFRONT_URL ?? 'http://127.0.0.1:58091';

function trackErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on('pageerror', (err) => errors.push(`pageerror: ${err.message}`));
  page.on('console', (msg) => {
    if (msg.type() === 'error') {
      const txt = msg.text();
      // Ignore expected 401/404 network error console messages from intentionally negative fetches.
      if (txt.includes('status of 401') || txt.includes('status of 404')) return;
      errors.push(`console.error: ${txt}`);
    }
  });
  return errors;
}

test('register, F5 session restore, profile update, logout, and login', async ({ page }) => {
  const errors = trackErrors(page);
  const email = `e2e-${Date.now()}@example.com`;
  const password = 'PolkaStorefrontPassword123!';

  await page.goto('/register');
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Придумайте пароль').fill(password);
  await page.getByRole('button', { name: 'Создать аккаунт' }).click();

  await expect(page.getByRole('link', { name: 'Профиль' })).toBeVisible();

  // Access token must NOT be persisted in Web Storage.
  const storageKeys = await page.evaluate(() => ({
    local: Object.keys(window.localStorage),
    session: Object.keys(window.sessionStorage),
  }));
  expect(storageKeys.local).toEqual([]);
  expect(storageKeys.session).toEqual([]);

  // F5 preserves session via HttpOnly refresh cookie.
  await page.reload();
  await expect(page.getByRole('link', { name: 'Профиль' })).toBeVisible();

  await page.getByRole('link', { name: 'Профиль' }).click();
  await page.getByLabel('Имя на сайте').fill('Анна Тест');
  await page.getByRole('button', { name: 'Сохранить имя' }).click();
  await expect(page.getByText('Имя сохранено')).toBeVisible();

  await page.getByRole('button', { name: 'Выйти', exact: true }).click();
  await expect(page).toHaveURL(/\/login/);

  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Пароль').fill(password);
  await page.getByRole('button', { name: 'Войти' }).click();
  await expect(page.getByRole('link', { name: 'Профиль' })).toBeVisible();

  expect(errors).toEqual([]);
});

test('catalog filters, sorting, search empty, pagination, collections, product and cart', async ({
  page,
}) => {
  const errors = trackErrors(page);

  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'Дом, куда хочется вернуться' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Новинки' })).toBeVisible();

  // Collections render real seeded shelf items.
  await page.goto('/collections/home');
  await expect(page.getByRole('heading', { name: 'Для дома', exact: true })).toBeVisible();
  await expect(page.getByText('Настольная лампа с абажуром').first()).toBeVisible();
  await expect(page.getByText('Стул с деревянными ножками').first()).toBeVisible();

  // Catalog filter + sort persisted in URL across F5.
  await page.goto('/catalog');
  await expect(page.getByRole('heading', { name: 'Все товары' })).toBeVisible();
  await page.getByRole('button', { name: 'До 30 €' }).click();
  await expect(page).toHaveURL(/price_max=3000/);

  await page.locator('#catalog-sort').click();
  await page.getByRole('option', { name: 'Сначала дешевле' }).click();
  await expect(page).toHaveURL(/sort=price_asc/);

  await page.reload();
  await expect(page.locator('#catalog-sort')).toContainText('Сначала дешевле');

  // Load more pagination on unfiltered catalog (24 seeded products, page size 12).
  await page.goto('/catalog');
  const loadMoreBtn = page.getByRole('button', { name: 'Показать ещё' });
  await expect(loadMoreBtn).toBeVisible();
  await loadMoreBtn.click();
  await expect(loadMoreBtn).toBeHidden();

  // Empty search page.
  await page.goto('/search?q=несуществующийтовар999');
  await expect(page.getByText('По запросу «несуществующийтовар999» ничего нет')).toBeVisible();

  // Login and add product to cart via API.
  const email = `cart-${Date.now()}@example.com`;
  const password = 'PolkaCartPassword12345!';
  await page.goto('/register');
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Придумайте пароль').fill(password);
  await page.getByRole('button', { name: 'Создать аккаунт' }).click();
  await expect(page.getByRole('link', { name: 'Профиль' })).toBeVisible();

  await page.goto('/collections/home');
  await page.getByRole('link', { name: 'Стул с деревянными ножками' }).first().click();
  await expect(page.getByRole('heading', { name: 'Стул с деревянными ножками' })).toBeVisible();
  await page.getByRole('button', { name: 'В корзину' }).click();
  await expect(page.getByText('Добавлено: Стул с деревянными ножками')).toBeVisible();

  await page.goto('/cart');
  await expect(page.getByRole('heading', { name: 'Корзина скоро появится' })).toBeVisible();
  await expect(page.getByText(/товаров: 1/)).toBeVisible();

  await page.goto('/help');
  await expect(page.getByRole('heading', { name: 'Помощь' })).toBeVisible();

  await page.goto('/unknown-page-xyz');
  await expect(page.getByRole('heading', { name: 'Эта полка пуста' })).toBeVisible();

  expect(errors).toEqual([]);
});

test('password reset flow via Mailpit strips token and sets Referrer-Policy: no-referrer', async ({
  page,
  request,
}) => {
  const errors = trackErrors(page);
  const email = `reset-${Date.now()}@example.com`;
  const oldPassword = 'OldPolkaPassword12345!';
  const newPassword = 'NewPolkaPassword98765!';

  // Register account first.
  const regRes = await request.post(`${STOREFRONT_URL}/api/users`, {
    data: { email, password: oldPassword },
  });
  expect(regRes.status()).toBe(201);

  await page.goto('/forgot-password');
  await page.getByLabel('Email').fill(email);
  await page.getByRole('button', { name: 'Отправить ссылку' }).click();
  await expect(page.getByRole('heading', { name: 'Проверьте почту' })).toBeVisible();

  // Poll Mailpit for the password reset email.
  let resetUrl: string | null = null;
  for (let i = 0; i < 30; i += 1) {
    const listRes = await request.get(`${MAILPIT_URL}/api/v1/messages`);
    const listData = (await listRes.json()) as {
      messages?: Array<{ ID: string; To?: Array<{ Address: string }> }>;
    };
    const msg = (listData.messages ?? []).find((m) =>
      (m.To ?? []).some((t) => t.Address.toLowerCase() === email.toLowerCase()),
    );
    if (msg) {
      const detailRes = await request.get(`${MAILPIT_URL}/api/v1/message/${msg.ID}`);
      const detail = (await detailRes.json()) as { Text?: string; HTML?: string };
      const body = `${detail.Text ?? ''}\n${detail.HTML ?? ''}`;
      const match = body.match(/https?:\/\/[^\s"'<>]+\/reset-password\?token=([A-Za-z0-9_-]+)/);
      if (match) {
        resetUrl = match[0];
        break;
      }
    }
    await page.waitForTimeout(500);
  }
  expect(resetUrl).toBeTruthy();

  // Rewrite host to STOREFRONT_URL if Mailpit link uses gateway:3000.
  const parsed = new URL(resetUrl!);
  const targetUrl = `${STOREFRONT_URL}${parsed.pathname}${parsed.search}`;

  const docRes = await page.goto(targetUrl);
  expect(docRes?.headers()['referrer-policy']).toBe('no-referrer');
  await expect(page).toHaveURL(/\/reset-password$/);

  await page.getByLabel('Придумайте пароль').fill(newPassword);
  await page.getByRole('button', { name: 'Сохранить пароль' }).click();
  await expect(page.getByRole('heading', { name: 'Пароль изменён' })).toBeVisible();

  // Login succeeds with the new password.
  await page.getByRole('link', { name: 'Войти' }).click();
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Пароль').fill(newPassword);
  await page.getByRole('button', { name: 'Войти' }).click();
  await expect(page.getByRole('link', { name: 'Профиль' })).toBeVisible();

  expect(errors).toEqual([]);
});

test('gateway port 3000 blocks internal/metrics, enforces CSP, and shares auth rate limits with port 8000', async ({
  request,
}) => {
  // Security headers & strict CSP without unsafe-inline for scripts.
  const homeRes = await request.get(`${STOREFRONT_URL}/`);
  expect(homeRes.status()).toBe(200);
  const csp = homeRes.headers()['content-security-policy'] ?? '';
  expect(csp).toContain("script-src 'self'");
  expect(csp).not.toContain('unsafe-inline');
  expect(csp).toContain("img-src 'self' https:");

  // Internal & metrics routes return 404 on port 3000.
  for (const path of [
    '/internal',
    '/internal/users/1',
    '/api/internal',
    '/api/internal/users/1',
    '/api/internal%2fusers/1',
    '/metrics',
    '/api/metrics',
  ]) {
    const res = await request.get(`${STOREFRONT_URL}${path}`);
    expect(res.status(), `Expected 404 for ${path}`).toBe(404);
  }

  // Shared auth_limit across prod gateway port 80 and port 3000 even with spoofed XFF/X-Real-IP.
  let hit429 = false;
  for (let i = 0; i < 8; i += 1) {
    const base = i % 2 === 0 ? PROD_GW_80 : PROD_GW_3000;
    const url = i % 2 === 0 ? `${base}/auth/login` : `${base}/api/auth/login`;
    const res = await request.post(url, {
      data: { email: 'ratecheck@example.com', password: 'wrong' },
      headers: {
        'X-Forwarded-For': `203.0.113.${i + 10}`,
        'X-Real-IP': `198.51.100.${i + 10}`,
      },
    });
    if (res.status() === 429) {
      hit429 = true;
      expect(res.headers()['retry-after']).toBe('6');
      break;
    }
  }
  expect(hit429).toBe(true);
});
