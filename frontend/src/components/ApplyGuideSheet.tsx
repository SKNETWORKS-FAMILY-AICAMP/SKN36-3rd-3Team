/**
 * 대화 답변의 '신청 방법 자세히 보기' 창 (아래에서 올라오는 창).
 * 다른 화면으로 가지 않아서 대화가 그대로 남습니다. 정책 상세 API 값을 원문 그대로 보여 줍니다.
 *
 * 순서: 지역 → 👤 지원 대상(원문 일부 + 전체 보기) → 📋 챙겨 갈 서류(확실할 때만) → 📝 신청 방법 원문 → ☎ 전화 → 복지로
 * - 정책을 연달아 누르면 마지막에 누른 정책의 결과만 보여 줍니다 (앞 요청은 취소, 결과도 요청 키로 확인)
 */
import { useEffect, useState } from 'react'
import { getPolicy, isAbortError } from '../api'
import { DEFAULT_CONTACT } from '../api/fixtures'
import { ApiError, type PolicyDetail } from '../types/view'
import BottomSheet from './BottomSheet'
import Paragraphs from './Paragraphs'
import PhoneButton from './PhoneButton'
import { regionLabel } from '../lib/policyText'
import { DocumentsBox, RestrictionBox, TargetBlock } from './PolicyGuideParts'
import SectionHeading from './SectionHeading'

export type GuideTarget = { policyId: string; title: string }

type State =
  | { status: 'loading' }
  | { status: 'ready'; data: PolicyDetail }
  | { status: 'error'; message: string; retryable: boolean }

export default function ApplyGuideSheet({ target, onClose }: { target: GuideTarget | null; onClose: () => void }) {
  const [retry, setRetry] = useState(0)
  const key = target ? `${target.policyId}#${retry}` : null
  const [result, setResult] = useState<{ key: string; state: State } | null>(null)
  const state: State = result && result.key === key ? result.state : { status: 'loading' }

  useEffect(() => {
    if (!target || !key) return
    const controller = new AbortController()
    getPolicy(target.policyId, { signal: controller.signal })
      .then((data) => setResult({ key, state: { status: 'ready', data } }))
      .catch((err: unknown) => {
        if (isAbortError(err)) return
        const notFound = err instanceof ApiError && err.code === 'policy_not_found'
        setResult({
          key,
          state: {
            status: 'error',
            message: notFound ? '이 정책의 자세한 정보를 찾지 못했어요. 129(보건복지상담센터)에 물어보실 수 있어요.' : err instanceof ApiError ? err.message : '정책 정보를 불러오지 못했어요.',
            retryable: !notFound && (err instanceof ApiError ? err.retryable : true),
          },
        })
      })
    return () => controller.abort()
  }, [target, key])

  return (
    <BottomSheet open={target !== null} title={target ? target.title : '신청 방법'} onClose={onClose}>
      {state.status === 'loading' && (
        <p role="status" className="py-8 text-center text-lg text-muted">
          불러오는 중…
        </p>
      )}
      {state.status === 'error' && (
        <div className="flex flex-col gap-3 py-2" role="alert">
          <p className="text-lg leading-relaxed">{state.message}</p>
          {state.retryable && (
            <button type="button" onClick={() => setRetry((n) => n + 1)} className="min-h-12 rounded-button bg-primary px-4 text-lg font-bold text-on-primary">
              다시 불러오기
            </button>
          )}
          <PhoneButton contact={DEFAULT_CONTACT} />
        </div>
      )}
      {state.status === 'ready' && <GuideBody data={state.data} />}
    </BottomSheet>
  )
}

function GuideBody({ data }: { data: PolicyDetail }) {
  const region = regionLabel(data)
  const contacts = data.contacts.length > 0 ? data.contacts : [DEFAULT_CONTACT]
  return (
    <div className="flex flex-col gap-5 [&>*+*]:border-t-2 [&>*+*]:border-primary-dark/70 [&>*+*]:pt-5">
      {(region.text || region.note) && (
        <p className="text-base font-semibold text-primary-dark">
          {region.text && <>📍 {region.text}</>}
          {region.note && <span className="ml-1 font-normal text-muted">· {region.note}</span>}
        </p>
      )}

      {data.bodyIncomplete && (
        <p className="rounded-button bg-accent-soft px-3 py-2 text-base font-semibold leading-snug text-accent-dark">
          원문 일부를 불러오지 못했어요. 아래 복지로 공식 안내나 전화로 확인해 주세요.
        </p>
      )}

      <TargetBlock targetText={data.targetText} selectionCriteriaText={data.selectionCriteriaText} />
      <RestrictionBox items={data.benefitRestrictions} />
      <DocumentsBox applicationText={data.applicationText} />

      <section>
        <SectionHeading emoji="📝">신청 방법</SectionHeading>
        {data.applicationText ? (
          <details open className="mt-2 rounded-button border border-line bg-surface">
            <summary className="flex min-h-12 cursor-pointer items-center px-4 text-base font-bold text-primary-dark">신청 방법 원문</summary>
            <Paragraphs text={data.applicationText} className="px-4 pb-4" />
          </details>
        ) : (
          <p className="mt-1 text-lg leading-relaxed">{data.bodyIncomplete ? '원문을 불러오지 못했어요.' : '신청 방법이 원문에 없어요.'} 아래 전화로 물어보세요.</p>
        )}
      </section>

      <section>
        <SectionHeading emoji="☎">전화로 물어보기</SectionHeading>
        <ul className="mt-2 flex flex-col gap-2">
          {contacts.map((c) => (
            <li key={c.tel}>
              <PhoneButton contact={c} />
            </li>
          ))}
        </ul>
        {data.department && <p className="mt-2 text-sm text-muted">담당: {data.department}</p>}
      </section>

      {data.sourceUrl && (
        <a href={data.sourceUrl} target="_blank" rel="noopener noreferrer" className="flex min-h-12 items-center justify-center rounded-button border border-line bg-surface px-4 text-lg font-bold text-primary-dark underline">
          복지로 공식 안내 보기 ↗<span className="sr-only"> (새 창에서 열림)</span>
        </a>
      )}
      <p className="text-base font-semibold text-ink">받을 수 있는지는 주민센터에서 꼭 확인해 주세요.</p>
    </div>
  )
}
