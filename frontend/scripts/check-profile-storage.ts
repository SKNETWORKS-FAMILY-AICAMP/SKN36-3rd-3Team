/**
 * profileStorage 저장·삭제 실패 시험 (브라우저 없이). Node 22.18+ / 24 로 바로 실행: node scripts/check-profile-storage.ts
 * 실패하면 옛 프로필이 다음 질문에 다시 실리지 않아야 한다 (Codex 검토).
 */
type Store = { data: Map<string, string>; failSet: boolean; failRemove: boolean }
const store: Store = { data: new Map(), failSet: false, failRemove: false }
;(globalThis as unknown as { window: unknown }).window = {
  localStorage: {
    getItem: (k: string) => store.data.get(k) ?? null,
    setItem: (k: string, v: string) => { if (store.failSet) throw new Error('quota'); store.data.set(k, v) },
    removeItem: (k: string) => { if (store.failRemove) throw new Error('blocked'); store.data.delete(k) },
  },
}
const { saveProfile, loadProfile, cleanProfile } = await import('../src/lib/profileStorage.ts')

let failed = 0
const expect = (name: string, ok: boolean) => { if (!ok) failed++; console.log(`${ok ? '✅' : '❌'} ${name}`) }
const old = { household: 'alone' as const, householdSize: 1, birthYear: 1950, incomeStatuses: ['basic_pension' as const] }

expect('정상 저장 후 불러오기', saveProfile(old) && loadProfile()?.birthYear === 1950)
store.failSet = true
expect('수정 저장 실패를 알림', saveProfile({ ...old, birthYear: 1955 }) === false)
expect('수정 실패 뒤 옛 정보도 보내지 않음', loadProfile() === null)
store.failSet = false
expect('다시 저장되면 정상', saveProfile(old) && loadProfile()?.birthYear === 1950)
store.failRemove = true
expect('삭제 실패를 알림', saveProfile(null) === false)
expect('삭제 실패 뒤 옛 정보를 보내지 않음', loadProfile() === null)
store.failRemove = false
expect('모순 값 정리(혼자+4명 → 사람 수 버림)', cleanProfile({ household: 'alone', householdSize: 4 })?.householdSize === null)
expect("'해당 없음'은 다른 수급 상태와 함께면 버림", JSON.stringify(cleanProfile({ incomeStatuses: ['basic_pension', 'none'] })?.incomeStatuses) === '["basic_pension"]')
console.log(failed ? `\n${failed}개 실패` : '\n모두 통과')
process.exit(failed ? 1 : 0)
