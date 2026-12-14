import { useId } from 'react';
import { ProctoOwlArtwork } from '@/components/brand/ProctoOwlMascot';
import styles from './LoginForm.module.css';

export function ReadingOwl() {
  const uid = useId().replace(/:/g, '');
  return (
    <svg className={styles.readingOwl} viewBox="0 0 320 228" aria-hidden="true" fill="none">
      <circle cx="160" cy="111" r="105" fill="#a2eee1" fillOpacity=".13" />
      <circle cx="160" cy="111" r="86" fill="#c3f6e6" fillOpacity=".17" />
      <path d="M31 133Q-4 84 129 58T290 79Q305 122 227 153" stroke="#d5fff7" strokeOpacity=".38" />
      <path d="M48 43q0 14-12 14 12 0 12 14 0-14 12-14-12 0-12-14ZM263 99q0 18-16 18 16 0 16 18 0-18 16-18-16 0-16-18Z" fill="#ffda83" />
      <path d="M245 22q0 12-11 12 11 0 11 12 0-12 11-12-11 0-11-12ZM61 101q0 9-8 9 8 0 8 9 0-9 8-9-8 0-8-9Z" fill="#fffefa" />
      <circle cx="279" cy="78" r="5" fill="#9fe4da" />
      <circle cx="90" cy="27" r="3" fill="#ffe9ad" />
      <ellipse cx="160" cy="205" rx="122" ry="11" fill="#00393f" fillOpacity=".28" />
      <svg x="75" y="25" width="170" height="180" viewBox="92 48 336 380">
        <ProctoOwlArtwork idPrefix={`reader-${uid}`} />
      </svg>
      <path d="M160 152q-41-22-115-12l13 62q57-10 102 5 45-15 102-5l13-62q-74-10-115 12Z" fill="#f5b957" />
      <path d="M160 146q-38-25-108-13l12 62q54-10 96 8 42-18 96-8l12-62q-70-12-108 13Z" fill="#ffeeca" />
      <path d="M160 146q-36-29-99-23l9 63q54-5 90 17 36-22 90-17l9-63q-63-6-99 23Z" fill="#fffdf5" />
      <path d="M160 147v54m-79-59q32-2 61 13m-59 0q30-2 59 13m36-13q29-15 61-13m-61 26q29-15 59-13" stroke="#d9dfd9" strokeWidth="3" strokeLinecap="round" />
      <path d="M210 184l-4 26 9-6 7 4 4-27Z" fill="#ef835d" />
    </svg>
  );
}
