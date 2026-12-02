/**
 * 대화 화면 (/chat). 홈에서 첫 질문을 받아 시작하고, 같은 화면에서 계속 이어서 질문합니다.
 *
 * 구조 (초보자용 설명)
 * - 화면에 보이는 메시지 목록(messages)은 이 컴포넌트의 메모리에만 있습니다. 새로고침하면 사라집니다.
 * - "두 번째 질문"은 새 페이지가 아니라, 같은 대화 식별자(sessionId)로 서버에 한 번 더 묻는 것입니다.
 *   서버가 그 식별자로 앞 대화를 읽어 이어 줍니다. 앞 질문·답변을 UI가 다시 보내지 않습니다.
 * - 질문·지역은 주소(URL)에 넣지 않습니다. 첫 질문은 홈에서 라우터 state 로 받고, 받자마자 지웁니다
 *   (뒤로가기·새로고침으로 같은 질문이 자동으로 다시 전송되지 않게).
 * - 요청은 "보낼 것(pending)"이 생길 때마다 useEffect 가 한 번 보냅니다. 페이지를 떠나면 취소합니다.
 *   30초가 지나면 시간 초과로 처리합니다.
 *
 * - 대화 중에 화면 지역과 다른 지역(예: 어머니 사시는 곳)을 고르면, 서버가 준 "대화별 지역 기록"을 보관했다가
 *   다음 질문에 돌려보냅니다. 대화가 길어져도 그 지역을 잊지 않게 하는 임시 방식입니다 (Django 연결 뒤 서버 저장으로 교체).
 *
 * 아직 안 하는 것 (백엔드 답 대기, docs/claude-backend-questions-request.md)
 * - 지역을 서버에 보내기, 새로고침 뒤 대화 복원, 서버 기록 삭제, 실제 서버 연결(지금은 mock).
 */
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { chat, isAbortError } from '../api'
import AssistantCard from '../components/AssistantCard'
import BigButton from '../components/BigButton'
import ErrorBox from '../components/ErrorBox'
import Header from '../components/Header'
import MicButton, { SpeechStatus } from '../components/MicButton'
import PhoneButton from '../components/PhoneButton'
import RegionSheet from '../components/RegionSheet'
import SituationChips from '../components/SituationChips'
import { clearSessionId, loadConversationRegion, loadSessionId, saveConversationRegion, saveSessionId } from '../lib/chatSession'
import { loadProfileForChat } from '../lib/profileStorage'
import { loadRegion, saveRegion } from '../lib/regionStorage'
import { appendTranscript, stopSpeaking } from '../lib/speech'
import { useSpeechInput } from '../lib/useSpeechInput'
import { ApiError, QUESTION_MAX_LENGTH, type ChatReply, type RegionSelection } from '../types/view'

const TIMEOUT_MS = 120_000

type Message = { id: number; role: 'user'; text: string } | { id: number; role: 'assistant'; reply: ChatReply }

type SendState =
  | { status: 'idle' }
  | { status: 'sending' }
  | { status: 'error'; text: string; message: string; retryable: boolean }

/** 홈에서 넘어올 때 라우터 state 에 담기는 값 */
type IncomingState = { question?: unknown } | null

function readIncomingQuestion(state: unknown): string | null {
  const s = state as IncomingState
  const q = s && typeof s === 'object' && typeof s.question === 'string' ? s.question.trim() : ''
  return q && q.length <= QUESTION_MAX_LENGTH ? q : null
}

/** 이 답변 바로 앞의 사용자 말 (지역을 고른 뒤 다시 보낼 질문) */
function lastUserText(messages: Message[], index: number): string | null {
  for (let i = index - 1; i >= 0; i--) {
    const m = messages[i]
    if (m.role === 'user') return m.text
  }
  return null
}

export default function Chat() {
  const location = useLocation()
  const navigate = useNavigate()
  // 화면 지역 (선택 사항). 지역 없이 답한 카드에서 '지역 고르고 다시 찾기'로 바꿀 수 있다
  const [region, setRegion] = useState<RegionSelection | null>(() => loadRegion())
  /** 지역 창을 연 카드의 원래 질문. 지역을 고르면 그 질문을 고른 지역으로 다시 보낸다 */
  const [regionAskFor, setRegionAskFor] = useState<string | null>(null)

  const nextId = useRef(1)
  const sessionRef = useRef<string | null>(loadSessionId())
  // 대화 중에 고른 지역(서버가 준 기록). 내용은 읽지 않고 다음 질문에 그대로 돌려보냅니다
  const conversationRegionRef = useRef(loadConversationRegion(sessionRef.current))
  /** 이 탭에 이전 대화 식별자가 있었는데 화면이 비어 있음 = 새로고침·재진입 */
  const [hadPreviousSession] = useState(() => sessionRef.current !== null)
  const [memoryOff, setMemoryOff] = useState(false)
  const [profileUnavailable, setProfileUnavailable] = useState(false)

  // 첫 질문: 홈에서 state 로 받은 것을 "보낼 것"과 메시지 목록에 넣고 시작
  const [initialQuestion] = useState(() => readIncomingQuestion(location.state))
  const [messages, setMessages] = useState<Message[]>(() =>
    initialQuestion ? [{ id: nextId.current++, role: 'user', text: initialQuestion }] : [],
  )
  const [pending, setPending] = useState<{ id: number; text: string } | null>(() =>
    initialQuestion ? { id: 0, text: initialQuestion } : null,
  )
  const [send, setSend] = useState<SendState>(initialQuestion ? { status: 'sending' } : { status: 'idle' })

  const [draft, setDraft] = useState('')
  const [draftError, setDraftError] = useState<string | null>(null)
  const [confirmReset, setConfirmReset] = useState(false)
  const [focusId, setFocusId] = useState<number | null>(null)

  // 음성 인식 결과는 "지금 입력칸에 있는 글" 뒤에 붙입니다. 듣는 중에 직접 고친 내용도 지킵니다
  const draftRef = useRef(draft)
  useEffect(() => {
    draftRef.current = draft
  }, [draft])
  const speech = useSpeechInput((text) => {
    const next = appendTranscript(draftRef.current, text, QUESTION_MAX_LENGTH)
    if (next === null) {
      setDraftError(`${QUESTION_MAX_LENGTH}자를 넘어서 방금 말씀은 넣지 못했어요. 글을 조금 줄이고 다시 말씀해 주세요.`)
      return
    }
    draftRef.current = next
    setDraft(next)
    setDraftError(null)
  })
  const listening = speech.status !== 'idle'

  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const headingRefs = useRef(new Map<number, HTMLHeadingElement>())
  const resetHeadingRef = useRef<HTMLHeadingElement>(null)

  // 받은 첫 질문은 바로 지웁니다 (뒤로가기·새로고침 시 자동 재전송 방지)
  useEffect(() => {
    if (location.state) navigate(`${location.pathname}${location.search}`, { replace: true, state: null })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // "보낼 것"이 생기면 한 번 요청. 페이지를 떠나면 취소
  useEffect(() => {
    if (!pending) return
    const controller = new AbortController()
    let timedOut = false
    const timer = window.setTimeout(() => {
      timedOut = true
      controller.abort()
      setSend({ status: 'error', text: pending.text, message: '답을 기다리는 시간이 너무 길어요. 다시 시도해 주세요.', retryable: true })
      setPending(null)
    }, TIMEOUT_MS)

    const conversationRegion = sessionRef.current ? conversationRegionRef.current : null
    // 매 질문마다 서버에서 현재 프로필을 조회. 실패하면 프로필 없이 질문을 보냅니다.
    loadProfileForChat({ signal: controller.signal })
      .then((profile) => {
        if (!controller.signal.aborted) setProfileUnavailable(false)
        return profile
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) throw err
        setProfileUnavailable(true)
        return null
      })
      .then((profile) => {
        controller.signal.throwIfAborted()
        return chat({ question: pending.text, sessionId: sessionRef.current, region, conversationRegion, profile }, { signal: controller.signal })
      })
      .then((reply) => {
        if (controller.signal.aborted) return
        if (reply.sessionId) {
          if (reply.sessionId !== sessionRef.current) conversationRegionRef.current = null // 새 대화: 앞 기록은 쓰지 않음
          sessionRef.current = reply.sessionId
          saveSessionId(reply.sessionId)
          setMemoryOff(false)
          const update = reply.conversationRegion
          if (update?.record && (update.action === 'set' || update.action === 'clear')) {
            conversationRegionRef.current = update.record
            saveConversationRegion(update.record)
          }
        } else {
          setMemoryOff(true)
        }
        const id = nextId.current++
        setMessages((prev) => [...prev, { id, role: 'assistant', reply }])
        setFocusId(id)
        setSend({ status: 'idle' })
        setPending(null)
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted || isAbortError(err) || timedOut) return
        const error =
          err instanceof ApiError
            ? { message: err.message, retryable: err.retryable }
            : { message: '답을 가져오지 못했어요. 잠시 후 다시 시도해 주세요.', retryable: true }
        setSend({ status: 'error', text: pending.text, ...error })
        setPending(null)
      })
      .finally(() => window.clearTimeout(timer))

    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
  }, [pending])

  // 새 답변이 화면에 붙은 뒤 그 제목으로 포커스 이동 (화면 읽기 프로그램·키보드 사용자)
  useEffect(() => {
    if (focusId === null) return
    const el = headingRefs.current.get(focusId)
    el?.focus()
    setFocusId(null)
  }, [focusId, messages])

  const sending = send.status === 'sending'

  function submitText(text: string) {
    const trimmed = text.trim()
    if (!trimmed) {
      setDraftError('궁금한 내용을 적어 주세요.')
      return
    }
    if (trimmed.length > QUESTION_MAX_LENGTH) {
      setDraftError(`${QUESTION_MAX_LENGTH}자까지 적을 수 있어요. 지금 ${trimmed.length}자예요.`)
      return
    }
    if (sending) return
    // 새 질문을 보내면 듣기·읽기를 정리합니다 (늦게 온 인식 결과가 빈 입력칸에 들어가지 않게)
    speech.abort()
    stopSpeaking()
    setDraftError(null)
    setDraft('')
    setMessages((prev) => [...prev, { id: nextId.current++, role: 'user', text: trimmed }])
    setSend({ status: 'sending' })
    setPending({ id: nextId.current++, text: trimmed })
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault()
    if (listening) return
    submitText(draft)
  }

  /** 지역 창에서 고른 뒤: 화면 지역을 바꾸고(대화별 지역 기록은 서버가 화면 변경으로 보고 정리) 원래 질문을 다시 보냄 */
  function handlePickRegion(next: RegionSelection) {
    if (sending) return   // 답을 기다리는 중이면 지역만 바뀌고 다시 찾지 않는 상태가 되므로 막는다
    const question = regionAskFor
    saveRegion(next)
    setRegion(next)
    setRegionAskFor(null)
    if (question) submitText(question)
  }

  /** 실패한 메시지를 같은 내용으로 다시 보냄 (메시지 목록에는 이미 있음) */
  function retry() {
    if (send.status !== 'error') return
    const text = send.text
    setSend({ status: 'sending' })
    setPending({ id: nextId.current++, text })
  }

  function resetConversation() {
    speech.abort()
    stopSpeaking()
    sessionRef.current = null
    conversationRegionRef.current = null
    clearSessionId()
    setMessages([])
    setSend({ status: 'idle' })
    setPending(null)
    setDraft('')
    setDraftError(null)
    setMemoryOff(false)
    setConfirmReset(false)
    textareaRef.current?.focus()
  }

  // 추가 질문이 있는 경우에만 Agent의 선택지를 표시한다. 임의의 예시 선택지를 사용하지 않는다.
  const last = messages[messages.length - 1]
  const followUp = last?.role === 'assistant' ? last.reply.followUp : null
  const showChips = Boolean(followUp && !sending)

  const draftLength = draft.trim().length
  const describedBy = ['chat-help', draftError ? 'chat-error' : null].filter(Boolean).join(' ')

  return (
    <>
      <Header title="복지 상담" showBack />
      <main className="px-[1.125rem] pb-10 pt-4">
        {hadPreviousSession && messages.length === 0 && (
          <p role="status" className="mt-4 rounded-card border border-line bg-surface p-4 text-base leading-relaxed">
            이전 대화 내용은 화면에서 사라졌어요. 계속 질문하시면 서버가 기억하는 범위에서 이어서 답해 드려요. 처음부터 하시려면 아래 "새로 시작"을 눌러 주세요.
          </p>
        )}

        {messages.length === 0 && !hadPreviousSession && (
          <p className="mt-4 text-lg leading-relaxed">궁금한 복지를 아래에 적어 주세요. 답을 보시고 이어서 더 물어보실 수 있어요.</p>
        )}

        {profileUnavailable && <p role="status" className="mt-2 text-base text-muted">우리 집 정보를 불러오지 못해 이번 질문에는 해당 정보를 사용하지 않아요.</p>}

        {/* 대화 목록. 새 답변은 aria-live 로 알리고 제목으로 포커스를 옮깁니다 */}
        <ol aria-live="polite" aria-label="대화" className="mt-4 flex flex-col gap-3">
          {messages.map((m, index) =>
            m.role === 'user' ? (
              <li key={m.id} className="flex justify-end">
                <p className="max-w-[85%] rounded-card rounded-br-md border border-line bg-surface px-4 py-3 text-lg leading-relaxed shadow-sm">
                  <span className="sr-only">내 말: </span>
                  {m.text}
                </p>
              </li>
            ) : m.reply.followUp ? null : (
              <li key={m.id} className="scroll-mt-24">
                <AssistantCard
                  reply={m.reply}
                  // 가장 최근 답변에서만, 답을 기다리는 중이 아닐 때만 (오래된 짧은 질문을 지금 대화로 다시 보내 주제가 섞이지 않게)
                  onPickRegion={m.reply.regionHint && index === messages.length - 1 && !sending
                    ? () => setRegionAskFor(lastUserText(messages, index)) : undefined}
                  headingRef={(el) => {
                    if (el) headingRefs.current.set(m.id, el)
                    else headingRefs.current.delete(m.id)
                  }}
                />
              </li>
            ),
          )}
          {sending && (
            <li>
              <div role="status" className="rounded-card border border-line bg-surface p-5 text-center">
                <p className="text-2xl" aria-hidden>
                  🔎
                </p>
                <p className="mt-2 text-lg font-bold">답을 찾고 있어요, 잠시만요…</p>
                <p className="mt-1 text-base text-muted">보통 몇 초면 돼요</p>
              </div>
            </li>
          )}
        </ol>

        {send.status === 'error' && (
          <div className="mt-3">
            <ErrorBox message={send.message} retryable={send.retryable} onRetry={retry} alternative={{ label: '홈으로 가기', to: '/' }} />
            {send.retryable && <p className="mt-1 text-sm text-muted">다시 시도하면 같은 내용이 대화에 두 번 남을 수 있어요.</p>}
          </div>
        )}

        {showChips && (
          <div className="mt-3">
            <SituationChips
              followUp={followUp!}
              disabled={sending}
              onPick={submitText}
            />
          </div>
        )}

        {/* 이어서 입력 */}
        <form onSubmit={handleSubmit} className="mt-4 rounded-card border border-line bg-surface p-5 shadow-sm">
          <label htmlFor="chat-input" className="block text-lg font-bold leading-snug">
            이어서 말씀해 주세요
          </label>
          <p id="chat-help" className="mt-1 text-sm text-muted">
            앞에서 하신 말씀에 이어서 답해 드려요. 🎤를 누르면 말로 하실 수 있어요. 이름·전화번호·주민번호는 적거나 말하지 마세요.
          </p>
          <div className="mt-2 flex items-stretch gap-2">
          <textarea
            id="chat-input"
            ref={textareaRef}
            value={draft}
            onChange={(e) => {
              setDraft(e.target.value)
              if (draftError) setDraftError(null)
            }}
            rows={3}
            disabled={sending}
            aria-describedby={describedBy}
            aria-invalid={draftError ? true : undefined}
            placeholder="예: 돈이 없어서요"
            className="min-w-0 flex-1 rounded-button border-2 border-line bg-surface p-3 text-lg leading-relaxed focus:border-primary disabled:bg-surface-2"
          />
          <MicButton speech={speech} disabled={sending} />
          </div>
          <SpeechStatus speech={speech} />
          <div className="mt-1 flex items-center justify-between text-sm text-muted">
            <span>
              {draftLength}/{QUESTION_MAX_LENGTH}자
            </span>
          </div>
          {draftError && (
            <p id="chat-error" role="alert" className="mt-1 text-base font-semibold text-danger">
              {draftError}
            </p>
          )}
          <BigButton type="submit" disabled={sending || listening} className="mt-3 min-h-16! text-xl">
            이어서 보내기
          </BigButton>
          {memoryOff && (
            <p role="status" className="mt-2 text-sm leading-snug text-accent-dark">
              지금은 서버가 대화를 기억하지 않아요. 앞서 말씀하신 내용은 다시 적어 주셔야 해요.
            </p>
          )}
        </form>

        {/* 새로 시작 */}
        <div className="mt-3">
          {confirmReset ? (
            <div role="group" aria-labelledby="reset-heading" className="rounded-card border border-line bg-surface p-4">
              <p id="reset-heading" ref={resetHeadingRef} tabIndex={-1} className="text-lg font-bold outline-none">
                지금까지 대화를 지우고 새로 시작할까요?
              </p>
              <p className="mt-1 text-sm text-muted">화면의 대화가 지워지고 앞서 말씀하신 내용은 이어지지 않아요.</p>
              <div className="mt-3 flex flex-col gap-2">
                <BigButton onClick={resetConversation}>네, 새로 시작할게요</BigButton>
                <BigButton variant="secondary" onClick={() => setConfirmReset(false)}>
                  아니요, 계속할게요
                </BigButton>
              </div>
            </div>
          ) : (
            <button
              type="button"
              disabled={sending || messages.length === 0}
              onClick={() => {
                setConfirmReset(true)
                window.setTimeout(() => resetHeadingRef.current?.focus(), 0)
              }}
              className="min-h-12 w-full rounded-button border border-line bg-surface px-4 py-2 text-base font-semibold text-ink hover:bg-surface-2 disabled:opacity-50"
            >
              🗑 새로 시작
            </button>
          )}
        </div>

        {/* 전화 */}
        <section className="mt-6 rounded-card border-2 border-accent bg-surface p-4 text-center">
          <p className="text-base text-muted">전화로 물어보고 싶으시면</p>
          <div className="mt-3">
            <PhoneButton contact={{ label: '보건복지상담센터', tel: '129' }} />
          </div>
        </section>
      </main>
      <RegionSheet open={regionAskFor !== null} onClose={() => setRegionAskFor(null)} onSelect={handlePickRegion} />
    </>
  )
}
