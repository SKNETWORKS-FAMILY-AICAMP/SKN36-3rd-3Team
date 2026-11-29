/**
 * 아래에서 올라오는 창 (피그마 14:141 "Bottom Sheet").
 * - 브라우저 기본 <dialog>를 써서 포커스 가두기, ESC 닫기, 뒷배경 클릭 닫기를 쉽게 얻습니다.
 * - 열릴 때 제목에 포커스를 주고, 닫히면 열기 전에 누르던 버튼으로 포커스를 돌려 줍니다.
 */
import { useEffect, useId, useRef, type ReactNode } from 'react'

type Props = {
  open: boolean
  title: string
  onClose: () => void
  children: ReactNode
}

export default function BottomSheet({ open, title, onClose, children }: Props) {
  const dialogRef = useRef<HTMLDialogElement>(null)
  const titleRef = useRef<HTMLHeadingElement>(null)
  // 창이 여러 개(답변 카드마다) 있을 수 있어서 제목 id 를 창마다 다르게 만든다
  const titleId = useId()
  const openerRef = useRef<Element | null>(null)

  useEffect(() => {
    const dialog = dialogRef.current
    if (!dialog) return
    if (open && !dialog.open) {
      openerRef.current = document.activeElement
      dialog.showModal()
      titleRef.current?.focus()
    } else if (!open && dialog.open) {
      dialog.close()
    }
    // 창이 열려 있는 동안 뒤 화면은 스크롤하지 않음 (바깥 스크롤바가 창 옆에 겹쳐 보이지 않게)
    if (!open) return
    const root = document.documentElement
    const prev = root.style.overflow
    root.style.overflow = 'hidden'
    return () => {
      root.style.overflow = prev
    }
  }, [open])

  function handleClose() {
    onClose()
    const opener = openerRef.current
    if (opener instanceof HTMLElement) opener.focus()
  }

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby={titleId}
      onClose={handleClose}
      onClick={(e) => {
        // 창 바깥(뒷배경)을 누르면 닫기
        if (e.target === e.currentTarget) dialogRef.current?.close()
      }}
      className="fixed inset-x-0 bottom-0 top-auto m-0 w-full max-w-[30rem] translate-x-0 overflow-hidden rounded-t-3xl bg-bg p-0 open:flex open:flex-col [margin-inline:auto]"
      style={{ maxHeight: '85svh' }}
    >
      {/* 제목 띠: 홈의 '지역 선택' 띠와 같은 연두색 + 진한 초록 구분선 */}
      <div className="shrink-0 rounded-t-3xl border-b-2 border-primary-dark bg-primary-soft">
        <div className="mx-auto mt-3 h-1.5 w-12 rounded-full bg-primary/50" aria-hidden />
        <div className="flex items-center justify-between gap-2 px-5 pb-3 pt-3">
        <h2 id={titleId} ref={titleRef} tabIndex={-1} className="min-w-0 text-xl font-bold leading-snug text-ink outline-none">
          {title}
        </h2>
        <button
          type="button"
          onClick={() => dialogRef.current?.close()}
          aria-label="닫기"
          className="flex size-[2.875rem] shrink-0 items-center justify-center rounded-button bg-surface text-2xl hover:bg-bg"
        >
          ✕
        </button>
        </div>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-5 pb-6 pt-4 [scrollbar-color:var(--color-primary)_transparent] [scrollbar-width:thin]">{children}</div>
    </dialog>
  )
}
