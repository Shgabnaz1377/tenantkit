import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { ApiError } from '../src/api/client.js'

const api = {
  twoFactorStatus: vi.fn(),
  beginTwoFactor: vi.fn(),
  confirmTwoFactor: vi.fn(),
  disableTwoFactor: vi.fn(),
  newRecoveryCodes: vi.fn(),
}
vi.mock('../src/auth/session.js', () => api)

const { default: TwoFactorSettings } = await import('../src/components/TwoFactorSettings.vue')

async function mounted(status) {
  api.twoFactorStatus.mockResolvedValue(status)
  const wrapper = mount(TwoFactorSettings)
  await flushPromises()
  return wrapper
}

async function click(wrapper, text) {
  const button = wrapper.findAll('button').find((b) => b.text().includes(text))
  await button.trigger('click')
  await flushPromises()
}

beforeEach(() => vi.clearAllMocks())

describe('TwoFactorSettings', () => {
  it('walks through turning it on and shows the recovery codes once', async () => {
    const wrapper = await mounted({ enabled: false, recovery_codes_left: 0 })
    expect(wrapper.find('[data-testid=two-factor-status]').text()).toContain('Off')

    await click(wrapper, 'Turn on two-factor')
    api.beginTwoFactor.mockResolvedValueOnce({
      secret: 'ABCDEFGHIJKLMNOP',
      otpauth_uri: 'otpauth://totp/x',
    })
    await wrapper.find('input[name=two_factor_password]').setValue('pw')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.beginTwoFactor).toHaveBeenCalledWith('pw')
    expect(wrapper.find('[data-testid=two-factor-secret]').text()).toBe('ABCD EFGH IJKL MNOP')
    expect(wrapper.find('a').attributes('href')).toBe('otpauth://totp/x')

    api.confirmTwoFactor.mockResolvedValueOnce(['aaaaa-11111', 'bbbbb-22222'])
    api.twoFactorStatus.mockResolvedValue({ enabled: true, recovery_codes_left: 2 })
    await wrapper.find('input[name=two_factor_code]').setValue(' 123456 ')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.confirmTwoFactor).toHaveBeenCalledWith('123456')
    expect(wrapper.find('[data-testid=recovery-codes]').text()).toContain('aaaaa-11111')
    expect(wrapper.find('[data-testid=two-factor-status]').text()).toContain('On')

    await click(wrapper, "I've saved them")
    expect(wrapper.find('[data-testid=recovery-codes]').exists()).toBe(false)
  })

  it('shows a wrong code next to the field', async () => {
    const wrapper = await mounted({ enabled: false, recovery_codes_left: 0 })
    await click(wrapper, 'Turn on two-factor')
    api.beginTwoFactor.mockResolvedValueOnce({ secret: 'ABCD', otpauth_uri: 'otpauth://x' })
    await wrapper.find('input[name=two_factor_password]').setValue('pw')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    api.confirmTwoFactor.mockRejectedValueOnce(
      new ApiError(400, { code: ["That code doesn't match."] }),
    )
    await wrapper.find('input[name=two_factor_code]').setValue('000000')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(wrapper.find('.field-error').text()).toBe("That code doesn't match.")
  })

  it('turns it off with the password and a code', async () => {
    const wrapper = await mounted({ enabled: true, recovery_codes_left: 10 })
    await click(wrapper, 'Turn off')
    api.disableTwoFactor.mockResolvedValueOnce(undefined)
    api.twoFactorStatus.mockResolvedValue({ enabled: false, recovery_codes_left: 0 })
    await wrapper.find('input[name=manage_password]').setValue('pw')
    await wrapper.find('input[name=manage_code]').setValue('123456')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(api.disableTwoFactor).toHaveBeenCalledWith('pw', '123456')
    expect(wrapper.find('[data-testid=two-factor-status]').text()).toContain('Off')
  })

  it('makes new recovery codes', async () => {
    const wrapper = await mounted({ enabled: true, recovery_codes_left: 3 })
    await click(wrapper, 'New recovery codes')
    api.newRecoveryCodes.mockResolvedValueOnce(['ccccc-33333'])
    await wrapper.find('input[name=manage_password]').setValue('pw')
    await wrapper.find('input[name=manage_code]').setValue('123456')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    expect(wrapper.find('[data-testid=recovery-codes]').text()).toContain('ccccc-33333')
  })
})
