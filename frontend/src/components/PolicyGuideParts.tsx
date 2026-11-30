/**
 * 정책 안내 조각 (대화의 '신청 방법 자세히 보기' 창과 정책 상세 화면이 함께 씁니다).
 * 모두 복지로 원문을 글자 그대로 보여 주고, 짧게 줄인 곳에는 '다른 조건도 확인' 을 붙입니다 (lib/policyText.ts 규칙).
 */
import { requiredDocuments, targetExcerpt } from '../lib/policyText'
import type { BenefitRestriction } from '../types/view'
import Paragraphs from './Paragraphs'
import SectionHeading from './SectionHeading'

/** 원문을 접어 두는 칸. 값이 없으면 숨김 */
function RawText({ title, text }: { title: string; text: string | null }) {
  if (!text) return null
  return (
    <div>
      <h4 className="text-base font-bold text-muted">{title}</h4>
      <Paragraphs text={text} className="mt-1" />
    </div>
  )
}

/**
 * 👤 지원 대상: 원문 앞부분 + (조건이 더 있으면) '다른 조건도 꼭 확인해 주세요' + 전체 원문·선정 기준 펼치기.
 * '요약'이라고 부르지 않습니다 (뒤의 소득·제외 조건이 빠져 보일 수 있어서).
 */
export function TargetBlock({ targetText, selectionCriteriaText }: { targetText: string | null; selectionCriteriaText: string | null }) {
  const ex = targetExcerpt(targetText)
  if (!ex && !selectionCriteriaText) return null
  const needsMore = !ex || ex.truncated || Boolean(selectionCriteriaText && selectionCriteriaText.trim() !== (targetText ?? '').trim())
  return (
    <section>
      <SectionHeading emoji="👤">지원 대상</SectionHeading>
      {ex && (
        <p className="mt-2 text-lg leading-relaxed">
          {ex.excerpt}
          <span className="ml-1 text-sm font-semibold text-muted">(원문 일부)</span>
        </p>
      )}
      {needsMore && (
        <p className="mt-1 rounded-button bg-accent-soft px-3 py-2 text-base font-semibold leading-snug text-accent-dark">
          제외 대상 등 다른 조건도 꼭 확인해 주세요.
        </p>
      )}
      {needsMore && (
        <details className="mt-2 rounded-button border border-line bg-surface">
          <summary className="flex min-h-12 cursor-pointer items-center px-4 text-base font-bold text-primary-dark">대상 조건 전체 보기</summary>
          <div className="flex flex-col gap-3 px-4 pb-4">
            <RawText title="누가 받을 수 있나요 (원문)" text={targetText} />
            {selectionCriteriaText && selectionCriteriaText.trim() !== (targetText ?? '').trim() && (
              <RawText title="선정 기준 (원문)" text={selectionCriteriaText} />
            )}
          </div>
        </details>
      )}
    </section>
  )
}

/**
 * 📋 서류 안내 상자: 신청 원문에서 서류 안내 부분을 찾았을 때만 보여 줍니다(못 찾거나 애매하면 안 그림).
 * 완전한 목록이 아닐 수 있어 '원문 일부'로 표시하고, 항상 '다른 서류가 더 필요할 수 있어요' 를 붙입니다.
 * 신청 방법 원문은 이 상자 바로 아래(창)나 '자세한 내용'(상세 화면)에서 볼 수 있습니다.
 */
export function DocumentsBox({ applicationText }: { applicationText: string | null }) {
  const docs = requiredDocuments(applicationText)
  if (!docs) return null
  return (
    <section className="rounded-card border-2 border-primary/40 bg-primary-soft p-4" aria-label="서류 안내 (원문 일부)">
      <h3 className="flex items-center gap-1 text-lg font-bold">
        <span aria-hidden>📋</span> 서류 안내
        <span className="ml-1 text-sm font-semibold text-muted">(원문 일부 · {docs.label})</span>
      </h3>
      <ul className="mt-2 flex flex-col gap-1.5">
        {docs.items.map((item, i) => (
          <li key={i} className="flex gap-2 text-lg leading-snug">
            <span aria-hidden className="mt-[0.1em] shrink-0 font-bold text-primary-dark">•</span>
            <span className="min-w-0">{item}</span>
          </li>
        ))}
      </ul>
      <p className="mt-2 text-sm font-semibold text-muted">다른 서류가 더 필요할 수 있어요. 신청 방법 원문과 담당 기관에서 꼭 확인해 주세요.</p>
    </section>
  )
}

/**
 * ⚠️ 함께 받기·다시 받기 제한: 정책 원문에 적힌 '다른 지원을 받고 있으면 제외', '중복 불가', '5년 이내 받은 자 제외' 같은 문장을
 * **원문 그대로** 보여 줍니다(LLM 이 찾고, 원문에 글자 그대로 있는 문장만). 받을 수 있다/없다를 판정하지 않습니다.
 */
export function RestrictionBox({ items }: { items: BenefitRestriction[] }) {
  if (!items.length) return null
  return (
    <section className="rounded-card border-2 border-accent bg-accent-soft p-4" aria-label="함께 받기·다시 받기 제한 (원문 일부)">
      <h3 className="flex items-center gap-1 text-lg font-bold text-ink">
        <span aria-hidden>⚠️</span> 함께 받기·다시 받기 제한
        <span className="ml-1 text-sm font-semibold text-muted">(원문 일부)</span>
      </h3>
      <p className="mt-1 text-base leading-snug text-ink">이미 받고 있거나 받은 지원이 있으면 이 지원을 못 받거나 줄어들 수 있어요.</p>
      <ul className="mt-2 flex flex-col gap-1.5">
        {items.map((it, i) => (
          <li key={i} className="flex gap-2 text-lg leading-snug">
            <span aria-hidden className="mt-[0.1em] shrink-0 font-bold text-accent-dark">•</span>
            <span className="min-w-0">“{it.quote}”</span>
          </li>
        ))}
      </ul>
      <p className="mt-2 text-sm font-semibold text-muted">지금 받고 있는 지원이 있다면 담당 기관에 함께 받을 수 있는지 꼭 물어보세요.</p>
    </section>
  )
}
