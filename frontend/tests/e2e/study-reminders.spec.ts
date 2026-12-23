import { test, expect } from './fixtures'

const KB_ID = '77777777-7777-4777-8777-777777777777'

function profilePayload(now: string) {
  return {
    id: '88888888-8888-4888-8888-888888888888',
    kb_id: KB_ID,
    goal_type: 'exam',
    level_prior: 'beginner',
    daily_minutes: 30,
    exam_template_id: null,
    target_date: null,
    preferred_mode: 'auto',
    topics_focus: [],
    weak_areas: [],
    mastery: {},
    profile_json: {},
    onboarded: true,
    status: 'active',
    created_at: now,
    updated_at: now,
  }
}

test('提醒设置支持通过 ClawBot 发送学习提醒', async ({ page }) => {
  const now = new Date().toISOString()
  let status = {
    enabled: true,
    reminder_hour: 20,
    weekly_report: true,
    public_key: 'test-key',
    contact: '',
    subscriptions: [],
    last_daily_date: null,
    last_weekly_date: null,
    clawbot_connected: true,
    clawbot_ready: true,
    clawbot_enabled: false,
  }
  const patches: any[] = []

  await page.route('**/api/kbs', async (route) => {
    await route.fulfill({
      json: [
        {
          id: KB_ID,
          name: 'ClawBot 提醒测试库',
          slug: 'clawbot-remind',
          description: '',
          embedding_model: 'bge-m3',
          llm_config_id: null,
          pinned: false,
          learning_enabled: true,
          is_builtin: false,
          builtin_key: null,
          deleted_at: null,
          sort_order: 0,
          wiki_compile_interval_hours: 0,
          wiki_compile_last_at: null,
          wiki_compile_last_status: {},
          todo_sync_interval_hours: 0,
          todo_sync_last_at: null,
          todo_open_count: 0,
          todo_done_count: 0,
          created_at: now,
          updated_at: now,
          source_count: 0,
          wiki_count: 1,
          note_count: 0,
          onboarded: true,
        },
      ],
    })
  })
  await page.route('**/api/study/profile**', async (route) => {
    await route.fulfill({ json: profilePayload(now) })
  })
  await page.route('**/api/study/mastery?*', async (route) => {
    await route.fulfill({
      json: { items: [], coverage: 0, mastered_count: 0, total_topics: 0 },
    })
  })
  await page.route('**/api/study/reviews/due?*', async (route) => {
    await route.fulfill({ json: { total: 0, items: [], next_due_at: null } })
  })
  await page.route('**/api/study/exam-templates?*', async (route) => {
    await route.fulfill({ json: [] })
  })
  await page.route('**/api/study/sessions/active?*', async (route) => {
    await route.fulfill({ json: null })
  })
  await page.route('**/api/push/status', async (route) => {
    await route.fulfill({ json: status })
  })
  await page.route('**/api/push/settings', async (route) => {
    const body = route.request().postDataJSON()
    patches.push(body)
    status = { ...status, ...body }
    await route.fulfill({ json: status })
  })
  await page.addInitScript((id) => {
    localStorage.setItem('kiwi.kb.learn', id as string)
    localStorage.setItem('kiwi.kb.edit', id as string)
  }, KB_ID)
  await page.goto('/learn?pane=reminders', { waitUntil: 'networkidle' })

  await expect(page.getByRole('heading', { name: '提醒设置' })).toBeVisible({
    timeout: 30_000,
  })
  const clawbotSwitch = page.getByRole('switch', { name: 'ClawBot 通知' })
  await expect(clawbotSwitch).toBeEnabled()
  await expect(clawbotSwitch).toHaveAttribute('aria-checked', 'false')
  await clawbotSwitch.click()
  await expect(clawbotSwitch).toHaveAttribute('aria-checked', 'true')
  expect(patches.some((body) => body.clawbot_enabled === true)).toBe(true)
  await expect(page.getByText('ClawBot 通知').first()).toBeVisible()
  await expect(
    page.getByText('通过 ClawBot 发送每日提醒与每周学习报告'),
  ).toBeVisible()
})
