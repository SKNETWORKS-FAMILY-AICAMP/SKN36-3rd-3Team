/** 창·상세 화면의 구역 제목 띠 (홈의 '지역 선택' 띠와 같은 연두 바탕 + 초록 테두리) */
import type { ReactNode } from 'react'

export default function SectionHeading({ emoji, children }: { emoji: string; children: ReactNode }) {
  return (
    <h3 className="flex items-center gap-2 rounded-button border border-primary bg-primary-soft px-3 py-2 text-lg font-bold text-ink">
      <span aria-hidden>{emoji}</span>
      {children}
    </h3>
  )
}
