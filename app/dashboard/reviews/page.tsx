'use client';

import { redirect } from 'next/navigation';
import { useAuth } from '@/components/auth/AuthContext';
import { Suspense } from 'react';
import ReviewCenter from '@/components/learning/ReviewCenter';
import { LoadingSkeleton } from '@/components/ui';
export default function Page() {
  const { user, authReady } = useAuth();
  if (!authReady || !user) return <LoadingSkeleton rows={4} />;
  if (user.role !== 'teacher') redirect(user.role === 'student' ? '/student/reviews' : '/dashboard');
  return <Suspense fallback={<LoadingSkeleton rows={4} />}><ReviewCenter managed /></Suspense>;
}
