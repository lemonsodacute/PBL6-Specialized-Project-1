import { Suspense } from 'react';
import ReviewCenter from '@/components/learning/ReviewCenter';
import { LoadingSkeleton } from '@/components/ui';
export default function Page() { return <Suspense fallback={<LoadingSkeleton rows={4} />}><ReviewCenter managed /></Suspense>; }
