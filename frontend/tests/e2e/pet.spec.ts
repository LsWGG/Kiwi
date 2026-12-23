import { readFileSync } from 'node:fs'
import { test, expect, openWorkspace } from './fixtures'

const CUSTOM_SVG = `<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">
  <script>alert('xss')</script>
  <circle cx="50" cy="50" r="42" fill="#ff8800"/>
  <circle cx="38" cy="44" r="5" fill="#222"/>
  <circle cx="62" cy="44" r="5" fill="#222"/>
</svg>`

async function resetPets(api: any) {
  const res = await api.get('/api/pet/config')
  const library = await res.json()
  await api.put('/api/pet/active', { data: { pet_id: null } })
  for (const item of library.pets) {
    if (!item.builtin) await api.delete(`/api/pet/pets/${item.id}`)
  }
}

test('桌面宠物：多宠物、动作编排、SVG 上传、导入导出与互动', async ({
  page,
  kb,
  api,
}) => {
  await resetPets(api)
  try {
    await openWorkspace(page, kb.id, '/settings/pet')
    await expect(page.getByRole('heading', { name: '桌面宠物' })).toBeVisible({
      timeout: 30_000,
    })
    await expect(page.locator('.desktop-pet')).toHaveCount(0)

    // 应用内置宠物，桌宠立即出现。
    const builtinCard = page.locator('.pet-card[data-pet-id="builtin-kiwi"]')
    await builtinCard.getByRole('button', { name: '应用', exact: true }).click()
    const pet = page.locator('.desktop-pet')
    await expect(pet).toBeVisible()
    await expect(pet.locator('.desktop-pet-figure')).toBeVisible()

    // 新建宠物并自由增删动作。
    await page.getByRole('button', { name: '新建宠物' }).click()
    const cards = page.locator('.pet-card')
    await expect(cards).toHaveCount(2)
    const customCard = cards.filter({ hasNot: page.locator('[data-pet-id="builtin-kiwi"]') })
    const customCardEl = page.locator('.pet-card:not([data-pet-id="builtin-kiwi"])')
    await expect(customCardEl).toHaveCount(1)
    const petId = await customCardEl.getAttribute('data-pet-id')
    expect(petId || '').toBeTruthy()

    const actionCards = page.locator('.pet-action-card')
    const initialActionCount = await actionCards.count()
    await page.getByRole('button', { name: '新增动作' }).click()
    await expect(actionCards).toHaveCount(initialActionCount + 1)
    const createdActionId = await actionCards.last().getAttribute('data-action-id')
    expect(createdActionId || '').toMatch(/^act-/)

    // 给新宠物的待机动作上传自定义 SVG；脚本应被服务端移除。
    const idleCard = page.locator('.pet-action-card[data-action-id="idle"]')
    const chooserPromise = page.waitForEvent('filechooser')
    await idleCard.getByRole('button', { name: /上传 SVG/ }).click()
    const chooser = await chooserPromise
    await chooser.setFiles({
      name: 'custom-pet.svg',
      mimeType: 'image/svg+xml',
      buffer: Buffer.from(CUSTOM_SVG),
    })
    await expect(idleCard.locator('img')).toBeVisible()
    const src = await idleCard.locator('img').getAttribute('src')
    expect(src || '').toMatch(/^\/media\/pet\//)
    const media = await api.get(src!)
    expect(media.status()).toBe(200)
    const sanitized = await media.text()
    expect(sanitized).not.toContain('<script')
    expect(sanitized).toContain('<svg')

    // 应用新宠物：浮层显示自定义 SVG。
    await customCardEl.getByRole('button', { name: '应用', exact: true }).click()
    await expect(pet.locator('img')).toHaveAttribute('src', src!)

    // 导出宠物包，再删除后重新导入。
    const downloadPromise = page.waitForEvent('download')
    await customCardEl.getByRole('button', { name: /导出/ }).click()
    const download = await downloadPromise
    expect(download.suggestedFilename()).toMatch(/\.zip$/)
    const exportedPath = await download.path()
    expect(exportedPath).toBeTruthy()

    page.once('dialog', (dialog) => dialog.accept())
    await customCardEl.getByRole('button', { name: '删除宠物' }).click()
    await expect(page.locator('.pet-card')).toHaveCount(1)
    await expect(pet).toHaveCount(0)

    await page.locator('.pet-import-input').setInputFiles({
      name: 'exported-pet.zip',
      mimeType: 'application/zip',
      buffer: readFileSync(exportedPath!),
    })
    await expect(page.locator('.pet-card')).toHaveCount(2)
    const importedCard = page.locator('.pet-card:not([data-pet-id="builtin-kiwi"])')
    await expect(importedCard).toHaveCount(1)
    await importedCard.getByRole('button', { name: '应用', exact: true }).click()
    await expect(pet).toBeVisible()
    await expect(pet.locator('.desktop-pet-figure')).toBeVisible()

    // 跨页面常驻，可拖动并持久化位置。
    await page.goto('/notes')
    await expect(pet).toBeVisible()
    const figure = pet.locator('.desktop-pet-figure')
    const before = (await pet.boundingBox())!
    const box = (await figure.boundingBox())!
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
    await page.mouse.down()
    await page.mouse.move(box.x + box.width / 2 - 120, box.y + box.height / 2 - 80, {
      steps: 8,
    })
    await page.mouse.up()
    const after = (await pet.boundingBox())!
    expect(after.x).toBeLessThan(before.x - 60)
    expect(after.y).toBeLessThan(before.y - 40)
    const saved = await page.evaluate(() =>
      JSON.parse(localStorage.getItem('kiwi.pet.position.v1') || '{}'),
    )
    expect(saved.x).toBeLessThan(before.x - 60)

    // 点击互动出现气泡；右键打开菜单。
    await pet.locator('.desktop-pet-figure').click()
    await expect(pet.locator('.desktop-pet-bubble')).toBeVisible()
    await pet.locator('.desktop-pet-figure').click({ button: 'right' })
    await expect(pet.locator('.desktop-pet-menu')).toBeVisible()
    await expect(pet.locator('.desktop-pet-menu')).toContainText('桌面宠物设置')
  } finally {
    await resetPets(api)
  }
})
