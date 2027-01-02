import crypto from 'node:crypto';
import fs from 'node:fs';
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';

const STOREFRONT_URL = process.env.STOREFRONT_URL ?? 'http://127.0.0.1:28300';
const MAILPIT_URL = process.env.MAILPIT_URL ?? 'http://127.0.0.1:28025';
const STRIPE_MOCK_URL = process.env.STRIPE_MOCK_URL ?? 'http://127.0.0.1:28081';
const STRIPE_WEBHOOK_SECRET =
  process.env.STRIPE_WEBHOOK_SECRET ?? 'whsec_k4_e2e_secret_stripe_commerce_32_bytes_ok';
const PROD_GW_80 = process.env.GATEWAY_PROD_URL ?? 'http://127.0.0.1:28090';
const PROD_GW_3000 = process.env.GATEWAY_PROD_STOREFRONT_URL ?? 'http://127.0.0.1:28091';

const STUB_SVG =
  '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="120" viewBox="0 0 120 120"><rect width="120" height="120" rx="16" fill="#E3EAE6"/><rect x="34" y="34" width="52" height="52" rx="10" fill="#0B7A43" opacity="0.3"/></svg>';

const TEST_ADDRESS = {
  recipient: 'Анна Тестова',
  phone: '+359 888 123 456',
  city: 'София',
  line1: 'ул. Витоша, 15',
  postal: '1000',
  line2: 'кв. 4',
};

function trackErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on('pageerror', (err) => errors.push(`pageerror: ${err.message}`));
  page.on('console', (msg) => {
    if (msg.type() === 'error') {
      const txt = msg.text();
      if (txt.includes('status of 401') || txt.includes('status of 404')) return;
      errors.push(`console.error: ${txt}`);
    }
  });
  return errors;
}

async function stubExternalImages(page: Page): Promise<void> {
  await page.route('**/*.wikimedia.org/**', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'image/svg+xml',
      body: STUB_SVG,
    });
  });
}

function signStripePayload(payload: object): { body: string; signature: string } {
  const body = JSON.stringify(payload);
  const ts = Math.floor(Date.now() / 1000);
  const sig = crypto
    .createHmac('sha256', STRIPE_WEBHOOK_SECRET)
    .update(`${ts}.${body}`)
    .digest('hex');
  return { body, signature: `t=${ts},v1=${sig}` };
}

async function sendStripeWebhook(
  request: APIRequestContext,
  payload: object,
): Promise<void> {
  const { body, signature } = signStripePayload(payload);
  const res = await request.post(`${STOREFRONT_URL}/api/webhooks/stripe`, {
    headers: {
      'Content-Type': 'application/json',
      'Stripe-Signature': signature,
    },
    data: body,
  });
  expect(res.status(), await res.text()).toBe(200);
}

async function getMockSession(
  request: APIRequestContext,
  sessionId: string,
): Promise<{ id: string; payment_intent: string; amount_total: number; currency: string }> {
  const res = await request.get(`${STRIPE_MOCK_URL}/v1/checkout/sessions/${sessionId}`);
  expect(res.status()).toBe(200);
  return (await res.json()) as {
    id: string;
    payment_intent: string;
    amount_total: number;
    currency: string;
  };
}

async function completeMockPayment(
  request: APIRequestContext,
  orderId: number,
  sessionId: string,
): Promise<void> {
  const session = await getMockSession(request, sessionId);
  await request.post(`${STRIPE_MOCK_URL}/_control/set_session`, {
    data: { session_id: sessionId, status: 'complete', payment_status: 'paid' },
  });
  await sendStripeWebhook(request, {
    id: `evt_pay_${Date.now()}_${Math.random().toString(16).slice(2, 8)}`,
    type: 'checkout.session.completed',
    livemode: false,
    data: {
      object: {
        id: sessionId,
        payment_intent: session.payment_intent,
        livemode: false,
        payment_status: 'paid',
        amount_total: session.amount_total,
        currency: session.currency,
        client_reference_id: String(orderId),
        metadata: { order_id: String(orderId) },
      },
    },
  });
}

async function registerUserViaApi(
  request: APIRequestContext,
  email: string,
  password: string,
): Promise<string> {
  const regRes = await request.post(`${STOREFRONT_URL}/api/users`, {
    data: { email, password },
  });
  expect(regRes.status()).toBe(201);
  const loginRes = await request.post(`${STOREFRONT_URL}/api/auth/login`, {
    data: { email, password },
  });
  expect(loginRes.status()).toBe(200);
  const data = (await loginRes.json()) as { access_token: string };
  return data.access_token;
}

async function loginInBrowser(page: Page, email: string, password: string): Promise<void> {
  await page.goto('/login');
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Пароль').fill(password);
  await page.getByRole('button', { name: 'Войти' }).click();
  await expect(page.getByRole('link', { name: 'Профиль' }).first()).toBeVisible();
}

async function fillAddressForm(page: Page): Promise<void> {
  await page.getByLabel('Имя и фамилия получателя').fill(TEST_ADDRESS.recipient);
  await page.getByLabel('Телефон').fill(TEST_ADDRESS.phone);
  await page.getByLabel('Город').fill(TEST_ADDRESS.city);
  await page.getByLabel('Улица, дом').fill(TEST_ADDRESS.line1);
  await page.getByLabel('Индекс').fill(TEST_ADDRESS.postal);
  await page.getByLabel('Квартира, этаж (необязательно)').fill(TEST_ADDRESS.line2);
}

test('register, F5 session restore, profile update, logout, and login', async ({ page }) => {
  await stubExternalImages(page);
  const errors = trackErrors(page);
  const email = `e2e-${Date.now()}@example.com`;
  const password = 'PolkaStorefrontPassword123!';

  await page.goto('/register');
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Придумайте пароль').fill(password);
  await page.getByRole('button', { name: 'Создать аккаунт' }).click();

  await expect(page.getByRole('link', { name: 'Профиль' }).first()).toBeVisible();

  const storageKeys = await page.evaluate(() => ({
    local: Object.keys(window.localStorage),
    session: Object.keys(window.sessionStorage),
  }));
  expect(storageKeys.local).toEqual([]);
  expect(storageKeys.session).toEqual([]);

  await page.reload();
  await expect(page.getByRole('link', { name: 'Профиль' }).first()).toBeVisible();

  await page.getByRole('link', { name: 'Профиль' }).first().click();
  await page.getByRole('button', { name: 'Картинка: фотоаппарат' }).click();
  await page.getByLabel('Имя').fill('Анна Тест');
  await page.getByLabel('Про себя').fill('Люблю винил и старые лампы.');
  await expect(page.getByTestId('about-counter')).toHaveText('27 из 300');
  await page.getByRole('button', { name: 'Сохранить' }).click();
  await expect(page.getByText('Профиль сохранён')).toBeVisible();

  await page.reload();
  await expect(page.getByLabel('Имя')).toHaveValue('Анна Тест');
  await expect(page.getByLabel('Про себя')).toHaveValue('Люблю винил и старые лампы.');
  await expect(page.getByRole('button', { name: 'Картинка: фотоаппарат' })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  await expect(page.locator('header .polka-ava-header img')).toHaveAttribute(
    'src',
    '/images/shelf/camera.svg',
  );

  await page.getByRole('button', { name: 'Выйти', exact: true }).click();
  await expect(page).toHaveURL(/\/login/);

  await loginInBrowser(page, email, password);
  expect(errors).toEqual([]);
});

test('catalog menu opens, navigates to category, and closes cleanly with Escape', async ({
  page,
}) => {
  await stubExternalImages(page);
  const errors = trackErrors(page);

  await page.goto('/');
  const catalogBtn = page.locator('header .polka-catalog-btn');
  await catalogBtn.click();
  await expect(catalogBtn).toHaveAttribute('aria-expanded', 'true');
  const menu = page.getByRole('region', { name: 'Меню каталога' });
  await expect(menu).toBeVisible();

  await page.keyboard.press('Escape');
  await expect(catalogBtn).toHaveAttribute('aria-expanded', 'false');
  await expect(catalogBtn).toBeFocused();

  await catalogBtn.click();
  await menu.getByRole('link', { name: /Дом/ }).click();
  await expect(page).toHaveURL(/\/category\/\d+/);
  await expect(page.getByRole('heading', { name: 'Дом' })).toBeVisible();
  await expect(catalogBtn).toHaveAttribute('aria-expanded', 'false');

  expect(errors).toEqual([]);
});

test('product page shows seller block and still allows buying if profile fails', async ({
  page,
}) => {
  await stubExternalImages(page);
  const errors = trackErrors(page);

  await page.goto('/collections/home');
  await page.getByRole('link', { name: 'Стул с деревянными ножками' }).first().click();
  const sellerBlock = page.getByRole('region', { name: 'Продавец' });
  await expect(sellerBlock).toBeVisible();
  await expect(sellerBlock).toContainText(/Мастерская света и дома|Вещи на каждый день/);

  // Hide seller block on failure; buying must still work.
  await page.route('**/api/users/*/profile', async (route) => {
    await route.fulfill({
      status: 500,
      contentType: 'application/json',
      body: JSON.stringify({ detail: { code: 'SERVER_ERROR' } }),
    });
  });
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Стул с деревянными ножками' })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Продавец' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'В корзину' })).toBeEnabled();

  expect(errors.filter((e) => !e.includes('status of 500'))).toEqual([]);
});

test('prefers-reduced-motion disables animations and transitions', async ({ browser }) => {
  const context = await browser.newContext({
    viewport: { width: 1280, height: 900 },
    reducedMotion: 'reduce',
  });
  const page = await context.newPage();
  await stubExternalImages(page);
  const errors = trackErrors(page);

  await page.goto('/');
  const catalogBtn = page.locator('header .polka-catalog-btn');
  await catalogBtn.click();
  await expect(catalogBtn).toHaveAttribute('aria-expanded', 'true');
  const transitionDuration = await page
    .locator('#polka-catalog-menu')
    .evaluate((el) => getComputedStyle(el).transitionDuration);
  expect(transitionDuration).toBe('0s');

  expect(errors).toEqual([]);
  await context.close();
});

test('catalog filters, sorting, search empty, pagination, collections, and cart undo', async ({
  page,
}) => {
  await stubExternalImages(page);
  const errors = trackErrors(page);

  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'Дом, куда хочется вернуться' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Новинки' })).toBeVisible();

  await page.goto('/collections/home');
  await expect(page.getByRole('heading', { name: 'Для дома', exact: true })).toBeVisible();
  await expect(page.getByText('Настольная лампа с абажуром').first()).toBeVisible();
  await expect(page.getByText('Стул с деревянными ножками').first()).toBeVisible();
  // Блок «Ещё для дома» должен содержать только товары категории «Дом».
  await expect(page.getByRole('heading', { name: 'Ещё для дома' })).toBeVisible();

  await page.goto('/catalog');
  await expect(page.getByRole('heading', { name: 'Все товары' })).toBeVisible();
  await page.getByRole('button', { name: 'До 30 €' }).click();
  await expect(page).toHaveURL(/price_max=3000/);

  await page.locator('#catalog-sort').click();
  await page.getByRole('option', { name: 'Сначала дешевле' }).click();
  await expect(page).toHaveURL(/sort=price_asc/);

  await page.reload();
  await expect(page.locator('#catalog-sort')).toContainText('Сначала дешевле');

  await page.goto('/catalog');
  await expect(page.locator('.polka-card')).toHaveCount(12);
  const loadMoreBtn = page.getByRole('button', { name: 'Показать ещё' });
  await expect(loadMoreBtn).toBeVisible();
  await loadMoreBtn.click();
  await expect(page.locator('.polka-card')).toHaveCount(24);
  if (await loadMoreBtn.isVisible()) {
    await loadMoreBtn.click();
    await expect(loadMoreBtn).toBeHidden();
  }

  await page.goto('/search?q=несуществующийтовар999');
  await expect(page.getByText('По запросу «несуществующийтовар999» ничего нет')).toBeVisible();

  const email = `cart-${Date.now()}@example.com`;
  const password = 'PolkaCartPassword12345!';
  await page.goto('/register');
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Придумайте пароль').fill(password);
  await page.getByRole('button', { name: 'Создать аккаунт' }).click();
  await expect(page.getByRole('link', { name: 'Профиль' }).first()).toBeVisible();

  await page.goto('/collections/home');
  await page.getByRole('link', { name: 'Стул с деревянными ножками' }).first().click();
  await expect(page.getByRole('heading', { name: 'Стул с деревянными ножками' })).toBeVisible();
  await page.getByRole('button', { name: 'В корзину' }).click();
  await expect(page.getByText('Добавлено: Стул с деревянными ножками')).toBeVisible();

  await page.goto('/cart');
  await expect(page.getByRole('heading', { name: 'Корзина', exact: true })).toBeVisible();
  await expect(page.getByText('Стул с деревянными ножками')).toBeVisible();

  // Увеличиваем количество и проверяем удаление + «Вернуть».
  await page.getByRole('button', { name: /Больше: Стул с деревянными ножками/ }).click();
  await expect(page.locator('.polka-qty-val')).toHaveText('2');
  await page.getByRole('button', { name: 'Удалить: Стул с деревянными ножками' }).click();
  await expect(page.getByText('В корзине пусто')).toBeVisible();
  await page.getByRole('button', { name: 'Вернуть' }).click();
  await expect(page.getByText('Стул с деревянными ножками')).toBeVisible();

  await page.goto('/help');
  await expect(page.getByRole('heading', { name: 'Помощь' })).toBeVisible();

  await page.goto('/unknown-page-xyz');
  await expect(page.getByRole('heading', { name: 'Эта полка пуста' })).toBeVisible();

  expect(errors).toEqual([]);
});

test('checkout, Stripe mock payment, success polling, cancel + retry pay, and double-click guard', async ({
  page,
  request,
}) => {
  await stubExternalImages(page);
  const errors = trackErrors(page);

  const buyerEmail = `buyer-pay-${Date.now()}@example.com`;
  const password = 'PolkaPayPassword12345!';
  const sellerEmail = `seller-pay-${Date.now()}@example.com`;
  const sellerToken = await registerUserViaApi(request, sellerEmail, password);

  const prodRes = await request.post(`${STOREFRONT_URL}/api/products`, {
    headers: { Authorization: `Bearer ${sellerToken}` },
    data: {
      title: `Тест оплаты ${Date.now()}`,
      price_minor: 2500,
      currency: 'EUR',
      stock: 10,
      active: true,
    },
  });
  expect(prodRes.status()).toBe(201);
  const prod = (await prodRes.json()) as { id: number; title: string };

  const buyerToken = await registerUserViaApi(request, buyerEmail, password);
  await request.put(`${STOREFRONT_URL}/api/cart/items/${prod.id}`, {
    headers: { Authorization: `Bearer ${buyerToken}` },
    data: { quantity: 1 },
  });

  await loginInBrowser(page, buyerEmail, password);
  await page.goto('/cart');
  await expect(page.getByText(prod.title)).toBeVisible();
  await fillAddressForm(page);

  // Перехватываем переход на https://checkout.stripe.mock/pay/... и запоминаем session_id.
  let capturedSessionId: string | null = null;
  let createOrderRequests = 0;
  page.on('request', (req) => {
    if (req.method() === 'POST' && req.url().endsWith('/api/orders')) {
      createOrderRequests += 1;
    }
  });
  await page.route('https://checkout.stripe.mock/**', async (route) => {
    const match = route.request().url().match(/\/pay\/(cs_[A-Za-z0-9_]+)/);
    if (match) capturedSessionId = match[1]!;
    await route.fulfill({ status: 200, contentType: 'text/html', body: '<html><body>Stripe Mock</body></html>' });
  });

  // Двойное нажатие создаёт ровно 1 заказ.
  const payBtn = page.getByRole('button', { name: 'Оформить и оплатить' });
  await payBtn.dblclick();
  await expect.poll(() => capturedSessionId, { timeout: 15_000 }).toBeTruthy();
  expect(createOrderRequests).toBe(1);

  const ordersRes = await request.get(`${STOREFRONT_URL}/api/orders`, {
    headers: { Authorization: `Bearer ${buyerToken}` },
  });
  const ordersData = (await ordersRes.json()) as { items: Array<{ id: number; status: string }>; total: number };
  expect(ordersData.total).toBe(1);
  const orderId = ordersData.items[0]!.id;

  // Адрес не должен попадать в Web Storage.
  await page.goto(`/checkout/cancel?order_id=${orderId}`);
  await expect(page.getByRole('heading', { name: 'Оплата не завершена' })).toBeVisible();
  const storageDump = await page.evaluate(() => ({
    local: Object.keys(window.localStorage),
    session: Object.keys(window.sessionStorage),
  }));
  expect(storageDump.local).toEqual([]);
  expect(storageDump.session).toEqual([]);

  // Повторная оплата со страницы /checkout/cancel.
  capturedSessionId = null;
  await page.getByRole('button', { name: 'Оплатить' }).click();
  await expect.poll(() => capturedSessionId, { timeout: 15_000 }).toBeTruthy();

  // Симулируем успешную оплату через webhook и открываем /checkout/success.
  await completeMockPayment(request, orderId, capturedSessionId!);
  await page.goto(`/checkout/success?order_id=${orderId}`);
  await expect(page.getByRole('heading', { name: `Заказ ${orderId} оплачен` })).toBeVisible({
    timeout: 20_000,
  });

  // Чужой заказ должен показывать «Заказ не найден».
  const strangerEmail = `stranger-${Date.now()}@example.com`;
  await registerUserViaApi(request, strangerEmail, password);
  await page.goto('/profile');
  await page.getByRole('button', { name: 'Выйти', exact: true }).click();
  await loginInBrowser(page, strangerEmail, password);
  await page.goto(`/orders/${orderId}`);
  await expect(page.getByRole('heading', { name: 'Заказ не найден' })).toBeVisible();
  await page.goto(`/checkout/success?order_id=${orderId}`);
  await expect(page.getByRole('heading', { name: 'Заказ не найден' })).toBeVisible();

  expect(errors).toEqual([]);
});

test('cancel paid order with refund flow and seller ship + buyer deliver flow', async ({
  page,
  request,
}) => {
  await stubExternalImages(page);
  const errors = trackErrors(page);

  const password = 'PolkaFlowPassword12345!';
  const sellerToken = await registerUserViaApi(request, `seller-flow-${Date.now()}@example.com`, password);
  const buyerEmail = `buyer-flow-${Date.now()}@example.com`;
  const buyerToken = await registerUserViaApi(request, buyerEmail, password);

  const prodRes = await request.post(`${STOREFRONT_URL}/api/products`, {
    headers: { Authorization: `Bearer ${sellerToken}` },
    data: {
      title: `Товар доставки ${Date.now()}`,
      price_minor: 3100,
      currency: 'EUR',
      stock: 10,
      active: true,
    },
  });
  const prod = (await prodRes.json()) as { id: number };

  const createPaidOrder = async (): Promise<number> => {
    await request.put(`${STOREFRONT_URL}/api/cart/items/${prod.id}`, {
      headers: { Authorization: `Bearer ${buyerToken}` },
      data: { quantity: 1 },
    });
    const orderRes = await request.post(`${STOREFRONT_URL}/api/orders`, {
      headers: {
        Authorization: `Bearer ${buyerToken}`,
        'Idempotency-Key': crypto.randomUUID(),
      },
      data: {
        shipping_address: {
          recipient_name: TEST_ADDRESS.recipient,
          phone: TEST_ADDRESS.phone,
          country_code: 'BG',
          city: TEST_ADDRESS.city,
          postal_code: TEST_ADDRESS.postal,
          address_line1: TEST_ADDRESS.line1,
          address_line2: null,
        },
      },
    });
    expect(orderRes.status()).toBe(201);
    const order = (await orderRes.json()) as { id: number };
    const csRes = await request.post(`${STOREFRONT_URL}/api/orders/${order.id}/checkout-session`, {
      headers: { Authorization: `Bearer ${buyerToken}` },
    });
    expect(csRes.status()).toBe(200);
    const cs = (await csRes.json()) as { session_id: string };
    await completeMockPayment(request, order.id, cs.session_id);

    await expect
      .poll(
        async () => {
          const r = await request.get(`${STOREFRONT_URL}/api/orders/${order.id}`, {
            headers: { Authorization: `Bearer ${buyerToken}` },
          });
          return ((await r.json()) as { status: string }).status;
        },
        { timeout: 20_000 },
      )
      .toBe('paid');
    return order.id;
  };

  const refundOrderId = await createPaidOrder();
  const shipOrderId = await createPaidOrder();

  await loginInBrowser(page, buyerEmail, password);

  // Сценарий 1: отмена оплаченного заказа с подтверждением -> возврат.
  await page.goto(`/orders/${refundOrderId}`);
  await expect(page.getByRole('heading', { name: `Заказ ${refundOrderId}` })).toBeVisible();
  await page.getByRole('button', { name: 'Отменить заказ' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Отменить заказ' }).click();
  await expect(page.getByText(/Возвращаем деньги|Деньги возвращены/).first()).toBeVisible();
  await expect(page.locator('.polka-badge', { hasText: 'Деньги возвращены' })).toBeVisible({
    timeout: 25_000,
  });

  // Сценарий 2: продавец отправляет посылку через API, покупатель нажимает «Получил».
  const shipListRes = await request.get(`${STOREFRONT_URL}/api/seller/shipments?limit=20&offset=0`, {
    headers: { Authorization: `Bearer ${sellerToken}` },
  });
  const shipList = (await shipListRes.json()) as { items: Array<{ id: number; order_id: number }> };
  const targetShipment = shipList.items.find((s) => s.order_id === shipOrderId);
  expect(targetShipment).toBeTruthy();

  const shipActionRes = await request.post(
    `${STOREFRONT_URL}/api/seller/shipments/${targetShipment!.id}/ship`,
    { headers: { Authorization: `Bearer ${sellerToken}` } },
  );
  expect(shipActionRes.status()).toBe(200);

  await page.goto(`/orders/${shipOrderId}`);
  await expect(page.getByRole('button', { name: 'Получил' })).toBeVisible();

  // Проверяем на мобильном 390px, что 3 шага заказа стоят в одну строку
  await page.setViewportSize({ width: 390, height: 844 });
  const stepTops = await page
    .locator('.polka-order-steps .polka-order-step')
    .evaluateAll((els) => els.map((el) => Math.round(el.getBoundingClientRect().top)));
  expect(stepTops).toHaveLength(3);
  expect(stepTops[0]).toBe(stepTops[1]);
  expect(stepTops[1]).toBe(stepTops[2]);
  await page.setViewportSize({ width: 1280, height: 900 });

  await page.getByRole('button', { name: 'Получил' }).click();
  await expect(page.locator('.polka-badge', { hasText: 'Доставлен' }).first()).toBeVisible();

  expect(errors).toEqual([]);
});

test('mobile viewport 390 shows compact header and bottom navigation without console errors', async ({
  browser,
}) => {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
  const page = await context.newPage();
  await stubExternalImages(page);
  const errors = trackErrors(page);

  await page.goto('/');
  await expect(page.getByRole('navigation', { name: 'Разделы' })).toBeVisible();
  await expect(page.getByRole('navigation', { name: 'Быстрые категории' })).toBeVisible();

  // Пункт «Каталог» в нижнем меню открывает новое меню каталога
  const bottomNav = page.getByRole('navigation', { name: 'Разделы' });
  const mobCatalogBtn = bottomNav.getByRole('button', { name: 'Каталог' });
  await mobCatalogBtn.click();
  await expect(mobCatalogBtn).toHaveAttribute('aria-expanded', 'true');
  const menu = page.getByRole('region', { name: 'Меню каталога' });
  await expect(menu).toBeVisible();
  const allProductsLink = menu.getByRole('link', { name: 'Все товары' });
  await allProductsLink.scrollIntoViewIfNeeded();
  await allProductsLink.click();
  await expect(page).toHaveURL(/\/catalog/);
  await expect(mobCatalogBtn).toHaveAttribute('aria-expanded', 'false');

  await bottomNav.getByRole('link', { name: 'Корзина' }).click();
  await expect(page).toHaveURL(/\/login\?returnTo=%2Fcart/);

  expect(errors).toEqual([]);
  await context.close();
});

test('password reset flow via Mailpit strips token and sets Referrer-Policy: no-referrer', async ({
  page,
  request,
}) => {
  await stubExternalImages(page);
  const errors = trackErrors(page);
  const email = `reset-${Date.now()}@example.com`;
  const oldPassword = 'OldPolkaPassword12345!';
  const newPassword = 'NewPolkaPassword98765!';

  const regRes = await request.post(`${STOREFRONT_URL}/api/users`, {
    data: { email, password: oldPassword },
  });
  expect(regRes.status()).toBe(201);

  await page.goto('/forgot-password');
  await page.getByLabel('Email').fill(email);
  await page.getByRole('button', { name: 'Отправить ссылку' }).click();
  await expect(page.getByRole('heading', { name: 'Проверьте почту' })).toBeVisible();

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

  const parsed = new URL(resetUrl!);
  const targetUrl = `${STOREFRONT_URL}${parsed.pathname}${parsed.search}`;

  const docRes = await page.goto(targetUrl);
  expect(docRes?.headers()['referrer-policy']).toBe('no-referrer');
  await expect(page).toHaveURL(/\/reset-password$/);

  await page.getByLabel('Придумайте пароль').fill(newPassword);
  await page.getByRole('button', { name: 'Сохранить пароль' }).click();
  await expect(page.getByRole('heading', { name: 'Пароль изменён' })).toBeVisible();

  await page.getByRole('link', { name: 'Войти' }).click();
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Пароль').fill(newPassword);
  await page.getByRole('button', { name: 'Войти' }).click();
  await expect(page.getByRole('link', { name: 'Профиль' }).first()).toBeVisible();

  expect(errors).toEqual([]);
});

test('gateway port 3000 blocks internal/metrics, enforces CSP, and shares auth rate limits with port 8000', async ({
  request,
}) => {
  const homeRes = await request.get(`${STOREFRONT_URL}/`);
  expect(homeRes.status()).toBe(200);
  const csp = homeRes.headers()['content-security-policy'] ?? '';
  expect(csp).toContain("script-src 'self'");
  expect(csp).not.toContain('unsafe-inline');
  expect(csp).toContain("img-src 'self' https:");

  // Публичный профиль работает без входа на портах 8000 (PROD_GW_80) и 3000 (PROD_GW_3000)
  const prodsRes = await request.get(`${STOREFRONT_URL}/api/products?limit=1`);
  expect(prodsRes.status()).toBe(200);
  const firstProd = ((await prodsRes.json()) as { items: Array<{ seller_id: number }> }).items[0];
  expect(firstProd).toBeTruthy();
  for (const url of [
    `${PROD_GW_80}/users/${firstProd!.seller_id}/profile`,
    `${PROD_GW_80}/api/users/${firstProd!.seller_id}/profile`,
    `${PROD_GW_3000}/api/users/${firstProd!.seller_id}/profile`,
  ]) {
    const profRes = await request.get(url);
    expect(profRes.status(), `Expected 200 for ${url}`).toBe(200);
    const prof = (await profRes.json()) as Record<string, unknown>;
    expect(prof).toHaveProperty('id', firstProd!.seller_id);
    expect(prof).not.toHaveProperty('email');
    expect(prof).not.toHaveProperty('role');
    expect(prof).not.toHaveProperty('status');
  }
  const missingProf = await request.get(`${PROD_GW_3000}/api/users/999999/profile`);
  expect(missingProf.status()).toBe(404);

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

  // Закрытые пути /media/* не должны отдаваться SPA или раскрывать хранилище.
  for (const mediaBadPath of ['/media/unknown.webp', '/media/secret.png', '/api/media/secret.png']) {
    const res = await request.get(`${STOREFRONT_URL}${mediaBadPath}`);
    expect(res.status(), `Expected 404 for ${mediaBadPath}`).toBe(404);
  }
});

const TINY_PNG = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==',
  'base64',
);

test('seller uploads photo & creates product, buyer buys, seller ships, buyer confirms, profile photo persists after F5, foreign edit blocked', async ({
  page,
  request,
}) => {
  await stubExternalImages(page);
  const errors = trackErrors(page);

  const password = 'PolkaSellerPassword123!';
  const sellerEmail = `seller-cab-${Date.now()}@example.com`;
  const buyerEmail = `buyer-cab-${Date.now()}@example.com`;
  const strangerEmail = `stranger-cab-${Date.now()}@example.com`;
  const productTitle = `Лампа продавца ${Date.now()}`;

  await registerUserViaApi(request, sellerEmail, password);
  const buyerToken = await registerUserViaApi(request, buyerEmail, password);
  const strangerToken = await registerUserViaApi(request, strangerEmail, password);

  // Покупатель задаёт имя в профиле (без email для продавца)
  const buyerProfRes = await request.patch(`${STOREFRONT_URL}/api/users/me`, {
    headers: { Authorization: `Bearer ${buyerToken}` },
    data: { display_name: 'Мария Покупатель' },
  });
  expect(buyerProfRes.status()).toBe(200);

  // Продавец входит и загружает своё фото профиля
  await loginInBrowser(page, sellerEmail, password);
  await page.goto('/profile');
  await page.getByTestId('profile-avatar-file-input').setInputFiles({
    name: 'avatar.png',
    mimeType: 'image/png',
    buffer: TINY_PNG,
  });
  await expect(page.getByRole('button', { name: 'Убрать фото' })).toBeVisible();
  await page.getByLabel('Имя').fill('Иван Продавец');
  await page.getByRole('button', { name: 'Сохранить' }).click();
  await expect(page.getByText('Профиль сохранён')).toBeVisible();

  await page.reload();
  const headerPhotoSrc = await page.locator('header .polka-ava-header img').getAttribute('src');
  expect(headerPhotoSrc).toMatch(/^\/media\/[0-9a-f]{32}\.webp$/);

  // Переход по ссылке «Мои товары» из профиля -> создание товара с загруженным фото
  await page.getByRole('link', { name: /Мои товары/ }).click();
  await expect(page).toHaveURL(/\/seller\/products$/);
  await page.getByRole('link', { name: 'Добавить товар' }).click();
  await expect(page).toHaveURL(/\/seller\/products\/new$/);

  await page.getByLabel('Название').fill(productTitle);
  await page.getByLabel('Описание').fill('Ручная работа, тёплый свет.');
  await page.getByLabel('Цена, €').fill('49,95');
  await page.getByLabel('Остаток, шт.').fill('3');
  await page.getByTestId('product-image-file-input').setInputFiles({
    name: 'lamp.png',
    mimeType: 'image/png',
    buffer: TINY_PNG,
  });
  await expect(page.getByLabel('Ссылка на картинку')).toHaveValue(
    /^\/media\/[0-9a-f]{32}\.webp$/,
  );
  const uploadedProductUrl = await page.getByLabel('Ссылка на картинку').inputValue();
  await page.getByRole('button', { name: 'Сохранить товар' }).click();
  await expect(page).toHaveURL(/\/seller\/products$/);
  await expect(page.getByText(productTitle)).toBeVisible();

  // Находим созданный товар через API продавца
  const myProdsRes = await request.get(`${STOREFRONT_URL}/api/users/me/products?limit=20`, {
    headers: {
      Authorization: `Bearer ${await registerOrLoginToken(request, sellerEmail, password)}`,
    },
  });
  const myProds = (await myProdsRes.json()) as {
    items: Array<{ id: number; title: string; image_url: string; price_minor: number }>;
  };
  const created = myProds.items.find((p) => p.title === productTitle);
  expect(created).toBeTruthy();
  expect(created!.image_url).toBe(uploadedProductUrl);
  expect(created!.price_minor).toBe(4995);

  // Покупатель видит товар с /media/<id>.webp и оплачивает заказ
  await request.put(`${STOREFRONT_URL}/api/cart/items/${created!.id}`, {
    headers: { Authorization: `Bearer ${buyerToken}` },
    data: { quantity: 1 },
  });
  const orderRes = await request.post(`${STOREFRONT_URL}/api/orders`, {
    headers: {
      Authorization: `Bearer ${buyerToken}`,
      'Idempotency-Key': crypto.randomUUID(),
    },
    data: {
      shipping_address: {
        recipient_name: TEST_ADDRESS.recipient,
        phone: TEST_ADDRESS.phone,
        country_code: 'BG',
        city: TEST_ADDRESS.city,
        postal_code: TEST_ADDRESS.postal,
        address_line1: TEST_ADDRESS.line1,
        address_line2: null,
      },
    },
  });
  expect(orderRes.status()).toBe(201);
  const order = (await orderRes.json()) as { id: number };
  const csRes = await request.post(`${STOREFRONT_URL}/api/orders/${order.id}/checkout-session`, {
    headers: { Authorization: `Bearer ${buyerToken}` },
  });
  const cs = (await csRes.json()) as { session_id: string };
  await completeMockPayment(request, order.id, cs.session_id);
  await expect
    .poll(
      async () => {
        const r = await request.get(`${STOREFRONT_URL}/api/orders/${order.id}`, {
          headers: { Authorization: `Bearer ${buyerToken}` },
        });
        return ((await r.json()) as { status: string }).status;
      },
      { timeout: 20_000 },
    )
    .toBe('paid');

  // Продавец открывает «Отправления», видит имя покупателя (без email!) и отмечает отправленным с подтверждением
  await page.getByRole('link', { name: 'Отправления' }).click();
  await expect(page).toHaveURL(/\/seller\/shipments$/);
  const card = page.locator('.polka-seller-shipment-card', { hasText: productTitle });
  await expect(card).toBeVisible();
  await expect(card).toContainText('Мария Покупатель');
  await expect(card).not.toContainText(buyerEmail);
  await card.getByRole('button', { name: 'Отметить отправленным' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Отправил' }).click();
  await expect(card.locator('.polka-badge', { hasText: 'В пути' })).toBeVisible();

  // Чужой продавец не может изменить товар (API + UI)
  const strangerPatch = await request.patch(`${STOREFRONT_URL}/api/products/${created!.id}`, {
    headers: { Authorization: `Bearer ${strangerToken}` },
    data: { title: 'Взлом' },
  });
  expect(strangerPatch.status()).toBe(404);

  // Покупатель видит фото товара и подтверждает получение
  await page.goto('/profile');
  await page.getByRole('button', { name: 'Выйти', exact: true }).click();
  await loginInBrowser(page, buyerEmail, password);
  await page.goto(`/products/${created!.id}`);
  await expect(page.locator('.polka-product-gallery img')).toHaveAttribute(
    'src',
    uploadedProductUrl,
  );
  await page.goto(`/orders/${order.id}`);
  await page.getByRole('button', { name: 'Получил' }).click();
  await expect(page.locator('.polka-badge', { hasText: 'Доставлен' }).first()).toBeVisible();

  // Чужой пользователь видит «Товар не найден» на /seller/products/:id/edit
  await page.goto(`/seller/products/${created!.id}/edit`);
  await expect(page.getByRole('heading', { name: 'Товар не найден' })).toBeVisible();

  // Мобильная проверка 390px для кабинета продавца
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/seller/products');
  await expect(page.getByRole('heading', { name: 'Продажи' })).toBeVisible();
  await page.getByRole('link', { name: 'Отправления' }).click();
  await expect(page).toHaveURL(/\/seller\/shipments$/);
  await page.setViewportSize({ width: 1280, height: 900 });

  expect(errors).toEqual([]);
});

async function registerOrLoginToken(
  request: APIRequestContext,
  email: string,
  password: string,
): Promise<string> {
  const loginRes = await request.post(`${STOREFRONT_URL}/api/auth/login`, {
    data: { email, password },
  });
  expect(loginRes.status()).toBe(200);
  const data = (await loginRes.json()) as { access_token: string };
  return data.access_token;
}

function readDemoAdminPassword(): string {
  const credsPath = process.env.DEMO_CREDENTIALS_PATH;
  if (!credsPath) {
    throw new Error('DEMO_CREDENTIALS_PATH is not set');
  }
  const raw = JSON.parse(fs.readFileSync(credsPath, 'utf-8')) as Record<string, string>;
  const pw = raw['admin@demo.example.com'];
  if (!pw) {
    throw new Error('Missing admin@demo.example.com in DEMO_CREDENTIALS_PATH');
  }
  return pw;
}

async function maybeShot(page: Page, filename: string): Promise<void> {
  const dir = process.env.CAPTURE_SCREENSHOTS_DIR;
  if (!dir) return;
  fs.mkdirSync(dir, { recursive: true });
  await page.screenshot({ path: `${dir}/${filename}`, fullPage: true });
}

test('icons, webmanifest, CSP, and per-page titles work on port 3000', async ({
  page,
  request,
}) => {
  await stubExternalImages(page);
  const errors = trackErrors(page);

  const iconChecks: ReadonlyArray<{ path: string; typeRe: RegExp }> = [
    { path: '/favicon.ico', typeRe: /icon|octet-stream/i },
    { path: '/favicon.svg', typeRe: /image\/svg\+xml/i },
    { path: '/apple-touch-icon.png', typeRe: /image\/png/i },
    { path: '/icon-192.png', typeRe: /image\/png/i },
    { path: '/icon-512.png', typeRe: /image\/png/i },
    { path: '/icon-maskable-512.png', typeRe: /image\/png/i },
    { path: '/site.webmanifest', typeRe: /application\/manifest\+json/i },
  ];

  for (const item of iconChecks) {
    const res = await request.get(`${STOREFRONT_URL}${item.path}`);
    expect(res.status(), item.path).toBe(200);
    const ct = res.headers()['content-type'] ?? '';
    expect(ct, item.path).toMatch(item.typeRe);
    const csp = res.headers()['content-security-policy'] ?? '';
    expect(csp, `${item.path} CSP`).toContain("default-src 'self'");
    expect(csp, `${item.path} CSP script`).toContain("script-src 'self'");
  }

  const manifestRes = await request.get(`${STOREFRONT_URL}/site.webmanifest`);
  const manifest = (await manifestRes.json()) as {
    name: string;
    lang: string;
    theme_color: string;
    background_color: string;
    icons: Array<{ src: string; purpose?: string }>;
  };
  expect(manifest.name).toBe('Полка');
  expect(manifest.lang).toBe('ru');
  expect(manifest.theme_color).toBe('#0B7A43');
  expect(manifest.background_color).toBe('#FFFFFF');
  expect(manifest.icons.some((i) => i.src === '/icon-192.png')).toBe(true);
  expect(manifest.icons.some((i) => i.src === '/icon-512.png')).toBe(true);
  expect(
    manifest.icons.some((i) => i.src === '/icon-maskable-512.png' && i.purpose === 'maskable'),
  ).toBe(true);

  await page.goto('/');
  await expect(page).toHaveTitle('Полка');
  await expect(page.locator('meta[name="theme-color"]')).toHaveAttribute('content', '#0B7A43');
  await expect(page.locator('meta[name="description"]')).toHaveAttribute('content', /Полка/);

  await page.goto('/collections/home');
  await page.getByRole('link', { name: 'Стул с деревянными ножками' }).first().click();
  await expect(page).toHaveTitle('Стул с деревянными ножками | Полка');

  const email = `title-${Date.now()}@example.com`;
  const password = 'PolkaTitlePassword123!';
  await registerUserViaApi(request, email, password);
  await loginInBrowser(page, email, password);
  await page.goto('/cart');
  await expect(page).toHaveTitle('Корзина | Полка');

  expect(errors).toEqual([]);
});

test('admin access guards, unpaid shipment isolation, cancelled paid shipment, and country name', async ({
  page,
  request,
}) => {
  await stubExternalImages(page);
  const errors = trackErrors(page);

  // Guest visiting /admin is redirected to /login
  await page.goto('/admin');
  await expect(page).toHaveURL(/\/login\?returnTo=%2Fadmin/);

  const suffix = `${Date.now()}-${Math.random().toString(16).slice(2, 6)}`;
  const password = 'PolkaAccessPassword123!';
  const sellerEmail = `ship-seller-${suffix}@example.com`;
  const buyerEmail = `ship-buyer-${suffix}@example.com`;
  const sellerToken = await registerUserViaApi(request, sellerEmail, password);
  const buyerToken = await registerUserViaApi(request, buyerEmail, password);

  // Ordinary customer sees regular 404 on /admin and fires zero /api/admin/* requests
  const adminRequests: string[] = [];
  page.on('request', (req) => {
    if (req.url().includes('/api/admin/')) adminRequests.push(req.url());
  });
  await loginInBrowser(page, sellerEmail, password);
  await expect(page.getByRole('link', { name: 'Админка' })).toHaveCount(0);
  await page.goto('/admin');
  await expect(page.getByRole('heading', { name: 'Эта полка пуста' })).toBeVisible();
  expect(adminRequests).toEqual([]);

  // Seller creates a product; buyer creates an UNPAID order
  const prodRes = await request.post(`${STOREFRONT_URL}/api/products`, {
    headers: { Authorization: `Bearer ${sellerToken}` },
    data: {
      title: `Светильник ${suffix}`,
      description: 'Проверка видимости отправлений',
      image_url: null,
      price_minor: 4500,
      currency: 'EUR',
      stock: 5,
      active: true,
      category_id: null,
    },
  });
  expect(prodRes.status()).toBe(201);
  const product = (await prodRes.json()) as { id: number; title: string };

  await request.put(`${STOREFRONT_URL}/api/cart/items/${product.id}`, {
    headers: { Authorization: `Bearer ${buyerToken}` },
    data: { quantity: 1 },
  });
  const orderRes = await request.post(`${STOREFRONT_URL}/api/orders`, {
    headers: {
      Authorization: `Bearer ${buyerToken}`,
      'Idempotency-Key': crypto.randomUUID(),
    },
    data: {
      shipping_address: {
        recipient_name: TEST_ADDRESS.recipient,
        phone: TEST_ADDRESS.phone,
        country_code: 'BG',
        city: TEST_ADDRESS.city,
        postal_code: TEST_ADDRESS.postal,
        address_line1: TEST_ADDRESS.line1,
        address_line2: null,
      },
    },
  });
  expect(orderRes.status()).toBe(201);
  const order = (await orderRes.json()) as {
    id: number;
    shipments: Array<{ id: number }>;
  };
  const shipmentId = order.shipments[0]!.id;

  // Unpaid order is NOT in seller list/total and returns 404 by id
  const unpaidListRes = await request.get(`${STOREFRONT_URL}/api/seller/shipments`, {
    headers: { Authorization: `Bearer ${sellerToken}` },
  });
  expect(unpaidListRes.status()).toBe(200);
  const unpaidList = (await unpaidListRes.json()) as { total: number; items: unknown[] };
  expect(unpaidList.total).toBe(0);
  expect(unpaidList.items).toEqual([]);

  const unpaidDetailRes = await request.get(
    `${STOREFRONT_URL}/api/seller/shipments/${shipmentId}`,
    { headers: { Authorization: `Bearer ${sellerToken}` } },
  );
  expect(unpaidDetailRes.status()).toBe(404);

  await page.goto('/seller/shipments');
  await expect(page.getByText('Здесь пока пусто.')).toBeVisible();

  // After payment, shipment appears with country name "Болгария" (not BG)
  const csRes = await request.post(`${STOREFRONT_URL}/api/orders/${order.id}/checkout-session`, {
    headers: { Authorization: `Bearer ${buyerToken}` },
  });
  const cs = (await csRes.json()) as { session_id: string };
  await completeMockPayment(request, order.id, cs.session_id);
  await expect
    .poll(
      async () => {
        const r = await request.get(`${STOREFRONT_URL}/api/orders/${order.id}`, {
          headers: { Authorization: `Bearer ${buyerToken}` },
        });
        return ((await r.json()) as { status: string }).status;
      },
      { timeout: 20_000 },
    )
    .toBe('paid');

  await page.reload();
  const paidCard = page.locator('.polka-seller-shipment-card', { hasText: product.title });
  await expect(paidCard).toBeVisible();
  await expect(paidCard).toContainText('Болгария');
  await expect(paidCard).not.toContainText(', BG,');
  await maybeShot(page, 'seller-shipments-desktop.png');
  await page.setViewportSize({ width: 390, height: 844 });
  await maybeShot(page, 'seller-shipments-phone.png');
  await page.setViewportSize({ width: 1280, height: 900 });

  // Cancel paid order -> shipment stays in history as "Заказ отменён" without PII or ship button
  const cancelRes = await request.post(`${STOREFRONT_URL}/api/orders/${order.id}/cancel`, {
    headers: { Authorization: `Bearer ${buyerToken}` },
  });
  expect(cancelRes.status()).toBe(200);
  await page.reload();
  const cancelledCard = page.locator('.polka-seller-shipment-card', { hasText: product.title });
  await expect(cancelledCard).toContainText('Заказ отменён');
  await expect(cancelledCard).not.toContainText(TEST_ADDRESS.phone);
  await expect(cancelledCard).not.toContainText(TEST_ADDRESS.line1);
  await expect(cancelledCard.getByRole('button', { name: 'Отметить отправленным' })).toHaveCount(0);

  expect(errors).toEqual([]);
});

test('admin manages users, categories, and failed refund retry on desktop and 390px phone', async ({
  page,
  browser,
  request,
}) => {
  await stubExternalImages(page);
  const errors = trackErrors(page);
  const adminEmail = 'admin@demo.example.com';
  const adminPassword = readDemoAdminPassword();

  const suffix = `${Date.now()}-${Math.random().toString(16).slice(2, 6)}`;
  const targetPassword = 'PolkaTargetPassword123!';
  const targetEmail = `mod-target-${suffix}@example.com`;
  const buyerEmail = `ref-buyer-${suffix}@example.com`;
  const sellerEmail = `ref-seller-${suffix}@example.com`;
  await registerUserViaApi(request, targetEmail, targetPassword);
  const buyerToken = await registerUserViaApi(request, buyerEmail, targetPassword);
  const sellerToken = await registerUserViaApi(request, sellerEmail, targetPassword);

  // Prepare a failed refund via Stripe mock
  const prodRes = await request.post(`${STOREFRONT_URL}/api/products`, {
    headers: { Authorization: `Bearer ${sellerToken}` },
    data: {
      title: `Возвратный товар ${suffix}`,
      description: 'Проверка ручного повтора возврата',
      image_url: null,
      price_minor: 6400,
      currency: 'EUR',
      stock: 3,
      active: true,
      category_id: null,
    },
  });
  expect(prodRes.status()).toBe(201);
  const prod = (await prodRes.json()) as { id: number };
  await request.put(`${STOREFRONT_URL}/api/cart/items/${prod.id}`, {
    headers: { Authorization: `Bearer ${buyerToken}` },
    data: { quantity: 1 },
  });
  const ordRes = await request.post(`${STOREFRONT_URL}/api/orders`, {
    headers: {
      Authorization: `Bearer ${buyerToken}`,
      'Idempotency-Key': crypto.randomUUID(),
    },
    data: {
      shipping_address: {
        recipient_name: TEST_ADDRESS.recipient,
        phone: TEST_ADDRESS.phone,
        country_code: 'BG',
        city: TEST_ADDRESS.city,
        postal_code: TEST_ADDRESS.postal,
        address_line1: TEST_ADDRESS.line1,
        address_line2: null,
      },
    },
  });
  expect(ordRes.status()).toBe(201);
  const order = (await ordRes.json()) as { id: number };
  const csRes = await request.post(`${STOREFRONT_URL}/api/orders/${order.id}/checkout-session`, {
    headers: { Authorization: `Bearer ${buyerToken}` },
  });
  const cs = (await csRes.json()) as { session_id: string };
  await completeMockPayment(request, order.id, cs.session_id);
  await expect
    .poll(
      async () => {
        const r = await request.get(`${STOREFRONT_URL}/api/orders/${order.id}`, {
          headers: { Authorization: `Bearer ${buyerToken}` },
        });
        return ((await r.json()) as { status: string }).status;
      },
      { timeout: 20_000 },
    )
    .toBe('paid');

  await request.post(`${STRIPE_MOCK_URL}/_control`, {
    data: { next_refund_status: 'failed' },
  });
  const cancelRes = await request.post(`${STOREFRONT_URL}/api/orders/${order.id}/cancel`, {
    headers: { Authorization: `Bearer ${buyerToken}` },
  });
  expect(cancelRes.status()).toBe(200);

  const adminToken = await registerOrLoginToken(request, adminEmail, adminPassword);
  await expect
    .poll(
      async () => {
        const r = await request.get(`${STOREFRONT_URL}/api/admin/refunds`, {
          headers: { Authorization: `Bearer ${adminToken}` },
        });
        if (r.status() !== 200) return null;
        const body = (await r.json()) as {
          items: Array<{ order_id: number; status: string }>;
        };
        const found = body.items.find((it) => it.order_id === order.id);
        return found?.status ?? null;
      },
      { timeout: 25_000 },
    )
    .toBe('failed');

  // Admin logs in and opens /admin
  await loginInBrowser(page, adminEmail, adminPassword);
  await page.getByRole('link', { name: 'Админка' }).click();
  await expect(page).toHaveURL(/\/admin$/);
  await expect(page.getByRole('heading', { name: 'Требует внимания' })).toBeVisible();
  await expect(page.getByRole('heading', { name: `Заказ ${order.id}` })).toBeVisible();
  await maybeShot(page, 'admin-home-desktop.png');

  // 1) Users: search -> block -> verify blocked login -> unblock -> verify login works
  await page.getByRole('link', { name: 'Пользователи' }).click();
  await expect(page).toHaveURL(/\/admin\/users/);
  await page.getByLabel('Поиск по email').fill(targetEmail);
  const userRow = page.locator('tr', { hasText: targetEmail });
  await expect(userRow).toBeVisible();
  await maybeShot(page, 'admin-users-desktop.png');

  await userRow.getByRole('button', { name: 'Открыть' }).click();
  await page.getByRole('button', { name: 'Заблокировать' }).click();
  const blockDialog = page.getByRole('dialog', { name: new RegExp(`Заблокировать ${targetEmail}`) });
  await blockDialog.getByLabel('Причина').fill('Проверка блокировки в E2E');
  await blockDialog.getByRole('button', { name: 'Заблокировать' }).click();
  await expect(page.getByText(`Заблокирован: ${targetEmail}`)).toBeVisible();

  const secondCtx = await browser.newContext();
  const secondPage = await secondCtx.newPage();
  await stubExternalImages(secondPage);
  await secondPage.goto(`${STOREFRONT_URL}/login`);
  await secondPage.getByLabel('Email').fill(targetEmail);
  await secondPage.getByLabel('Пароль').fill(targetPassword);
  await secondPage.getByRole('button', { name: 'Войти' }).click();
  await expect(secondPage.getByRole('alert')).toContainText('Этот аккаунт заблокирован.');

  await page.getByRole('button', { name: 'Разблокировать' }).click();
  const unblockDialog = page.getByRole('dialog', {
    name: new RegExp(`Разблокировать ${targetEmail}`),
  });
  await unblockDialog.getByRole('button', { name: 'Разблокировать' }).click();
  await expect(page.getByText(`Разблокирован: ${targetEmail}`)).toBeVisible();
  await page.getByRole('button', { name: 'Закрыть карточку' }).click();

  await secondPage.getByRole('button', { name: 'Войти' }).click();
  await expect(secondPage.getByRole('link', { name: 'Профиль' }).first()).toBeVisible();
  await secondCtx.close();

  // 2) Categories: create -> visible in catalog menu -> delete
  const newCatName = `Сад-${suffix.slice(-4)}`;
  await page.getByRole('link', { name: 'Категории' }).click();
  await expect(page).toHaveURL(/\/admin\/categories/);
  await page.getByLabel('Новая категория').fill(newCatName);
  await page.getByRole('button', { name: 'Добавить' }).click();
  await expect(page.getByText(newCatName, { exact: true })).toBeVisible();
  await maybeShot(page, 'admin-categories-desktop.png');

  await page.getByRole('link', { name: 'Вернуться в магазин' }).click();
  await expect(page).toHaveURL(/\/$/);
  await page.locator('header .polka-catalog-btn').click();
  await expect(
    page.getByRole('region', { name: 'Меню каталога' }).getByRole('link', { name: newCatName }),
  ).toBeVisible();

  await page.goto('/admin/categories');
  await page.getByRole('button', { name: `Удалить: ${newCatName}` }).click();
  const delDialog = page.getByRole('dialog', { name: 'Удалить категорию?' });
  await delDialog.getByRole('button', { name: 'Удалить' }).click();
  await expect(page.getByText(`Удалена: ${newCatName}`)).toBeVisible();

  // 3) Refunds: view failed refund -> retry via Stripe mock -> succeeds
  await page.getByRole('link', { name: 'Возвраты' }).click();
  await expect(page).toHaveURL(/\/admin\/refunds/);
  const refundCard = page.locator('.polka-admin-refund-card', {
    hasText: `Заказ ${order.id}`,
  });
  await expect(refundCard).toBeVisible();
  await expect(refundCard.locator('.polka-admin-raw-code').first()).toBeVisible();
  await maybeShot(page, 'admin-refunds-desktop.png');

  // 390px phone viewport check across all 4 admin sections
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/admin');
  await expect(page.getByRole('heading', { name: 'Требует внимания' })).toBeVisible();
  await maybeShot(page, 'admin-home-phone.png');
  await page.goto(`/admin/users?email=${encodeURIComponent(targetEmail)}`);
  await expect(page.getByRole('heading', { name: 'Пользователи' })).toBeVisible();
  const mobileUserEmail = page.locator('.polka-admin-user-email', { hasText: targetEmail });
  await expect(mobileUserEmail).toBeVisible();
  const usersOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth + 1,
  );
  expect(usersOverflow).toBe(false);
  await maybeShot(page, 'admin-users-phone.png');
  await page.goto('/admin/categories');
  await expect(page.getByRole('heading', { name: 'Категории' })).toBeVisible();
  await maybeShot(page, 'admin-categories-phone.png');
  await page.goto('/admin/refunds');
  await expect(page.getByRole('heading', { name: 'Возвраты' })).toBeVisible();
  await maybeShot(page, 'admin-refunds-phone.png');
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth + 1,
  );
  expect(overflow).toBe(false);
  await page.setViewportSize({ width: 1280, height: 900 });

  // Retry failed refund -> succeeds via Stripe mock and leaves "Требуют внимания" empty
  const refundCard2 = page.locator('.polka-admin-refund-card', {
    hasText: `Заказ ${order.id}`,
  });
  await refundCard2.getByRole('button', { name: 'Вернуть деньги ещё раз' }).click();
  const retryDialog = page.getByRole('dialog', {
    name: new RegExp(`Вернуть деньги ещё раз по заказу ${order.id}`),
  });
  await retryDialog.getByLabel('Почему повторяем').fill('Повтор после временного сбоя');
  await retryDialog.getByRole('button', { name: 'Вернуть деньги ещё раз' }).click();
  await expect(
    page.getByText(new RegExp(`Возврат по заказу ${order.id}`)),
  ).toBeVisible();
  await expect(page.getByText('Возвратов, требующих внимания, сейчас нет.')).toBeVisible();
  await expect(
    page.locator('.polka-admin-refund-card', { hasText: `Заказ ${order.id}` }),
  ).toHaveCount(0);

  // Switch to "Все возвраты" -> resolved refund stays with "Выполнен" badge and history
  await page.getByRole('button', { name: 'Все возвраты' }).click();
  const resolvedCard = page.locator('.polka-admin-refund-card', {
    hasText: `Заказ ${order.id}`,
  });
  await expect(resolvedCard.locator('.polka-badge', { hasText: 'Выполнен' })).toBeVisible();
  await expect(
    resolvedCard.getByRole('button', { name: 'Вернуть деньги ещё раз' }),
  ).toHaveCount(0);
  await expect
    .poll(
      async () => {
        const r = await request.get(`${STOREFRONT_URL}/api/orders/${order.id}`, {
          headers: { Authorization: `Bearer ${buyerToken}` },
        });
        return ((await r.json()) as { status: string }).status;
      },
      { timeout: 20_000 },
    )
    .toBe('refunded');

  expect(errors.filter((e) => !e.includes('status of 403'))).toEqual([]);
});

test('favorites, reviews with emoji & XSS safety, search history, seller delete, and photo upload', async ({
  page,
  request,
}) => {
  await stubExternalImages(page);
  const errors = trackErrors(page);
  const suffix = `${Date.now()}-${Math.random().toString(16).slice(2, 6)}`;
  const password = 'PolkaReviewsPassword123!';
  const sellerEmail = `rev-seller-${suffix}@example.com`;
  const buyerEmail = `rev-buyer-${suffix}@example.com`;
  await registerUserViaApi(request, sellerEmail, password);
  await registerUserViaApi(request, buyerEmail, password);

  const title = `Лампа отзывов ${suffix}`;
  // 1) Seller uploads photo and creates product
  await loginInBrowser(page, sellerEmail, password);
  await page.goto('/seller/products/new');
  await page.getByLabel('Название').fill(title);
  await page.getByLabel('Цена, €').fill('49,00');
  await page.getByLabel('Остаток, шт.').fill('5');
  await page.getByTestId('product-image-file-input').setInputFiles({
    name: 'lamp.png',
    mimeType: 'image/png',
    buffer: TINY_PNG,
  });
  await expect(page.getByLabel('Ссылка на картинку')).toHaveValue(
    /^\/media\/[0-9a-f]{32}\.webp$/,
  );
  await page.getByRole('button', { name: 'Сохранить товар' }).click();
  await expect(page).toHaveURL(/\/seller\/products$/);
  await expect(page.getByText(title)).toBeVisible();

  // Logout seller and login buyer
  await page.goto('/profile');
  await page.getByRole('button', { name: 'Выйти', exact: true }).click();
  await expect(page).toHaveURL(/\/login/);
  await loginInBrowser(page, buyerEmail, password);

  // 2) Search history persists after F5, delete one item, clear
  const searchInput = page.getByLabel('Поиск товаров');
  await searchInput.fill('лампа');
  await searchInput.press('Enter');
  await expect(page).toHaveURL(/\/search\?q=/);
  await page.reload();
  await expect(
    page.locator('header .polka-account-nav').getByRole('link', { name: 'Профиль' }),
  ).toBeVisible();
  const searchAfterReload = page.getByLabel('Поиск товаров');
  await searchAfterReload.fill('');
  await searchAfterReload.focus();
  const histRegion = page.getByRole('region', { name: 'История поиска' });
  await expect(histRegion).toBeVisible();
  await expect(histRegion.getByRole('button', { name: 'лампа', exact: true })).toBeVisible();
  await page.waitForTimeout(250);
  await maybeShot(page, 'search-history-1280.png');
  await histRegion.getByRole('button', { name: 'Убрать из истории: лампа' }).click();
  await expect(histRegion).not.toBeVisible();

  // 3) Find created product, save via heart, verify badge & /favorites after F5
  await searchAfterReload.fill(title);
  await searchAfterReload.press('Enter');
  const card = page.locator('.polka-card', { hasText: title });
  await expect(card).toBeVisible();
  await page.waitForTimeout(500);
  await maybeShot(page, 'catalog-1280.png');
  await card.locator('.polka-heart-btn').click();
  await expect(card.locator('.polka-heart-btn')).toHaveAttribute('aria-pressed', 'true');
  await page.reload();
  await page.locator('header .polka-account-nav').getByRole('link', { name: /Избранное/ }).click();
  await expect(page).toHaveURL(/\/favorites$/);
  await expect(page.locator('.polka-card', { hasText: title })).toBeVisible();
  await page.waitForTimeout(500);
  await maybeShot(page, 'favorites-1280.png');

  // 4) Product page: leave review with emoji & HTML -> verify XSS blocked -> edit -> delete
  await page.locator('.polka-card', { hasText: title }).locator('.polka-card-title').click();
  await expect(page).toHaveURL(/\/products\/\d+/);
  const reviewsSection = page.locator('#reviews');
  await reviewsSection.getByRole('radio', { name: '4 из 5, хорошо' }).click();
  const xssPayload = '<img src=x onerror="window.__polkaXss=1"><b>Отлично</b>';
  await reviewsSection.getByLabel('Комментарий').fill(xssPayload);
  await reviewsSection.getByRole('button', { name: 'Смайлики' }).click();
  await page.waitForTimeout(250);
  await maybeShot(page, 'review-form-1280.png');
  await page.getByRole('dialog', { name: 'Выбор смайлика' }).getByRole('button', { name: '🔥' }).click();
  await reviewsSection.getByRole('button', { name: 'Отправить' }).click();
  await expect(page.getByText('Спасибо за отзыв')).toBeVisible();
  await expect(reviewsSection.locator('.polka-reviews-avg')).toHaveText('4,0');
  await expect(reviewsSection.getByText(`${xssPayload}🔥`)).toBeVisible();
  const xssRan = await page.evaluate(() => Boolean((window as { __polkaXss?: unknown }).__polkaXss));
  expect(xssRan).toBe(false);

  // Edit review: 4 -> 2 => average updates to 2,0
  await reviewsSection.getByRole('button', { name: 'Изменить' }).click();
  await reviewsSection.getByRole('radio', { name: '2 из 5, так себе' }).click();
  await reviewsSection.getByRole('button', { name: 'Сохранить' }).click();
  await expect(reviewsSection.locator('.polka-reviews-avg')).toHaveText('2,0');

  // Delete review -> average disappears
  await reviewsSection.getByRole('button', { name: 'Удалить' }).click();
  await page.getByRole('dialog', { name: 'Удалить отзыв?' }).getByRole('button', { name: 'Удалить' }).click();
  await expect(page.getByText('Отзыв удалён')).toBeVisible();
  await expect(reviewsSection.getByText('Отзывов пока нет. Будьте первым.')).toBeVisible();

  // 5) Seller deletes product via "Удалить" modal -> appears under "Удалённые"
  await page.goto('/profile');
  await page.getByRole('button', { name: 'Выйти', exact: true }).click();
  await expect(page).toHaveURL(/\/login/);
  await loginInBrowser(page, sellerEmail, password);
  await page.goto('/seller/products');
  const row = page.locator('tr', { hasText: title });
  await row.getByRole('button', { name: 'Удалить' }).click();
  const delModal = page.getByRole('dialog', { name: 'Удалить товар?' });
  await expect(delModal).toBeVisible();
  await maybeShot(page, 'seller-delete-1280.png');
  await delModal.getByRole('button', { name: 'Удалить' }).click();
  await expect(page.getByText('Товар удалён')).toBeVisible();
  await page.getByRole('button', { name: 'Удалённые' }).click();
  await expect(page.locator('tr', { hasText: title }).getByText('Удалён', { exact: true })).toBeVisible();

  expect(errors).toEqual([]);
});

test('mobile 390px favorites, search history, and review form without overflow or console errors', async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await stubExternalImages(page);
  const errors = trackErrors(page);
  const suffix = `${Date.now()}-${Math.random().toString(16).slice(2, 6)}`;
  const buyerEmail = `mob-fav-${suffix}@example.com`;
  const password = 'PolkaMobilePassword123!';
  await registerUserViaApi(request, buyerEmail, password);

  await loginInBrowser(page, buyerEmail, password);
  await page.goto('/catalog');
  const firstCard = page.locator('.polka-card').first();
  await expect(firstCard).toBeVisible();
  await page.waitForTimeout(500);
  await maybeShot(page, 'catalog-390.png');

  await firstCard.locator('.polka-heart-btn').click();
  await expect(page.locator('.polka-mobile-fav-link')).toBeVisible();
  await page.locator('.polka-mobile-fav-link').click();
  await expect(page).toHaveURL(/\/favorites$/);
  await page.waitForTimeout(500);
  await maybeShot(page, 'favorites-390.png');

  const mobSearch = page.getByLabel('Поиск товаров');
  await mobSearch.fill('лампа');
  await mobSearch.press('Enter');
  await expect(page).toHaveURL(/\/search\?q=/);
  await page.getByLabel('Поиск товаров').fill('');
  await page.getByLabel('Поиск товаров').focus();
  await expect(page.getByRole('region', { name: 'История поиска' })).toBeVisible();
  await page.waitForTimeout(250);
  await maybeShot(page, 'search-history-390.png');
  await page.keyboard.press('Escape');

  await page.goto('/favorites');
  await expect(page.locator('.polka-card').first()).toBeVisible();
  await page.locator('.polka-card').first().locator('.polka-card-title').click();
  await expect(page.locator('#reviews')).toBeVisible();
  await page.locator('#reviews').getByRole('button', { name: 'Смайлики' }).click();
  await page.waitForTimeout(250);
  await maybeShot(page, 'review-form-390.png');
  await page.keyboard.press('Escape');

  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth + 1,
  );
  expect(overflow).toBe(false);
  expect(errors).toEqual([]);
});
