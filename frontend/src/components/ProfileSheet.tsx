/**
 * '🏠 우리 집 정보' 입력 창 (모두 선택). 검색에는 쓰지 않고, 찾은 정책의 조건을 설명하거나 이미 아는 것을 다시 묻지 않는 데만 씁니다.
 * 서버에 저장하고 현재 브라우저 세션으로 조회하며, 언제든 지울 수 있습니다.
 */
import { useState } from 'react'
import { HOUSEHOLD_LABEL, INCOME_LABEL, cleanProfile } from '../lib/profileStorage'
import type { UserProfile } from '../types/view'
import BottomSheet from './BottomSheet'
import SectionHeading from './SectionHeading'

type Props = {
  open: boolean
  initial: UserProfile | null
  onClose: () => void
  saving: boolean
  error: string | null
  onSave: (p: UserProfile | null) => Promise<void>
}

const optionBase = 'flex min-h-12 items-center gap-2 rounded-button border px-3 py-2 text-lg'

export default function ProfileSheet({ open, initial, onClose, onSave, saving, error }: Props) {
  // 열 때마다 저장된 값으로 시작 (key 로 다시 그림)
  return (
    <BottomSheet open={open} title="🏠 우리 집 정보" onClose={onClose}>
      {open && <ProfileForm key={JSON.stringify(initial)} initial={initial} onSave={onSave} saving={saving} error={error} />}
    </BottomSheet>
  )
}

function ProfileForm({ initial, onSave, saving, error }: { initial: UserProfile | null; onSave: (p: UserProfile | null) => Promise<void>; saving: boolean; error: string | null }) {
  const [household, setHousehold] = useState<UserProfile['household']>(initial?.household ?? null)
  const [size, setSize] = useState<string>(initial?.householdSize ? String(initial.householdSize) : '')
  const [birth, setBirth] = useState<string>(initial?.birthYear ? String(initial.birthYear) : '')
  const [incomes, setIncomes] = useState<UserProfile['incomeStatuses']>(initial?.incomeStatuses ?? [])
  const [year] = useState(() => new Date().getFullYear())   // 렌더마다 다시 계산하지 않게
  const birthNum = Number(birth)
  const birthError = birth !== '' && !(Number.isInteger(birthNum) && birthNum >= 1900 && birthNum <= year)

  // '해당 없음'·'잘 모름'은 다른 것과 함께 고를 수 없어요
  function toggleIncome(v: UserProfile['incomeStatuses'][number]) {
    const exclusive = v === 'none' || v === 'unknown'
    setIncomes((prev) => {
      if (prev.includes(v)) return prev.filter((x) => x !== v)
      return exclusive ? [v] : [...prev.filter((x) => x !== 'none' && x !== 'unknown'), v]
    })
  }

  // 함께 사는 형태에 맞는 사람 수만 고를 수 있어요
  const sizeOptions = household === 'alone' ? [1] : household === 'elderly_couple' ? [2]
    : household === 'with_family' || household === 'with_grandchild' ? [2, 3, 4, 5, 6, 7, 8, 9, 10] : [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
  function pickHousehold(next: UserProfile['household']) {
    setHousehold(next)
    if (next === 'alone') setSize('1')
    else if (next === 'elderly_couple') setSize('2')
    else if (size && !(next === null ? [1, 2, 3, 4, 5, 6, 7, 8, 9, 10] : [2, 3, 4, 5, 6, 7, 8, 9, 10]).includes(Number(size))) setSize('')
  }

  function save() {
    if (birthError || saving) return
    void onSave(cleanProfile({ household, householdSize: size ? Number(size) : null, birthYear: birth ? birthNum : null, incomeStatuses: incomes }))
  }

  return (
    <div className="flex flex-col gap-5">
      <p className="rounded-button bg-primary-soft px-3 py-2 text-base leading-snug text-ink">
        모두 <b>선택</b>이에요. 찾은 복지가 우리 집에 맞는지 설명하고, 이미 아는 건 다시 묻지 않는 데만 써요. 받을 수 있는지는 주민센터에서 꼭 확인해 주세요.
      </p>

      <fieldset disabled={saving} className="flex flex-col gap-2">
        <legend className="mb-2 w-full"><SectionHeading emoji="👥">함께 사는 형태</SectionHeading></legend>
        {(Object.keys(HOUSEHOLD_LABEL) as NonNullable<UserProfile['household']>[]).map((k) => (
          <label key={k} className={`${optionBase} ${household === k ? 'border-primary bg-primary-soft font-bold' : 'border-line bg-surface'}`}>
            <input type="radio" name="household" checked={household === k} onChange={() => pickHousehold(k)} className="size-5" />
            {HOUSEHOLD_LABEL[k]}
          </label>
        ))}
        <label className={`${optionBase} ${household === null ? 'border-primary bg-primary-soft font-bold' : 'border-line bg-surface'}`}>
          <input type="radio" name="household" checked={household === null} onChange={() => pickHousehold(null)} className="size-5" />
          말하지 않을게요
        </label>
      </fieldset>

      <div>
        <SectionHeading emoji="🔢">함께 사는 사람 수 (나 포함)</SectionHeading>
        <select disabled={saving} id="profile-size" value={size} onChange={(e) => setSize(e.target.value)} className="mt-2 min-h-12 w-full rounded-button border border-line bg-surface px-3 text-lg" aria-label="함께 사는 사람 수">
          <option value="">말하지 않을게요</option>
          {sizeOptions.map((n) => (
            <option key={n} value={n}>{n}명</option>
          ))}
        </select>
        <p className="mt-1 text-sm text-muted">정책의 '가구원 수'는 주민등록 등으로 따로 정해질 수 있어요.</p>
      </div>

      <div>
        <SectionHeading emoji="🎂">태어난 해</SectionHeading>
        <input disabled={saving} id="profile-birth" inputMode="numeric" value={birth} onChange={(e) => setBirth(e.target.value.replace(/[^0-9]/g, '').slice(0, 4))}
          placeholder="예) 1950" aria-label="태어난 해" aria-invalid={birthError}
          className="mt-2 min-h-12 w-full rounded-button border border-line bg-surface px-3 text-lg" />
        {birthError && <p role="alert" className="mt-1 text-base font-semibold text-danger">1900년부터 {year}년 사이로 적어 주세요.</p>}
      </div>

      <fieldset disabled={saving} className="flex flex-col gap-2">
        <legend className="mb-2 w-full"><SectionHeading emoji="🧾">받고 있는 것 (여러 개 가능)</SectionHeading></legend>
        {(Object.keys(INCOME_LABEL) as UserProfile['incomeStatuses'][number][]).map((k) => (
          <label key={k} className={`${optionBase} ${incomes.includes(k) ? 'border-primary bg-primary-soft font-bold' : 'border-line bg-surface'}`}>
            <input type="checkbox" checked={incomes.includes(k)} onChange={() => toggleIncome(k)} className="size-5" />
            {INCOME_LABEL[k]}
          </label>
        ))}
      </fieldset>

      <p className="text-sm leading-relaxed text-muted">
        이 정보는 <b>서버에 저장</b>되며 현재 브라우저의 세션으로 불러와요. 쿠키를 지우거나 다른 기기로 접속하면 기존 정보를 불러오지 못할 수 있어요. 질문하실 때 서버와 AI에 전달될 수 있어요.
        다만 이 정보를 참고한 답변 글은 대화 기록에 남을 수 있어요. 부모님 등 다른 분 이야기를 물으시면 이 정보는 쓰지 않아요.
      </p>

      {error && <p role="alert" className="text-base font-semibold text-danger">{error}</p>}
      <div className="flex flex-col gap-2" aria-busy={saving}>
        <button type="button" onClick={save} disabled={birthError || saving} className="min-h-14 rounded-button bg-primary px-4 text-xl font-bold text-on-primary disabled:opacity-50">
          {saving ? '처리 중…' : '저장하기'}
        </button>
        <button type="button" onClick={() => void onSave(null)} disabled={saving} className="min-h-12 rounded-button border border-line bg-surface px-4 text-lg font-bold text-danger">
          모두 지우기
        </button>
      </div>
    </div>
  )
}
