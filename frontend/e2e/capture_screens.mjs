import { chromium } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';

const BASE_URL = process.env.STOREFRONT_URL ?? 'http://127.0.0.1:58300';
const OUT_DIR = process.env.SCREENS_OUT_DIR ?? '/tmp/polka-screens';

fs.mkdirSync(OUT_DIR, { recursive: true });

const VIEWPORTS = [
  { name: 'desktop', width: 1280, height: 900 },
  { name: 'phone', width: 390, height: 844 },
];

async function capture(page, name, vpName) {
  await page.waitForLoadState('networkidle', { timeout: 4000 }).catch(() => {});
  await page.waitForTimeout(350);
  await page.screenshot({
    path: path.join(OUT_DIR, `${name}-${vpName}.png`),
    fullPage: true,
  });
}

const browser = await chromium.launch();

try {
  for (const vp of VIEWPORTS) {
    const context = await browser.newContext({
      viewport: { width: vp.width, height: vp.height },
    });
    const page = await context.newPage();

    // Find a real product id from the catalog API for the product page screenshot.
    const prodsRes = await page.request.get(`${BASE_URL}/api/products?limit=5`);
    const prods = await prodsRes.json();
    const firstId = prods.items?.[0]?.id ?? 1;

    const routes = [
      ['home', '/'],
      ['catalog', '/catalog'],
      ['product', `/products/${firstId}`],
      ['collection-home', '/collections/home'],
      ['collection-sound', '/collections/sound'],
      ['collection-travel', '/collections/travel'],
      ['login', '/login'],
      ['register', '/register'],
      ['forgot-password', '/forgot-password'],
      ['reset-password', '/reset-password?token=demo-visual-token'],
      ['help', '/help'],
      ['search-empty', '/search?q=велосипед'],
      ['not-found', '/does-not-exist-404'],
    ];

    for (const [name, route] of routes) {
      await page.goto(`${BASE_URL}${route}`);
      await capture(page, name, vp.name);
    }

    // Register a temporary visual user to capture /profile.
    const email = `visual-${vp.name}-${Date.now()}@example.com`;
    await page.goto(`${BASE_URL}/register`);
    await page.getByLabel('Email').fill(email);
    await page.getByLabel('Придумайте пароль').fill('VisualScreenshotPass123!');
    await page.getByRole('button', { name: 'Создать аккаунт' }).click();
    await page.waitForURL(`${BASE_URL}/`);
    await page.goto(`${BASE_URL}/profile`);
    await capture(page, 'profile', vp.name);

    await context.close();
  }
  console.log(`Screenshots saved to ${OUT_DIR}`);
} finally {
  await browser.close();
}
