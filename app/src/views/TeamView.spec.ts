import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { orgApi, type OrganizationMember } from '@/api/orgs'
import { useOrgStore } from '@/stores/orgs'
import TeamView from './TeamView.vue'

vi.mock('@/api/orgs', () => ({
  orgApi: { list: vi.fn(), members: vi.fn(), addMember: vi.fn(), removeMember: vi.fn(), updateMember: vi.fn() }
}))

const owner: OrganizationMember = { user_id: 'owner', name: '甲', email: null, role: 'owner' }
const writer: OrganizationMember = { user_id: 'writer', name: '乙', email: 'author@example.org', role: 'writer' }
const mountTeam = () => mount(TeamView, { global: { plugins: [createPinia()] } })

describe('团队成员管理', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(orgApi.list).mockResolvedValue([
      { id: 'a', name: '工作室甲', plan: 'studio', seats: 5, seats_used: 1, role: 'owner' },
      { id: 'b', name: '工作室乙', plan: 'studio', seats: 5, seats_used: 1, role: 'viewer' }
    ])
    vi.mocked(orgApi.members).mockResolvedValue([owner])
    vi.mocked(orgApi.addMember).mockResolvedValue(writer)
    vi.mocked(orgApi.removeMember).mockResolvedValue(undefined)
  })

  it('添加和移除后同步成员计数及团队列表', async () => {
    const view = mountTeam()
    await flushPromises()
    expect(orgApi.members).toHaveBeenCalledTimes(1)
    await view.get('.team-invite input').setValue(writer.email)
    await view.get('.team-invite').trigger('submit')
    await flushPromises()
    expect(view.get('.team-seat').text()).toContain('2 / 5')
    expect(view.get('.team-list button').text()).toContain('2/5')
    expect(useOrgStore().organizations[0]!.seats_used).toBe(2)
    await view.get('tbody button').trigger('click')
    await flushPromises()
    expect(view.get('.team-seat').text()).toContain('1 / 5')
    expect(useOrgStore().organizations[0]!.seats_used).toBe(1)
  })

  it('切换团队后丢弃旧成员请求，清除待发送的邀请', async () => {
    const view = mountTeam()
    await flushPromises()
    await view.get('.team-invite input').setValue('old@example.org')
    let complete!: (members: OrganizationMember[]) => void
    vi.mocked(orgApi.members).mockReturnValueOnce(new Promise(resolve => { complete = resolve }))
    const teams = view.findAll('.team-list > button')
    await teams[1]!.trigger('click')
    expect(view.find('.team-invite').exists()).toBe(false)
    await teams[0]!.trigger('click')
    await flushPromises()
    complete([writer])
    await flushPromises()
    expect(view.get('tbody').text()).toContain(owner.name)
    expect(view.get('tbody').text()).not.toContain(writer.name)
    expect((view.get('.team-invite input').element as HTMLInputElement).value).toBe('')
  })
})
