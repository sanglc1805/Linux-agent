interface BrandMarkProps {
  size?: number
  className?: string
}

export function BrandMark({ size = 34, className = '' }: BrandMarkProps) {
  return (
    <div
      className={`brand-mark flex shrink-0 items-center justify-center rounded-[11px] ${className}`}
      style={{ width: size, height: size }}
      aria-hidden="true"
    >
      <svg width={size * 0.66} height={size * 0.66} viewBox="0 0 28 28" fill="none">
        <path
          d="M7.4 9.2 12 14l-4.6 4.8"
          stroke="var(--primary)"
          strokeWidth="2.1"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
        <path d="M14.2 19h6.4" stroke="var(--ink)" strokeWidth="2.1" strokeLinecap="round" />
        <circle cx="22.2" cy="6.2" r="2.1" fill="var(--accent)" />
      </svg>
    </div>
  )
}
