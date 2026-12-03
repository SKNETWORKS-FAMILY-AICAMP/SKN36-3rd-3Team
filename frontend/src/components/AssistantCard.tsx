/**
 * 대화 화면의 답변 카드 1개 (서버 답변 1회분).
 *
 * answer_status 에 따라 모양이 다릅니다:
 * - success        초록 답변 + 참고한 자료 목록
 * - no_evidence    되묻기 답변. 상황 버튼(SituationChips)은 부모(Chat)가 이 카드 아래에 붙입니다
 * - safety_response 긴급: 빨간 테두리, 안전 안내를 크게, 112·119 전화 버튼. 상황 버튼 없음
 * - error          서버가 답을 만들지 못함 (다시 시도는 부모가 처리)
 * safety_status 가 distress 면 답변 위에 공감 띠를 한 줄 더 보여 줍니다 (answer_status 와 별개 축).
 *
 * - 제목(h2)에 tabIndex=-1 을 둬서 새 답변이 오면 부모가 여기로 포커스를 옮깁니다.
 * - 참고 자료 링크는 http/https 만 링크로 만들고, 그 밖은 글자로만 보여 줍니다.
 * - "소리로 듣기" 버튼: success·no_evidence·safety_response 답변 본문만 읽습니다(출처 목록·error 는 읽지 않음).
 */
import { useState } from 'react'
import type { ChatReply, ChatSource } from '../types/view'
import { speechText } from '../lib/answerText'
import AnswerText from './AnswerText'
import ApplyGuideSheet, { type GuideTarget } from './ApplyGuideSheet'
import PhoneButton from './PhoneButton'
import SpeakButton from './SpeakButton'

type Props = {
  reply: ChatReply
  /** 지역 없이 답한 카드에서 '지역 고르고 다시 찾기'를 누르면 부르는 함수 (대화 화면이 지역 창을 엶) */
  onPickRegion?: () => void
  /** 포커스를 받을 제목에 부모가 ref 를 줍니다 */
  headingRef?: (el: HTMLHeadingElement | null) => void
}

function isHttpUrl(url: string | null): url is string {
  return url !== null && /^https?:\/\//i.test(url)
}

function SourceItem({ source }: { source: ChatSource }) {
  const kind = source.sourceType === 'guideline' ? '공식 안내서' : '복지 정책'
  const pages =
    source.sourceType === 'guideline' && source.pageStart !== null
      ? ` · p.${source.pageStart}${source.pageEnd !== null && source.pageEnd !== source.pageStart ? `~${source.pageEnd}` : ''}`
      : ''
  return (
    <li className="rounded-button border border-line-soft bg-surface-2 px-3 py-2 text-base leading-snug">
      <span className="mr-2 rounded-md bg-info-soft px-2 py-0.5 text-sm font-semibold text-info">{kind}</span>
      {isHttpUrl(source.sourceUrl) ? (
        <a href={source.sourceUrl} target="_blank" rel="noopener noreferrer" className="font-semibold text-primary-dark underline">
          {source.title}
          <span className="sr-only"> (새 창에서 열림)</span>
        </a>
      ) : (
        <span className="font-semibold">{source.title}</span>
      )}
      {pages && <span className="text-muted">{pages}</span>}
    </li>
  )
}

/** 개발용 가짜 답변(mock)이면 실제 정책 답변으로 오해하지 않게 눈에 띄게 표시 */
function ExampleNotice({ show }: { show: boolean }) {
  if (!show) return null
  return (
    <p className="mb-3 rounded-button border-2 border-dashed border-accent bg-surface px-3 py-2 text-sm font-bold text-accent-dark">
      🧪 개발용 가상 답변이에요. 실제 정책 안내가 아니에요.
    </p>
  )
}

/** 신청 방법을 볼 수 있는 정책 출처 (같은 정책 조각이 여러 개면 하나로). 개발용 가짜 답변이면 만들지 않음 */
const GUIDE_MAX = 3
function guideTargets(reply: ChatReply): GuideTarget[] {
  if (reply.isExample) return []
  const seen = new Set<string>()
  const out: GuideTarget[] = []
  for (const s of reply.sources) {
    if (s.sourceType !== 'policy' || !s.parentId || seen.has(s.parentId)) continue
    seen.add(s.parentId)
    out.push({ policyId: s.parentId, title: s.title })
  }
  return out.slice(0, GUIDE_MAX)
}

export default function AssistantCard({ reply, headingRef, onPickRegion }: Props) {
  const [guide, setGuide] = useState<GuideTarget | null>(null)
  if (reply.answerStatus === 'safety_response') {
    return (
      <section className="rounded-card border-[3px] border-danger bg-surface p-5 shadow-sm">
        <ExampleNotice show={reply.isExample} />
        <h2 ref={headingRef} tabIndex={-1} className="text-xl font-bold text-danger outline-none">
          🚨 먼저 안전이 중요해요
        </h2>
        <AnswerText text={reply.answer} className="mt-2 font-semibold" />
        <SpeakButton text={speechText(reply.answer)} />
        <div className="mt-4 flex flex-col gap-2">
          <PhoneButton contact={{ label: '긴급 구조', tel: '119' }} />
          <PhoneButton contact={{ label: '경찰', tel: '112' }} />
        </div>
        <p className="mt-3 text-base leading-relaxed text-muted">복지 상담이 필요하시면 129(보건복지상담센터)로도 전화하실 수 있어요.</p>
      </section>
    )
  }

  const isNoEvidence = reply.answerStatus === 'no_evidence'
  const isError = reply.answerStatus === 'error'
  const tone = isError ? 'border-danger/40 bg-danger-soft' : isNoEvidence ? 'border-accent/60 bg-accent-soft' : 'border-primary/40 bg-primary-soft'
  // 되묻기(선택 버튼이 있는 답)는 Chat 이 선택 버튼 칸으로 따로 보여 준다. 이 카드의 no_evidence 는 못 찾았거나
  // 판단이 어려운 경우라서, 사용자가 말을 덜 한 것처럼 들리는 '조금만 더 알려 주세요' 대신 아래 제목을 쓴다.
  const label = isError ? '답을 만들지 못했어요' : isNoEvidence ? '확인이 더 필요해요' : '답변'
  const labelColor = isError ? 'text-danger' : isNoEvidence ? 'text-accent-dark' : 'text-primary-dark'

  return (
    <section className={`rounded-card border ${tone} p-5`}>
      <ExampleNotice show={reply.isExample} />
      {reply.safetyStatus === 'distress' && (
        <p className="mb-3 rounded-button bg-surface px-3 py-2 text-base font-semibold leading-snug text-ink">
          🤝 많이 힘드셨겠어요. 혼자 애쓰지 않으셔도 돼요. 아래 안내와 함께 129 상담도 받으실 수 있어요.
        </p>
      )}
      <h2 ref={headingRef} tabIndex={-1} className={`text-base font-bold outline-none ${labelColor}`}>
        {label}
      </h2>
      <AnswerText text={reply.answer} className="mt-2" />
      {!isError && <SpeakButton text={speechText(reply.answer)} />}

      {reply.profileStatus === 'unavailable' && !isError && (
        <p role="status" className="mt-3 rounded-button border border-danger bg-surface px-3 py-2 text-base leading-snug text-ink">
          우리 집 정보를 불러오지 못했어요. 저장된 정보 없이 안내해 드렸어요.
        </p>
      )}
      {reply.profileStatus === 'disabled' && !isError && (
        <p className="mt-3 text-base text-muted">이번 답변에는 저장된 우리 집 정보를 사용하지 않았어요.</p>
      )}
      {reply.profileStatus === 'not_found' && !isError && (
        <p className="mt-3 text-base text-muted">저장된 우리 집 정보가 없어요.</p>
      )}
      {reply.profileUsed && !isError && (
        <p className="mt-3 rounded-button bg-surface px-3 py-2 text-base leading-snug text-muted">
          🏠 저장된 우리 집 정보를 불러왔어요. 답변에 맞는 내용이 있을 때만 참고해요. 받을 수 있는지는 주민센터에서 꼭 확인해 주세요.
        </p>
      )}

      {reply.regionHint && onPickRegion && !isError && (
        <button
          type="button"
          onClick={onPickRegion}
          className="mt-4 flex min-h-14 w-full items-center gap-2 rounded-button border-2 border-primary bg-primary-soft px-4 py-2 text-left text-lg font-bold text-primary-dark hover:bg-surface"
        >
          <span aria-hidden>📍</span>
          <span className="min-w-0 flex-1">지역 고르고 다시 찾기</span>
          <span aria-hidden className="text-xl">›</span>
        </button>
      )}

      {!isError && guideTargets(reply).length > 0 && (
        <div className="mt-4 flex flex-col gap-2">
          {guideTargets(reply).map((t) => (
            <button
              key={t.policyId}
              type="button"
              onClick={() => setGuide(t)}
              className="flex min-h-14 w-full items-center gap-2 rounded-button border-2 border-primary bg-surface px-4 py-2 text-left text-lg font-bold text-primary-dark hover:bg-primary-soft"
            >
              <span aria-hidden>📝</span>
              <span className="min-w-0 flex-1">
                <span className="block">신청 방법 자세히 보기</span>
                <span className="block text-base font-semibold text-ink">{t.title}</span>
              </span>
              <span aria-hidden className="text-xl">›</span>
            </button>
          ))}
          <ApplyGuideSheet target={guide} onClose={() => setGuide(null)} />
        </div>
      )}

      {reply.sources.length > 0 && (
        <div className="mt-4">
          <p className="text-base font-semibold text-ink">받을 수 있는지는 주민센터에서 꼭 확인해 주세요.</p>
          <details className="mt-2 rounded-button border border-line bg-surface">
            <summary className="flex min-h-12 cursor-pointer items-center px-4 text-base font-bold text-primary-dark">
              참고한 자료 {reply.sources.length}개 보기
            </summary>
            <ul className="flex flex-col gap-2 px-3 pb-3">
              {reply.sources.map((s, i) => (
                <SourceItem key={`${s.parentId ?? s.title}-${i}`} source={s} />
              ))}
            </ul>
          </details>
        </div>
      )}
    </section>
  )
}
