'use client';

import { Moon, Sun } from 'lucide-react';
import { useState } from 'react';
import { useTheme } from '@/components/settings/ThemeProvider';
import styles from './WorkspaceTopbar.module.css';

export function ThemeToggle() {
  const { resolved, saving, saveTheme } = useTheme();
  const [failed, setFailed] = useState(false);
  const dark = resolved === 'dark';
  const label = dark ? 'Chuyển sang chế độ sáng' : 'Chuyển sang chế độ tối';
  const Icon = dark ? Sun : Moon;

  async function toggle() {
    setFailed(false);
    try {
      await saveTheme(dark ? 'light' : 'dark');
    } catch {
      setFailed(true);
    }
  }

  return <div className={styles.themeControl}>
    <button type="button" className={`icon-button theme-toggle-button ${styles.themeToggle}`} aria-label={label} title={label} disabled={saving} onClick={toggle}>
      <Icon size={20} aria-hidden="true" />
    </button>
    {failed && <span role="alert" className={styles.themeError}>Không thể lưu giao diện. Vui lòng thử lại.</span>}
  </div>;
}
