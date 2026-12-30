import { test, expect } from './fixtures'

const KB_ID = '44444444-4444-4444-8444-444444444444'
const DECK = '软考高项 / 第1章'

function question(id: string, type: string, text: string, options: string[] = []) {
  return {
    id,
    question: text,
    question_type: type,
    options,
    difficulty: 'medium',
    cite_slug: null,
    cite_page_id: null,
    topic_slug: null,
    cite_title: null,
    material: '',
    requirements: '',
    min_words: null,
    web_sources: [],
    confidence_level: 'unverified',
    multiple: type === 'multiple_choice',
    deck: DECK,
  }
}

test('学习模式 Anki 牌组可查看卡片、重命名并按牌组练习', async ({ page }) => {
  const now = new Date().toISOString()
  let decks = [
    {
      name: DECK,
      count: 2,
      types: { single_choice: 1, fill_blank: 1 },
      created_at: now,
      updated_at: now,
    },
    {
      name: '英语单词',
      count: 1,
      types: { short_answer: 1 },
      created_at: now,
      updated_at: now,
    },
  ]
  const cards = [
    {
      id: '11111111-1111-4111-8111-111111111111',
      deck: DECK,
      question: '1 + 1 等于？',
      question_type: 'single_choice',
      options: ['1', '2', '3'],
      answer: 'B. 2',
      explanation: '基础算术。',
      tags: ['算术'],
      difficulty: 'medium',
      created_at: now,
    },
  ]
  let answered = 0
  let currentPos = 1
  const generatedSlots = new Set<number>([1])

  await page.route('**/api/kbs', async (route) => {
    await route.fulfill({
      json: [
        {
          id: KB_ID,
          name: 'Anki 学习测试库',
          slug: 'anki-e2e',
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
    await route.fulfill({
      json: {
        id: '55555555-5555-4555-8555-555555555555',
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
      },
    })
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
  await page.route('**/api/study/anki/**', async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    const path = url.pathname
    if (path.endsWith('/anki/decks/cards')) {
      const deck = url.searchParams.get('deck')
      await route.fulfill({ json: deck === DECK ? cards : [] })
      return
    }
    if (path.endsWith('/anki/decks') && req.method() === 'PATCH') {
      const body = req.postDataJSON() as { deck: string; name: string }
      decks = decks.map((deck) =>
        deck.name === body.deck ? { ...deck, name: body.name } : deck,
      )
      await route.fulfill({ json: { deck: body.name, updated: 2 } })
      return
    }
    if (path.endsWith('/anki/decks') && req.method() === 'DELETE') {
      const deck = url.searchParams.get('deck')
      decks = decks.filter((item) => item.name !== deck)
      await route.fulfill({ json: { deck, deleted: 2 } })
      return
    }
    if (path.endsWith('/anki/decks')) {
      await route.fulfill({ json: decks })
      return
    }
    await route.continue()
  })
  await page.route('**/api/study/sessions**', async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    if (url.pathname === '/api/study/sessions/active') {
      await route.fulfill({ json: null })
      return
    }
    if (url.pathname === '/api/study/sessions' && req.method() === 'POST') {
      const deck = url.searchParams.get('deck') || ''
      await route.fulfill({
        json: {
          session_id: '66666666-6666-4666-8666-666666666666',
          mode: 'anki',
          size: 2,
          deck,
          question: question(
            '11111111-1111-4111-8111-111111111111',
            'single_choice',
            '1 + 1 等于？',
            ['1', '2', '3'],
          ),
        },
      })
      return
    }
    if (url.pathname.endsWith('/slots')) {
      await route.fulfill({
        json: [1, 2].map((index) => ({
          index,
          question_id: generatedSlots.has(index)
            ? index === 1
              ? '11111111-1111-4111-8111-111111111111'
              : '22222222-2222-4222-8222-222222222222'
            : null,
          question_type: generatedSlots.has(index)
            ? index === 1
              ? 'single_choice'
              : 'fill_blank'
            : null,
        })),
      })
      return
    }
    if (url.pathname.endsWith('/questions')) {
      const position = Number(url.searchParams.get('position') || '')
      const nextPos = position > 0 ? position : currentPos + 1
      if (nextPos > 2) {
        await route.fulfill({
          status: 400,
          json: { detail: '该会话的题目已全部练完，可以结束本组。' },
        })
        return
      }
      currentPos = nextPos
      generatedSlots.add(nextPos)
      await route.fulfill({
        json:
          nextPos === 1
            ? question(
                '11111111-1111-4111-8111-111111111111',
                'single_choice',
                '1 + 1 等于？',
                ['1', '2', '3'],
              )
            : question(
                '22222222-2222-4222-8222-222222222222',
                'fill_blank',
                'HTTP 状态码 ____ 表示资源不存在。',
              ),
      })
      return
    }
    if (url.pathname.endsWith('/answer')) {
      answered += 1
      await route.fulfill({
        json: {
          correct: true,
          score: 1,
          max_score: 1,
          explanation: '基础算术。',
          cite_slug: null,
          correct_index: 1,
          correct_indexes: [],
          correct_answer: 'B. 2',
          selected_index: 1,
          selected_indexes: [],
          user_answer: '',
          question_type: 'single_choice',
          dimensions: [],
          mastery: {},
          review_due_at: null,
          variant_available: false,
          confidence_level: 'unverified',
        },
      })
      return
    }
    if (url.pathname.endsWith('/finish')) {
      await route.fulfill({
        json: {
          session_id: '66666666-6666-4666-8666-666666666666',
          correct_count: answered,
          question_count: answered,
          accuracy: 1,
          mastery: {},
          weak_topics: [],
          recommended_mode: 'drill',
          break_hint: null,
        },
      })
      return
    }
    await route.continue()
  })

  await page.addInitScript((id) => {
    localStorage.setItem('kiwi.kb.learn', id as string)
    localStorage.setItem('kiwi.kb.edit', id as string)
  }, KB_ID)
  await page.goto('/learn?pane=decks', { waitUntil: 'networkidle' })

  await expect(page.getByRole('heading', { name: 'Anki 牌组' })).toBeVisible({
    timeout: 30_000,
  })
  await expect(page.getByText(DECK).first()).toBeVisible()
  await expect(page.getByText('英语单词').first()).toBeVisible()

  // 查看卡片
  const deckCard = page.locator('.kiwi-card').first()
  await deckCard.getByRole('button', { name: '卡片' }).click()
  await expect(deckCard.getByText('答案：B. 2')).toBeVisible()

  // 重命名牌组
  await deckCard.getByTitle('重命名牌组').click()
  await deckCard.locator('input').fill('软考高项 / 改名')
  await deckCard.getByRole('button', { name: '保存' }).click()
  await expect(page.getByText('软考高项 / 改名').first()).toBeVisible()

  // 按牌组开始练习
  const renamedRow = page.locator('.kiwi-card').filter({ hasText: '软考高项 / 改名' }).first()
  await renamedRow.getByRole('button', { name: '开始练习' }).click()
  await expect(page.getByText('1 + 1 等于？')).toBeVisible()
  await expect(page.getByText('Anki 牌组').first()).toBeVisible()

  // 答题卡：当前题/未答题位展示，支持标记与回看定位。
  const answerSheet = page.locator('.answer-sheet')
  await expect(answerSheet).toBeVisible()
  await expect(answerSheet).toContainText('已答 0')
  await expect(answerSheet.locator('.answer-cell').first()).toHaveAttribute(
    'title',
    /当前题/,
  )
  await page.getByRole('button', { name: '标记', exact: true }).click()
  await expect(page.getByRole('button', { name: '已标记', exact: true })).toBeVisible()
  await expect(answerSheet.locator('.answer-cell').first()).toHaveAttribute(
    'title',
    /已标记/,
  )

  // 未答 / 未生成题位也可点击定位；点击第 2 题生成并跳转，再点第 1 题返回。
  await answerSheet.locator('.answer-cell').nth(1).click()
  await expect(page.getByText('HTTP 状态码 ____ 表示资源不存在。')).toBeVisible()
  await expect(answerSheet.locator('.answer-cell').nth(1)).toHaveAttribute(
    'title',
    /当前题/,
  )
  await answerSheet.locator('.answer-cell').first().click()
  await expect(page.getByText('1 + 1 等于？')).toBeVisible()

  await page.getByRole('button', { name: /^B\s*2$/ }).click()
  await page.getByRole('button', { name: '提交答案' }).click()
  await expect(page.getByText('回答正确')).toBeVisible()
  await expect(page.getByText('下次复习')).toHaveCount(0)
  await expect(answerSheet).toContainText('已答 1')
  await expect(answerSheet.locator('.answer-cell').first()).toHaveAttribute(
    'title',
    /已答 · 正确/,
  )
  await page.getByRole('button', { name: /下一题/ }).click()
  await expect(page.getByText('HTTP 状态码 ____ 表示资源不存在。')).toBeVisible()

  // 点击答题卡第 1 题回看已作答题目，再返回当前题。
  await answerSheet.locator('.answer-cell').first().click()
  await expect(page.getByText('正在回看第 1 题（已作答）')).toBeVisible()
  await expect(page.getByText('1 + 1 等于？')).toBeVisible()
  await page.getByRole('button', { name: '返回当前题' }).click()
  await expect(page.getByText('HTTP 状态码 ____ 表示资源不存在。')).toBeVisible()

  await page.getByRole('button', { name: '结束本组' }).click()
  await expect(page.getByText('本组完成')).toBeVisible()
  await expect(page.getByRole('button', { name: '再来一组' })).toBeVisible()

  // 侧栏精简：计划 / 图谱 / 周报合并为「学习分析」，提醒设置并入「我的画像」。
  const sidebar = page.locator('aside').first()
  await expect(sidebar.getByRole('button', { name: '学习分析' })).toBeVisible()
  await expect(sidebar.getByRole('button', { name: '学习图谱' })).toHaveCount(0)
  await expect(sidebar.getByRole('button', { name: '学习周报' })).toHaveCount(0)
  await page.route('**/api/study/plan?*', async (route) => {
    await route.fulfill({ json: null })
  })
  await sidebar.getByRole('button', { name: '学习分析' }).click()
  await expect(page.getByRole('button', { name: '学习计划' })).toBeVisible()
  await expect(page.getByRole('button', { name: '学习图谱' })).toBeVisible()
  await expect(page.getByRole('button', { name: '学习周报' })).toBeVisible()

  await sidebar.getByRole('button', { name: '我的画像' }).click()
  await expect(page.getByRole('button', { name: '提醒设置' })).toBeVisible()
  await expect(page.getByText('学习画像')).toBeVisible()

  // 4K 视口下学习页面不再被 max-w-3xl 限制在中间一条窄栏。
  await page.setViewportSize({ width: 3840, height: 1400 })
  await expect
    .poll(async () =>
      page.evaluate(() =>
        getComputedStyle(document.documentElement).getPropertyValue('--ui-scale').trim(),
      ),
    )
    .toBe('1.5')
  const wrapper = page.locator('main > div').filter({ hasText: '学习画像' }).first()
  const width = await wrapper.evaluate((el) => el.getBoundingClientRect().width)
  expect(width).toBeGreaterThan(1800)
})
