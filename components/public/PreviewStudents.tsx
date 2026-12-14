import styles from './PublicHome.module.css';

const portraits = [
  { skin: '#f1b688', hair: '#35283a', shirt: '#15887f', bg: '#d0f0df', style: 'bob' },
  { skin: '#edac7e', hair: '#242f44', shirt: '#5173b5', bg: '#dce9ff', style: 'short', glasses: true },
  { skin: '#ffd0a2', hair: '#633c34', shirt: '#ce6960', bg: '#ffe1d5', style: 'bun' },
  { skin: '#c67f56', hair: '#362833', shirt: '#745a96', bg: '#ffdfa7', style: 'curly' },
  { skin: '#fbc391', hair: '#432a27', shirt: '#4779af', bg: '#d9eaf4', style: 'short' },
  { skin: '#d69363', hair: '#212d41', shirt: '#ed9c42', bg: '#fee8d7', style: 'bun', glasses: true },
  { skin: '#ffd4ae', hair: '#243347', shirt: '#8876b9', bg: '#e5e2fa', style: 'bob', glasses: true },
  { skin: '#ebb286', hair: '#594035', shirt: '#14766d', bg: '#d8eee6', style: 'curly' },
];

function Portrait({ skin, hair, shirt, bg, style, glasses }: typeof portraits[number]) {
  return (
    <svg className={styles.previewAvatar} viewBox="0 0 64 64" fill={skin}>
      <rect width="64" height="64" fill={bg} />
      <g fill={hair}>
        {style === 'bob' && <rect x="12" y="10" width="40" height="42" rx="17" />}
        {style === 'bun' && <circle cx="39" cy="10" r="10" />}
        <circle cx="32" cy="27" r="18" />
        {style === 'curly' && <path d="M13 25q-7-10 4-12 1-9 11-6 4-8 13 0 11-1 10 9 7 6-2 12Z" />}
      </g>
      <path d="M7 65Q10 48 32 48T57 65" fill={shirt} />
      <rect x="26" y="38" width="12" height="16" rx="6" />
      <circle cx="17" cy="33" r="4" /><circle cx="47" cy="33" r="4" />
      <rect x="17" y="14" width="30" height="32" rx="15" />
      <g fill={hair}>
        {style === 'bob' && <path d="M15 31V19Q31-2 49 19V29Q41 26 37 18Q30 26 15 27Z" />}
        {style === 'short' && <path d="M16 31L11 10Q18 13 29 8Q52 2 49 31L42 20Q30 25 20 21Z" />}
        {style === 'bun' && <path d="M15 32V17Q34 1 49 21V30Q35 26 31 17Q28 25 15 32" />}
        {style === 'curly' && <path d="M15 27V14L49 10V27Q45 27 43 21Q36 26 32 21Q26 27 22 22Q19 28 15 27" />}
      </g>
      <g fill="#1f2838">
        <circle cx="25" cy="32" r="1.7" /><circle cx="39" cy="32" r="1.7" />
      </g>
      <g fill="none" stroke="#363041" strokeWidth="1.6" strokeLinecap="round">
        <path d="M29 39q3 3 6 0" />
        {glasses && <><circle cx="25" cy="32" r="5" /><circle cx="39" cy="32" r="5" /><path d="M30 31h4" /></>}
      </g>
    </svg>
  );
}

export function PreviewStudents() {
  return (
    <div className={styles.previewGrid} aria-hidden="true">
      {portraits.map((portrait, index) => (
        <div key={index} className={`${styles.previewSeat} ${index === 3 ? styles.previewSeatSelected : ''}`}>
          <span className={styles.previewSeatDot} />
          <Portrait {...portrait} />
          <span>Thí sinh {String.fromCharCode(65 + index)}</span>
        </div>
      ))}
    </div>
  );
}
