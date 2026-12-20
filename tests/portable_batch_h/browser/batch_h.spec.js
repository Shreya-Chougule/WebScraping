const { test, expect } = require('@playwright/test');
const fs = require('node:fs');

const accountsPath = process.env.SCRAPESCOUT_H_USERS_FILE;
if (!accountsPath) throw new Error('SCRAPESCOUT_H_USERS_FILE is required');
const accounts = JSON.parse(fs.readFileSync(accountsPath, 'utf8'));
const apiBase = process.env.SCRAPESCOUT_BACKEND_URL;
const knownNetworkFailures = [];

async function signIn(page, account) {
  await page.goto('/');
  await page.getByLabel('Email address').fill(account.email);
  await page.getByLabel('Password', { exact: true }).fill(account.password);
  await page.getByRole('button', { name: 'Access Workspace' }).click();
  await expect(page.getByRole('navigation', { name: 'Primary navigation' })).toBeVisible();
  await expect(page.getByText(account.email, { exact: false })).toHaveCount(0);
}

async function backendToken(page, account) {
  const response = await page.request.post(`${apiBase}/auth/login`, {
    data: { email: account.email, password: account.password },
  });
  expect(response.status()).toBe(200);
  return (await response.json()).access_token;
}

test.beforeEach(async ({ page }) => {
  page.on('requestfailed', (request) => {
    const url = request.url();
    if (url.startsWith(apiBase) || url.startsWith(process.env.SCRAPESCOUT_SUPABASE_PROXY_URL)) {
      knownNetworkFailures.push(`${request.method()} ${new URL(url).pathname}: ${request.failure()?.errorText || 'failed'}`);
    }
  });
  page.on('console', (message) => {
    if (message.type() === 'error') knownNetworkFailures.push(`console: ${message.text().slice(0, 200)}`);
  });
});

test('authenticated integrated browser journeys, role boundaries, assistant and restart persistence', async ({ page, browser }) => {
  const admin = accounts['agent-admin-a@example.test'];
  await signIn(page, admin);
  await expect(page.getByText(/Dashboard/i).first()).toBeVisible();

  await page.getByRole('button', { name: 'Projects', exact: true }).click();
  await expect(page.locator('section[aria-label="Project Workspace"]')).toBeVisible();
  const projectModules = [
    'Discovery & All Projects', 'Private Discovery Intake', 'Qualified Leads', 'Assignments',
    'Outreach & Communication', 'Follow-ups & Escalations', 'Deal Pipeline',
    'Proposals & Negotiation', 'Sources & Platforms', 'Scraping Activity',
  ];
  for (const title of projectModules) {
    const card = page.getByRole('button', { name: `Open ${title}` });
    await expect(card).toBeVisible();
    await card.click();
    await expect(page.getByRole('navigation', { name: 'Breadcrumb' })).toBeVisible();
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
    await page.getByRole('button', { name: /Back to Project Workspace/i }).click();
    await expect(page.locator('section[aria-label="Project Workspace"]')).toBeVisible();
  }

  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  await expect(page.locator('section[aria-label="Settings workspace"]')).toBeVisible();
  for (const title of ['Account Management', 'Team Management', 'Company Knowledge Base',
    'Automation Settings', 'Scheduler Configuration']) {
    const card = page.getByRole('button', { name: `Open ${title}` });
    await expect(card).toBeVisible();
    await card.click();
    await expect(page.getByRole('navigation', { name: 'Breadcrumb' })).toBeVisible();
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
    await page.getByRole('button', { name: /Back to Settings/i }).click();
    await expect(page.locator('section[aria-label="Settings workspace"]')).toBeVisible();
  }
  await page.getByRole('button', { name: 'Open Automation Settings' }).click();
  await expect(page.getByText(/Automation Settings/i).first()).toBeVisible();
  await expect(page.getByText(/Worker|automation|execution/i).first()).toBeVisible();

  // A fresh login proves the local Auth service and application JWT verifier.
  await page.locator('.logout-btn').click();
  await expect(page.getByRole('button', { name: 'Access Workspace' })).toBeVisible();
  await signIn(page, accounts['agent-viewer@example.test']);
  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  await page.getByRole('button', { name: 'Open Automation Settings' }).click();
  await expect(page.getByRole('button', { name: 'Save action policy' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Save organization policy' })).toHaveCount(0);
  const viewerToken = await backendToken(page, accounts['agent-viewer@example.test']);
  const viewerHistory = await page.request.get(`${apiBase}/agent/automation/history?limit=20`, {
    headers: { Authorization: `Bearer ${viewerToken}` },
  });
  expect(viewerHistory.status()).toBe(200);
  const viewerChatWrite = await page.request.post(`${apiBase}/chat`, {
    headers: { Authorization: `Bearer ${viewerToken}` },
    data: { message: 'Summarize information available to my organization.' },
  });
  expect(viewerChatWrite.status()).toBe(403);

  await page.locator('.logout-btn').click();
  await signIn(page, accounts['worker-admin@example.test']);
  const workerToken = await backendToken(page, accounts['worker-admin@example.test']);
  const historyResponse = await page.request.get(`${apiBase}/agent/automation/history?limit=20`, {
    headers: { Authorization: `Bearer ${workerToken}` },
  });
  expect(historyResponse.status()).toBe(200);
  const history = await historyResponse.json();
  expect(Array.isArray(history.runs)).toBeTruthy();
  expect(history.runs.some((run) => run.status === 'completed')).toBeTruthy();

  await page.getByRole('button', { name: 'AI Assistant', exact: true }).click();
  const fullPageInput = page.locator('textarea[placeholder*="Ask a question"]:visible').first();
  await fullPageInput.fill('Summarize the synthetic activity available to my organization.');
  await page.getByRole('button', { name: 'Send message' }).first().click();
  await expect(page.locator('.assistant-message.assistant')).toHaveCount(1);
  const conversationListResponse = await page.request.get(`${apiBase}/chat/conversations?limit=50`, {
    headers: { Authorization: `Bearer ${workerToken}` },
  });
  expect(conversationListResponse.status()).toBe(200);
  const conversationList = await conversationListResponse.json();
  expect(Array.isArray(conversationList.conversations)).toBeTruthy();
  expect(conversationList.conversations.length).toBeGreaterThan(0);
  const persistedConversation = conversationList.conversations[0];
  const detailResponse = await page.request.get(`${apiBase}/chat/conversations/${persistedConversation.id}`, {
    headers: { Authorization: `Bearer ${workerToken}` },
  });
  expect(detailResponse.status()).toBe(200);
  const conversationDetail = await detailResponse.json();
  expect(conversationDetail.messages.some((item) => item.role === 'user'
    && item.content.includes('Summarize the synthetic activity'))).toBeTruthy();
  expect(conversationDetail.messages.some((item) => item.role === 'assistant')).toBeTruthy();
  for (const item of conversationDetail.messages) {
    expect(Array.isArray(item.knowledge_sources)).toBeTruthy();
    expect(Array.isArray(item.application_sources)).toBeTruthy();
  }

  await page.getByRole('button', { name: 'Open AI Assistant chat' }).click();
  const floatingInput = page.locator('#scrapescout-chat-panel textarea:visible');
  await floatingInput.fill('What did we discuss just now?');
  await page.locator('#scrapescout-chat-panel').getByRole('button', { name: 'Send message' }).click();
  await expect(page.locator('#scrapescout-chat-panel .assistant-message.assistant').last()).toBeVisible();

  // Admin in another organization cannot retrieve the worker's conversation.
  const otherOrgToken = await backendToken(page, accounts['agent-admin-b@example.test']);
  const crossTenantConversation = await page.request.get(`${apiBase}/chat/conversations/${persistedConversation.id}`, {
    headers: { Authorization: `Bearer ${otherOrgToken}` },
  });
  expect(crossTenantConversation.status()).toBe(404);

  await page.reload();
  await expect(page.getByRole('navigation', { name: 'Primary navigation' })).toBeVisible();
  await page.getByRole('button', { name: 'AI Assistant', exact: true }).click();
  await expect(page.getByText('Summarize the synthetic activity available to my organization.', { exact: false })).toBeVisible();
  const mobile = await browser.newPage({ viewport: { width: 390, height: 844 }, ignoreHTTPSErrors: true });
  await signIn(mobile, accounts['agent-admin-a@example.test']);
  await mobile.getByRole('button', { name: 'Toggle navigation menu' }).click();
  await expect(mobile.getByRole('navigation', { name: 'Primary navigation' })).toBeVisible();
  await mobile.getByRole('button', { name: 'AI Assistant', exact: true }).click();
  await expect(mobile.locator('textarea[placeholder*="Ask a question"]:visible').first()).toBeVisible();
  await mobile.close();
  await page.locator('.logout-btn').click();
  await expect(page.getByRole('button', { name: 'Access Workspace' })).toBeVisible();

  // The report is sanitized: it contains no credentials, and all browser
  // requests are loopback-only. Fail if any local request/console error arose.
  expect(knownNetworkFailures, knownNetworkFailures.join('\n')).toEqual([]);
});
