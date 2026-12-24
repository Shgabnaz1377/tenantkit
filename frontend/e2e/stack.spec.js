import { createHmac } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { createServer } from 'node:http'
import { expect, test } from '@playwright/test'
import { PASSWORD, cssVar, expectProjects, mailTo, signIn, switchTenant } from './helpers.js'

test.describe('one sign-in, many tenants', () => {
  test('signs in, sees only its tenant, and re-themes on switch', async ({ page }) => {
    await signIn(page, 'alice')
    await expect(page).toHaveURL(/\/projects$/)
    await expect(page.locator('.brand__name')).toHaveText('Acme Robotics')
    await expectProjects(page, ['Giant magnet'])
    await expect(page.getByText('Route planner')).toHaveCount(0) // a Globex project
    const acmePrimary = await cssVar(page, '--tk-color-primary')

    await switchTenant(page, 'globex', 'Globex Logistics')
    await page.goto('/projects')
    await expectProjects(page, ['Route planner'])
    await expect(page.getByText('Giant magnet')).toHaveCount(0)
    expect(await cssVar(page, '--tk-color-primary')).not.toBe(acmePrimary)
  })

  test('a project created in one tenant never shows in another', async ({ page }) => {
    await signIn(page, 'alice')
    const name = `E2E secret ${Date.now()}`
    await page.fill('input[name=name]', name)
    await page.getByRole('button', { name: 'Add' }).click()
    await expect(page.getByText(name)).toBeVisible()

    await switchTenant(page, 'globex', 'Globex Logistics')
    await page.goto('/projects')
    await expectProjects(page, ['Route planner'])
    await expect(page.getByText(name)).toHaveCount(0)
  })

  test('the API refuses a token for one tenant used against another', async ({ page }) => {
    await signIn(page, 'bob') // globex only
    await expect(page).toHaveURL(/\/projects$/)
    const status = await page.evaluate(async () => {
      const { access } = JSON.parse(localStorage.getItem('tenantkit.session'))
      const response = await fetch('/api/projects/', {
        headers: { Authorization: `Bearer ${access}`, 'X-Tenant': 'acme' },
      })
      return response.status
    })
    expect(status).toBe(401)
  })
})

test.describe('invitations', () => {
  test('an invited person accepts and lands in the tenant', async ({ page }) => {
    // carol owns initech and has a pending admin invitation to acme from alice.
    await signIn(page, 'carol')
    await page.goto('/tenants')
    const offer = page.locator('.list__item', { hasText: 'Acme Robotics' }).filter({
      has: page.getByRole('button', { name: 'Accept' }),
    })
    await offer.getByRole('button', { name: 'Accept' }).click()
    await expect(page.getByText('You joined Acme Robotics.')).toBeVisible()

    await switchTenant(page, 'acme', 'Acme Robotics')
    await page.goto('/members')
    await expect(page.locator('[data-testid=members]')).toContainText('carol')
  })

  test('the inviting tenant sees who joined in its activity log', async ({ page }) => {
    await signIn(page, 'alice')
    await page.goto('/activity')
    await expect(page.getByText('carol joined as admin')).toBeVisible()
  })
})

test.describe('API keys', () => {
  test('a key made in the app reads its tenant, and only reads', async ({ page }) => {
    await signIn(page, 'bob') // owner of globex
    await page.getByRole('link', { name: 'API keys' }).click()
    await page.fill('input[name=key_name]', 'Nightly report')
    await page.getByRole('button', { name: 'Create key' }).click()
    const key = await page.getByTestId('new-key-value').innerText()
    expect(key).toMatch(/^tk_[0-9a-f]{12}_/)

    const call = (method, body) =>
      page.evaluate(
        async ([k, m, b]) => {
          const response = await fetch('/api/projects/', {
            method: m,
            headers: { Authorization: `Api-Key ${k}`, 'Content-Type': 'application/json' },
            body: b ? JSON.stringify(b) : undefined,
          })
          return { status: response.status, body: await response.json() }
        },
        [key, method, body],
      )
    const read = await call('GET')
    expect(read.status).toBe(200)
    expect(read.body.results.length).toBeGreaterThan(0)
    expect((await call('POST', { name: 'From a script' })).status).toBe(403)

    await page.getByRole('button', { name: 'Done' }).click()
    page.once('dialog', (dialog) => dialog.accept())
    await page.getByTestId('keys').getByRole('button', { name: 'Revoke' }).click()
    await expect(page.getByTestId('no-keys')).toBeVisible()
    expect((await call('GET')).status).toBe(401)
  })
})

test.describe('webhooks', () => {
  test('sends signed events to the endpoint and logs the delivery', async ({ page }) => {
    const received = []
    const server = createServer((request, response) => {
      let body = ''
      request.on('data', (chunk) => (body += chunk))
      request.on('end', () => {
        received.push({ headers: request.headers, body })
        response.writeHead(204).end()
      })
    })
    await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
    const url = `http://127.0.0.1:${server.address().port}/hooks`
    try {
      await signIn(page, 'bob') // owner of globex
      await page.getByRole('link', { name: 'Webhooks' }).click()
      await page.fill('input[name=webhook_url]', url)
      await page.getByRole('button', { name: 'Add webhook' }).click()
      const secret = await page.getByTestId('webhook-secret-value').innerText()
      expect(secret).toMatch(/^whsec_/)
      await page.getByRole('button', { name: 'Done' }).click()

      await page.getByRole('button', { name: 'Send test' }).click()
      const deliveries = page.getByTestId('deliveries')
      await expect(deliveries.getByRole('row', { name: /ping .* succeeded/ })).toBeVisible()
      // The webhook's own "added" event went out too.
      await expect(
        deliveries.getByRole('row', { name: /webhook\.created .* succeeded/ }),
      ).toBeVisible()

      const ping = received.find((r) => r.headers['tenantkit-event'] === 'ping')
      expect(JSON.parse(ping.body)).toMatchObject({ type: 'ping', tenant: 'globex', actor: 'bob' })
      const [, t, v1] = ping.headers['tenantkit-signature'].match(/^t=(\d+),v1=([0-9a-f]+)$/)
      expect(createHmac('sha256', secret).update(`${t}.${ping.body}`).digest('hex')).toBe(v1)

      page.once('dialog', (dialog) => dialog.accept())
      await page.getByRole('button', { name: 'Remove' }).click()
      await expect(page.getByTestId('no-webhooks')).toBeVisible()
    } finally {
      server.close()
    }
  })
})

test.describe('plans', () => {
  test("shows the tenant's plan and usage", async ({ page }) => {
    await signIn(page, 'alice') // acme is seeded on the Team plan
    await page.getByRole('link', { name: 'Plan' }).click()
    await expect(page.getByText('Acme Robotics is on the Team plan')).toBeVisible()
    const usage = page.getByTestId('usage')
    await expect(usage.locator('li', { hasText: 'Members' })).toContainText(/\d+ of 50/)
    await expect(usage.locator('li', { hasText: 'Projects' })).toContainText(/\d+ of 1000/)

    await switchTenant(page, 'globex', 'Globex Logistics') // on the default Free plan
    await page.goto('/plan')
    await expect(page.getByText('Globex Logistics is on the Free plan')).toBeVisible()
  })
})

test.describe('activity log', () => {
  test('filters by person and downloads the result as CSV', async ({ page }) => {
    await signIn(page, 'alice') // owner of acme
    const name = `Audited ${Date.now()}`
    await page.fill('input[name=name]', name)
    await page.getByRole('button', { name: 'Add', exact: true }).click()
    await expect(page.getByText(name)).toBeVisible()

    await page.getByRole('link', { name: 'Activity' }).click()
    await page.fill('input[name=actor]', 'nobody-here')
    await page.locator('input[name=actor]').press('Enter')
    await expect(page.getByText('Nothing matches these filters.')).toBeVisible()
    await page.fill('input[name=actor]', 'alice')
    await page.locator('input[name=actor]').press('Enter')
    await page.selectOption('select[name=action]', 'project.created')
    await expect(page.getByTestId('activity')).toContainText(`alice created project “${name}”`)

    const file = page.waitForEvent('download')
    await page.getByRole('button', { name: 'Download these as CSV' }).click()
    const download = await file
    expect(download.suggestedFilename()).toMatch(/^acme-activity-.*\.csv$/)
    const text = readFileSync(await download.path(), 'utf8')
    expect(text.split('\n')[0]).toContain('time,actor,action,description')
    expect(text).toContain(name)
    expect(text).not.toContain('theme.updated')
  })
})

test.describe('project trash', () => {
  test('delete moves to the trash; undo and restore bring it back', async ({ page }) => {
    await signIn(page, 'alice')
    const name = `Trashable ${Date.now()}`
    await page.fill('input[name=name]', name)
    await page.getByRole('button', { name: 'Add', exact: true }).click()
    const row = page.locator('li', { hasText: name })
    await row.getByRole('button', { name: 'Delete' }).click()
    await expect(page.getByTestId('trashed')).toContainText(`Moved “${name}” to the trash.`)
    await expect(row).toHaveCount(0)
    await page.getByRole('button', { name: 'Undo' }).click()
    await expect(row).toBeVisible()

    await row.getByRole('button', { name: 'Delete' }).click()
    await page.getByRole('button', { name: 'Show trash' }).click()
    const trashed = page.getByTestId('trash').locator('li', { hasText: name })
    await expect(trashed).toContainText('Deleted by alice')
    await trashed.getByRole('button', { name: 'Restore' }).click()
    await expect(page.locator('.list').first().locator('li', { hasText: name })).toBeVisible()

    await row.getByRole('button', { name: 'Delete' }).click()
    page.once('dialog', (dialog) => dialog.accept())
    await page
      .getByTestId('trash')
      .locator('li', { hasText: name })
      .getByRole('button', { name: 'Delete for good' })
      .click()
    await expect(page.getByTestId('trash').locator('li', { hasText: name })).toHaveCount(0)
  })
})

test.describe('due dates', () => {
  test('a project due tomorrow says so, shows under "due in 7 days", then overdue', async ({
    page,
  }) => {
    await signIn(page, 'alice')
    const name = `Due ${Date.now()}`
    const day = (offset) => {
      const d = new Date()
      d.setDate(d.getDate() + offset)
      return [d.getFullYear(), d.getMonth() + 1, d.getDate()]
        .map((n) => String(n).padStart(2, '0'))
        .join('-')
    }
    await page.fill('input[name=name]', name)
    await page.fill('input[name=due]', day(1))
    await page.getByRole('button', { name: 'Add', exact: true }).click()
    const row = page.locator('.list__item', { hasText: name })
    await expect(row.getByTestId('due')).toHaveText('Due tomorrow')

    await page.selectOption('select[name=due-filter]', 'soon')
    await expect(row).toBeVisible()
    await page.selectOption('select[name=due-filter]', 'overdue')
    await expect(row).toHaveCount(0)

    await page.selectOption('select[name=due-filter]', '')
    await row.getByRole('button', { name: 'Edit' }).click()
    // While editing, the row holds inputs, not the name: find the form by its field.
    await page.getByLabel('Project due date', { exact: true }).fill(day(-2))
    await page.getByRole('button', { name: 'Save', exact: true }).click()
    await expect(row.locator('.badge--overdue')).toHaveText('overdue')
    await page.selectOption('select[name=due-filter]', 'overdue')
    await expect(row).toBeVisible()
  })
})

test.describe('handing a project on', () => {
  test('alice gives a project to carol, who is told', async ({ page }) => {
    await signIn(page, 'alice')
    const name = `Handed ${Date.now()}`
    await page.fill('input[name=name]', name)
    await page.getByRole('button', { name: 'Add', exact: true }).click()
    const row = page.locator('.list__item', { hasText: name })
    await row.getByRole('button', { name: `Hand on ${name}` }).click()
    await row.locator('select[name=new-owner]').selectOption('carol')
    await row.getByRole('button', { name: 'Give', exact: true }).click()
    await expect(row).toContainText('Owner: carol')

    await page.getByRole('button', { name: 'Log out' }).click()
    await signIn(page, 'carol')
    await page.getByTestId('notifications-link').click()
    await expect(page.getByTestId('notifications')).toContainText(
      `alice gave you ${name} to own in Acme Robotics`,
    )
  })

  test('from the Members page, every project a member owns goes to someone else', async ({
    page,
  }) => {
    await signIn(page, 'alice')
    const name = `Reassigned ${Date.now()}`
    await page.fill('input[name=name]', name)
    await page.getByRole('button', { name: 'Add', exact: true }).click()
    const row = page.locator('.list__item', { hasText: name })
    await row.getByRole('button', { name: `Hand on ${name}` }).click()
    await row.locator('select[name=new-owner]').selectOption('carol')
    await row.getByRole('button', { name: 'Give', exact: true }).click()
    await expect(row).toContainText('Owner: carol')

    await page.getByRole('link', { name: 'Members' }).click()
    const carol = page.locator('.list__item', { hasText: 'carol' }).first()
    await carol.getByTestId('member-projects').click()
    await expect(page.getByTestId('owner-filter')).toContainText('owned by carol')
    await expect(row).toBeVisible()
    await page.getByLabel('Select every project on this page').check()
    await page.locator('select[name=bulk-owner]').focus()
    await page.locator('select[name=bulk-owner]').selectOption('alice')
    await page.getByRole('button', { name: 'Give', exact: true }).click()
    await expect(page.getByText('No projects match.')).toBeVisible()
    await page.getByRole('button', { name: "Show everyone's" }).click()
    await expect(row).toContainText('Owner: alice')
  })
})

test.describe('project history', () => {
  test('shows who made the project and what changed since', async ({ page }) => {
    await signIn(page, 'alice')
    const name = `History ${Date.now()}`
    await page.fill('input[name=name]', name)
    await page.getByRole('button', { name: 'Add', exact: true }).click()
    const row = page.locator('.list__item', { hasText: name })
    await row.getByLabel(`Status of ${name}`).selectOption('done')
    await expect(row.locator('.badge--done')).toBeVisible()
    await row.getByRole('button', { name: `History of ${name}` }).click()
    const lines = row.getByTestId('history').locator('li')
    await expect(lines).toHaveCount(2)
    await expect(lines.first()).toContainText(
      `alice changed project “${name}”: set the status to done (was active)`,
    )
    await expect(lines.last()).toContainText(`alice created project “${name}”`)
  })
})

test.describe('invite links', () => {
  test('a link made on the Members page brings someone in after they sign in', async ({ page }) => {
    await signIn(page, 'alice') // owner of acme
    await page.getByRole('link', { name: 'Members' }).click()
    await page.fill('input[name=link_uses]', '1')
    await page.getByRole('button', { name: 'Make link' }).click()
    const url = new URL(await page.getByTestId('new-invite-link-url').innerText())
    expect(url.pathname).toBe('/join')
    await page.getByRole('button', { name: 'Log out' }).click()

    await page.goto(`${url.pathname}${url.search}`)
    await expect(page.getByText('invited to join Acme Robotics as a member')).toBeVisible()
    await page.getByRole('link', { name: 'Sign in to join' }).click()
    await page.fill('input[name=username]', 'bob')
    await page.fill('input[name=password]', PASSWORD)
    await page.getByRole('button', { name: 'Sign in' }).click()
    await expect(page).toHaveURL(/\/join\?token=/)
    await page.getByRole('button', { name: 'Join Acme Robotics' }).click()
    await expect(page).toHaveURL(/\/projects$/)
    await expect(page.locator('.brand__name')).toHaveText('Acme Robotics')

    // Its one use is gone.
    await page.goto(`${url.pathname}${url.search}`)
    await expect(page.getByRole('alert')).toContainText('expired or been used up')
  })

  test('someone new signs up from a link without making a tenant of their own', async ({
    page,
  }) => {
    await signIn(page, 'alice')
    await page.getByRole('link', { name: 'Members' }).click()
    await page.getByRole('button', { name: 'Make link' }).click()
    const url = new URL(await page.getByTestId('new-invite-link-url').innerText())
    await page.getByRole('button', { name: 'Log out' }).click()

    await page.goto(`${url.pathname}${url.search}`)
    await page.getByRole('link', { name: 'create an account' }).click()
    await expect(page.getByTestId('signup-from-link')).toBeVisible()
    await expect(page.locator('input[name=tenant_name]')).toHaveCount(0)
    await page.fill('input[name=username]', 'linkjoiner')
    await page.fill('input[name=email]', 'linkjoiner@example.com')
    await page.fill('input[name=password]', 'a-long-e2e-password')
    await page.getByRole('button', { name: 'Create account' }).click()
    await expect(page).toHaveURL(/\/join\?token=/)
    await page.getByRole('button', { name: 'Join Acme Robotics' }).click()
    await expect(page).toHaveURL(/\/projects$/)
    await expect(page.locator('.brand__name')).toHaveText('Acme Robotics')
  })
})

test.describe('edits that cross', () => {
  test('a second window sees the first one’s change instead of overwriting it', async ({
    page,
    browser,
  }) => {
    await signIn(page, 'alice')
    const name = `Shared ${Date.now()}`
    await page.fill('input[name=name]', name)
    await page.getByRole('button', { name: 'Add', exact: true }).click()
    const row = page.locator('li', { hasText: name })
    await row.getByRole('button', { name: 'Edit' }).click()

    // Meanwhile, alice in another window renames it.
    const other = await browser.newContext()
    const otherPage = await other.newPage()
    await signIn(otherPage, 'alice')
    await otherPage.locator('li', { hasText: name }).getByRole('button', { name: 'Edit' }).click()
    await otherPage.getByLabel('Project name', { exact: true }).fill(`${name} (theirs)`)
    await otherPage.getByRole('button', { name: 'Save', exact: true }).click()
    await expect(otherPage.getByText(`${name} (theirs)`)).toBeVisible()
    await other.close()

    await page.getByLabel('Project name', { exact: true }).fill(`${name} (mine)`)
    await page.getByRole('button', { name: 'Save', exact: true }).click()
    await expect(page.getByTestId('edit-conflict')).toContainText(`“${name} (theirs)”`)
    await page.getByRole('button', { name: 'Save mine over it' }).click()
    await expect(page.getByText(`${name} (mine)`)).toBeVisible()
    await expect(page.getByTestId('edit-conflict')).toHaveCount(0)
  })
})

test.describe('bulk changes', () => {
  test('ticks two projects, marks them done, trashes them and undoes it', async ({ page }) => {
    await signIn(page, 'alice')
    const stamp = Date.now()
    const names = [`Bulk A ${stamp}`, `Bulk B ${stamp}`]
    for (const name of names) {
      await page.fill('input[name=name]', name)
      await page.getByRole('button', { name: 'Add', exact: true }).click()
      await expect(page.getByText(name)).toBeVisible()
    }
    for (const name of names) await page.getByLabel(`Select ${name}`).check()
    await expect(page.getByTestId('bulk-bar')).toContainText('2 selected')
    await page.selectOption('select[name=bulk-status]', 'done')
    await page.getByRole('button', { name: 'Apply' }).click()
    for (const name of names) {
      await expect(page.getByLabel(`Status of ${name}`)).toHaveValue('done')
    }

    for (const name of names) await page.getByLabel(`Select ${name}`).check()
    await page.getByRole('button', { name: 'Move to trash' }).click()
    await expect(page.getByTestId('trashed')).toContainText('Moved 2 projects to the trash.')
    for (const name of names) await expect(page.getByText(name)).toHaveCount(0)
    await page.getByTestId('trashed').getByRole('button', { name: 'Undo' }).click()
    for (const name of names) await expect(page.getByText(name)).toBeVisible()
  })
})

test.describe('CSV import', () => {
  test('previews a file, refuses one with a bad line, then imports a good one', async ({
    page,
  }) => {
    await signIn(page, 'alice')
    const stamp = Date.now()
    await page.getByRole('button', { name: 'Import CSV' }).click()
    const upload = (text) =>
      page.setInputFiles('input[name=import_file]', {
        name: 'projects.csv',
        mimeType: 'text/csv',
        buffer: Buffer.from(text),
      })

    await upload(`name,status\nImported ${stamp},done\nBroken ${stamp},lost\n`)
    await expect(page.getByTestId('import-preview')).toContainText('Status must be one of')
    await expect(page.getByRole('button', { name: 'Import 2 projects' })).toBeDisabled()

    await upload(`name,status\nImported ${stamp},done\nSecond ${stamp},\n`)
    await page.getByRole('button', { name: 'Import 2 projects' }).click()
    await expect(page.getByTestId('import-done')).toHaveText('Imported 2 projects.')
    await expect(page.getByLabel(`Status of Imported ${stamp}`)).toHaveValue('done')
    await expect(page.getByText(`Second ${stamp}`)).toBeVisible()
  })

  test('downloads the filtered list as CSV in the columns the importer takes', async ({ page }) => {
    await signIn(page, 'alice')
    const name = `Exported ${Date.now()}`
    await page.fill('input[name=name]', name)
    await page.getByRole('button', { name: 'Add', exact: true }).click()
    await expect(page.getByText(name)).toBeVisible()
    await page.getByLabel('Search projects').fill(name)
    await expect(page.locator('.list__item')).toHaveCount(1)
    const file = page.waitForEvent('download')
    await page.getByRole('button', { name: 'Download CSV' }).click()
    const download = await file
    expect(download.suggestedFilename()).toMatch(/^acme-projects-.*\.csv$/)
    const text = readFileSync(await download.path(), 'utf8')
    expect(text.startsWith('\ufeff')).toBe(true) // So Excel reads it as UTF-8.
    const lines = text.slice(1).trim().split(/\r?\n/)
    expect(lines).toEqual(['name,description,status,due_on,owner', `${name},,active,,alice`])
  })
})

test.describe('member list download', () => {
  test('an owner downloads the members as CSV', async ({ page }) => {
    await signIn(page, 'alice')
    await page.getByRole('link', { name: 'Members' }).click()
    const file = page.waitForEvent('download')
    await page.getByRole('button', { name: 'Download the member list (CSV)' }).click()
    const download = await file
    expect(download.suggestedFilename()).toMatch(/^acme-members-.*\.csv$/)
    const lines = readFileSync(await download.path(), 'utf8')
      .slice(1)
      .trim()
      .split(/\r?\n/)
    expect(lines[0]).toBe('username,email,role,joined_on,active,two_factor,projects_owned')
    expect(lines.some((line) => line.startsWith('alice,'))).toBe(true)
  })
})

test.describe('duplicate', () => {
  test('copies a project with its description, as a new active one', async ({ page }) => {
    await signIn(page, 'alice')
    const name = `Template ${Date.now()}`
    await page.fill('input[name=name]', name)
    await page.fill('input[name=description]', 'Checklist for every launch')
    await page.getByRole('button', { name: 'Add', exact: true }).click()
    await page.getByRole('button', { name: `Duplicate ${name}`, exact: true }).click()
    await expect(page.getByTestId('copied')).toContainText(`Made “${name} (copy)”, owned by you.`)
    const copy = page.locator('.list__item', { hasText: `${name} (copy)` })
    await expect(copy).toContainText('Checklist for every launch')
    await expect(page.getByLabel(`Status of ${name} (copy)`)).toHaveValue('active')
  })
})

test.describe('comments', () => {
  test('comments on a project, edits it, and deletes it', async ({ page }) => {
    await signIn(page, 'alice')
    const name = `Discussed ${Date.now()}`
    await page.fill('input[name=name]', name)
    await page.getByRole('button', { name: 'Add', exact: true }).click()
    const row = page.locator('.list__item', { hasText: name })
    await row.getByRole('button', { name: `Comments on ${name}` }).click()
    const panel = row.getByTestId('comments')
    await expect(panel).toContainText('No comments yet.')
    await panel.locator('textarea[name=comment]').fill('Kick-off on Monday.\nBring the plan.')
    await panel.getByRole('button', { name: 'Comment', exact: true }).click()
    await expect(panel.locator('.comments__body')).toHaveText(
      'Kick-off on Monday.\nBring the plan.',
    )

    await page.reload()
    await row.getByRole('button', { name: `Comments on ${name}` }).click()
    await expect(panel.locator('.comments__item')).toContainText('alice')
    await panel.getByRole('button', { name: 'Edit' }).click()
    await panel.getByLabel('Edit comment').fill('Kick-off on Tuesday.')
    await panel.getByRole('button', { name: 'Save' }).click()
    await expect(panel.locator('.comments__body')).toHaveText('Kick-off on Tuesday.')
    await expect(panel.locator('.comments__item')).toContainText('edited')

    page.once('dialog', (dialog) => dialog.accept())
    await panel.getByRole('button', { name: 'Delete' }).click()
    await expect(panel).toContainText('No comments yet.')
  })
})

test.describe('mentions', () => {
  test('mentioning someone mails them a link straight to the comments', async ({ page }) => {
    const started = Date.now()
    await signIn(page, 'alice')
    await switchTenant(page, 'globex', 'Globex Logistics')
    const name = `Mentioned ${Date.now()}`
    await page.fill('input[name=name]', name)
    await page.getByRole('button', { name: 'Add', exact: true }).click()
    const row = page.locator('.list__item', { hasText: name })
    await row.getByRole('button', { name: `Comments on ${name}` }).click()
    const box = row.locator('textarea[name=comment]')
    await box.pressSequentially('Can you review this, @b')
    // Members are offered while the name is typed; Enter picks the one shown.
    await expect(row.getByRole('option', { name: '@bob' })).toBeVisible()
    await box.press('Enter')
    await box.press('Backspace') // The space put after the name.
    await box.press('?')
    await expect(box).toHaveValue('Can you review this, @bob?')
    await row.getByRole('button', { name: 'Comment', exact: true }).click()
    await expect(row.locator('.mention')).toHaveText('@bob')

    const mail = await mailTo('bob@example.com', { after: started })
    expect(mail.subject).toBe(`alice mentioned you on ${name}`)
    await page.getByRole('button', { name: 'Log out' }).click()
    await signIn(page, 'bob')
    await test.step('the bell counts it, and the inbox opens the comments', async () => {
      await expect(page.getByTestId('notifications-link')).toContainText(/Notifications\s*1/)
      await page.getByTestId('notifications-link').click()
      await page
        .getByTestId('notifications')
        .getByRole('button', { name: `alice mentioned you on ${name} in Globex Logistics` })
        .click()
      await expect(page.getByTestId('linked-comments')).toContainText(`Comments on ${name}`)
      await expect(page.getByTestId('notifications-link')).not.toContainText(/\d/)
    })
    await page.goto(mail.link)
    const linked = page.getByTestId('linked-comments')
    await expect(linked).toContainText(`Comments on ${name}`)
    await expect(linked.locator('.comments__body')).toHaveText('Can you review this, @bob?')

    await test.step('the link at the foot of the mail unsubscribes, after asking', async () => {
      expect(mail.raw).toMatch(/^List-Unsubscribe-Post: List-Unsubscribe=One-Click$/m)
      const unsubscribe = mail.body.match(/https?:\/\/\S+\/unsubscribe\?\S+/)[0]
      await page.goto(unsubscribe)
      await page.getByTestId('unsubscribe').click()
      await expect(page.getByTestId('unsubscribed')).toContainText('no more mention emails')
    })

    await page.goto('/account')
    const prefs = page.getByTestId('mail-preferences')
    await expect(prefs.locator('input[name=mail_mentions]')).not.toBeChecked()
    await prefs.locator('input[name=mail_mentions]').check()
    await expect(prefs).toContainText('Saved.')
    await page.reload()
    await expect(prefs.locator('input[name=mail_mentions]')).toBeChecked()
  })
})
