/** Exploded labels on an original axonometric illustration. No live sensor geometry here. */
export function RobotDrawing() {
  const joint = (x: number, y: number, r: number) => (
    <g transform={`translate(${x} ${y})`}>
      <ellipse rx={r * 1.06} ry={r * 1.12} cx="6" cy="-3" fill="#080f19" stroke="#4c7080" />
      <ellipse rx={r} ry={r * 1.12} fill="url(#g2-steel)" stroke="#90bbca" />
      <ellipse rx={r * 0.84} ry={r * 0.94} fill="#122331" stroke="#385467" />
      <ellipse rx={r * 0.67} ry={r * 0.76} fill="url(#g2-shell)" stroke="#69818e" />
      <ellipse rx={r * 0.43} ry={r * 0.5} fill="#0e1c27" stroke="#426071" />
      {Array.from({ length: 6 }, (_, i) => (
        <circle
          key={i}
          cx={Math.cos((i * Math.PI) / 3) * r * 0.75}
          cy={Math.sin((i * Math.PI) / 3) * r * 0.85}
          r="1.5"
          fill="#87a4b3"
        />
      ))}
    </g>
  )
  const leg = (x: number, y: number, far = false) => (
    <g transform={`translate(${x} ${y})`} strokeLinejoin="round" opacity={far ? 0.64 : 1}>
      <path
        d="M-71 65 Q-93 82 -76 110L-35 171Q-27 183 -26 197L-12 196Q-11 177 -19 160L-53 78Z"
        fill="#091620"
        stroke="#7796a8"
        strokeWidth="1.8"
      />
      <path d="M-67 92L-27 161L-20 181L-17 176L-25 151L-53 82Z" fill="url(#g2-steel)" />
      <path d="M-70 109L-36 161M-27 177L-24 186" fill="none" stroke="#446476" strokeWidth="3" />
      <path d="M-29 192L-11 191L-5 204 Q-15 218 -35 208Z" fill="#061119" stroke="#41606d" />
      <path d="M-33 208Q-21 212 -5 204" fill="none" stroke="#69e6e6" opacity=".65" />
      <path
        d="M-4 -21L-70 47 Q-90 69 -88 89L-54 100Q-20 64 12 18L17 -9Z"
        fill="url(#g2-shell)"
        stroke="#9bb6c7"
        strokeWidth="1.8"
      />
      <path d="M-5 12L-59 66L-68 83L-49 82L-1 31Z" fill="#0d1925" stroke="#2a465a" strokeWidth="2" />
      <path d="M-12 32L-58 80M-43 76L-2 29" stroke="#527185" strokeWidth="1.6" />
      <path d="M-61 43L-20 2L-14 7L-53 45Z" fill="#91b6c6" />
      {joint(-70, 84, 19)}
      {joint(0, 0, 34)}
    </g>
  )
  return (
    <svg
      viewBox="0 0 880 460"
      role="img"
      aria-label="Go2 EDU 结构示意图，标出 Jetson Orin、前视相机和激光雷达"
      className="g2-drawing"
    >
      <defs>
        <linearGradient id="g2-steel" x1="0" y1="0" x2=".7" y2="1">
          <stop stopColor="#d2e9f3" />
          <stop offset=".28" stopColor="#7795aa" />
          <stop offset=".56" stopColor="#364b63" />
          <stop offset=".92" stopColor="#1a2f40" />
          <stop offset="1" stopColor="#4e6d80" />
        </linearGradient>
        <linearGradient id="g2-shell" x1="0" y1="0" x2=".25" y2="1">
          <stop stopColor="#92aebe" />
          <stop offset=".12" stopColor="#456378" />
          <stop offset=".38" stopColor="#283f55" />
          <stop offset=".85" stopColor="#0e1d2a" />
          <stop offset="1" stopColor="#2c5060" />
        </linearGradient>
        <linearGradient id="g2-top" x1="0" y1="0" x2=".3" y2="1">
          <stop stopColor="#507288" />
          <stop offset=".48" stopColor="#9cb7c8" />
          <stop offset="1" stopColor="#4f7788" />
        </linearGradient>
        <radialGradient id="g2-ground">
          <stop stopColor="#49ebdd" stopOpacity=".13" />
          <stop offset="1" stopColor="#49ebdd" stopOpacity="0" />
        </radialGradient>
        <linearGradient id="g2-fov">
          <stop stopColor="#38f6d1" stopOpacity=".17" />
          <stop offset="1" stopColor="#38f6d1" stopOpacity="0" />
        </linearGradient>
        <pattern
          id="g2-grid"
          width="52"
          height="52"
          patternUnits="userSpaceOnUse"
          patternTransform="matrix(.9 .22 -.68 .36 0 0)"
        >
          <path d="M0 52V0H52" stroke="#517793" strokeOpacity=".4" strokeWidth=".8" fill="none" />
        </pattern>
        <linearGradient id="g2-fade" x1="0" y1="0" x2="0" y2="1">
          <stop stopColor="white" stopOpacity="0" />
          <stop offset=".68" stopColor="white" />
          <stop offset="1" stopColor="white" stopOpacity=".18" />
        </linearGradient>
        <mask id="g2-m">
          <rect width="100%" height="100%" fill="url(#g2-fade)" />
        </mask>
      </defs>
      <rect y="130" width="880" height="330" fill="url(#g2-grid)" mask="url(#g2-m)" />
      <ellipse cx="415" cy="333" rx="407" ry="132" fill="url(#g2-ground)" />
      <g transform="translate(420 334) scale(1 .31)" fill="none" stroke="#4eeac8">
        <circle r="275" opacity=".23" />
        <circle r="302" opacity=".36" strokeDasharray="2 9" strokeWidth="7" />
        <circle
          r="314"
          opacity=".38"
          strokeWidth="2"
          strokeDasharray="99 185 148 90 140 45"
          className="g2-sweep"
        />
      </g>
      <ellipse
        cx="430"
        cy="340"
        rx="191"
        ry="48"
        fill="#000"
        opacity=".6"
        style={{ filter: 'blur(12px)' }}
      />
      {leg(364, 83, true)}
      {leg(606, 139, true)}
      <path
        d="M228 92L336 48L594 106L649 128Q669 137 660 158L646 202L572 252L246 179Q215 163 217 133Z"
        stroke="#7497a8"
        strokeWidth="1.4"
        fill="url(#g2-shell)"
      />
      <path
        d="M222 100L306 52Q324 43 345 49L616 110L659 136L553 184L233 120Z"
        fill="url(#g2-top)"
        stroke="#b1c9d7"
        strokeWidth="1.5"
      />
      <path d="M234 132L525 195L510 229L276 178Z" fill="#0e2131" />
      <path d="M310 144L480 181L474 201L303 164Z" fill="#172c39" stroke="#558092" />
      {Array.from({ length: 13 }, (_, i) => (
        <path key={i} d={`M${346 + i * 9} ${156 + i * 1.96}l-5 10`} stroke="#09141f" strokeWidth="4" />
      ))}
      <path
        d="M230 118L523 179L556 208L592 218L565 249L253 179"
        fill="none"
        stroke="#7595a6"
        strokeWidth="2"
      />
      <path d="M276 147L279 129L502 178L489 192L332 156Z" fill="url(#g2-steel)" />
      <path d="M309 128L462 162" stroke="#64e8dc" strokeWidth="2" />
      <text
        x="382"
        y="137"
        transform="rotate(12 382 137)"
        fill="#0c2334"
        fontWeight="700"
        fontSize="16"
        letterSpacing="3"
      >
        GO₂
      </text>
      <path d="M293 80L360 49L518 83L520 105L452 137L293 104Z" fill="#152a3a" stroke="#90adbf" />
      <path d="M294 80L360 48L520 82L452 115Z" fill="url(#g2-shell)" stroke="#add7de" />
      {Array.from({ length: 10 }, (_, i) => (
        <path key={i} d={`M${336 + i * 12} ${85 + i * 2.55}l40 -19`} stroke="#0e2434" strokeWidth="5" />
      ))}
      <path d="M304 88L441 118L440 128L304 98Z" fill="#0b1923" />
      <path d="M314 95L354 104M363 106L374 108" stroke="#5ef0cb" strokeWidth="2.2" />
      <path
        d="M472 108L473 87Q474 78 485 75L515 60L537 65L536 91L522 98L521 76L490 90L488 112Z"
        fill="#162938"
        stroke="#9ebbc4"
      />
      <path
        d="M532 158L620 115L657 131Q676 146 659 190L649 209L589 239L542 226Z"
        fill="url(#g2-steel)"
        stroke="#9bb4c2"
      />
      <path
        d="M571 169L650 132Q669 133 664 164L654 191Q650 201 635 209L592 230Q575 235 568 219Z"
        stroke="#bfd5db"
        strokeWidth="1.4"
        fill="#091721"
      />
      <path d="M582 176L649 144L644 170L582 198Z" fill="#101d28" stroke="#3a5464" />
      <ellipse cx="616" cy="171" rx="12" ry="15" fill="#102c38" stroke="#7297a8" strokeWidth="2" />
      <ellipse cx="616" cy="171" rx="7" ry="9" fill="#04212d" stroke="#3dbbc5" />
      <path d="M589 182L600 177M633 161L644 156" stroke="#75ffed" strokeWidth="4" />
      <path d="M595 210L645 186L639 214L601 232Z" fill="#1d3f51" stroke="#5e879b" />
      <path d="M594 207L644 184L639 204L596 225Z" fill="#04141a" stroke="#4aa9a9" />
      <path d="M601 215L637 198" stroke="#62eed9" strokeWidth="2.7" />
      {leg(262, 138)}
      {leg(507, 193)}
      <path d="M617 208L860 242L802 437L610 221Z" fill="url(#g2-fov)" />
      <g fill="none" stroke="#5de3d0" strokeWidth="1.4" opacity=".45">
        <path d="M625 223L791 429M644 214L871 247" strokeDasharray="3 8" />
      </g>
      <g fontFamily="var(--mono)" fontSize="13" letterSpacing="1.4" fill="#a3cad7">
        {[
          [415, 83, 251, 71, 99, 'JETSON ORIN'],
          [617, 170, 696, 95, 803, 'FRONT RGB'],
          [618, 209, 706, 255, 803, '4D LIDAR'],
        ].map(([x, y, m, n, end, name]) => (
          <g key={name}>
            <path
              d={`M${x} ${y}L${m} ${n}H${end}`}
              stroke="#81d4d6"
              strokeWidth="1.1"
              fill="none"
              opacity=".8"
            />
            <circle cx={x} cy={y} r="10" fill="#58f9da" opacity=".14" />
            <circle cx={x} cy={y} r="3.4" fill="#7bffe4" />
            <text x={Math.min(+m, +end) + 4} y={+n - 8}>
              {name}
            </text>
          </g>
        ))}
      </g>
    </svg>
  )
}
