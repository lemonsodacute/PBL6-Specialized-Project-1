'use client';

import { useId, type ReactNode } from 'react';
import { Card } from '@/components/ui';

/** Shared list surface; data loading, permissions and actions stay with each page. */
export function AdminCollection({ title, description, count, toolbar, pagination, children, kind, className = '' }: {
  title: string; description?: ReactNode; count?: ReactNode; toolbar?: ReactNode; pagination?: ReactNode;
  children: ReactNode; kind?: string; className?: string;
}) {
  const titleId = useId();
  return <Card className={`admin-collection ${className}`} data-collection={kind} role="group" aria-labelledby={titleId}>
    <div className="admin-collection-heading"><div><h2 id={titleId}>{title}</h2>{description && <p>{description}</p>}</div>{count != null && <span className="admin-collection-count">{count}</span>}</div>
    {toolbar && <div className="admin-collection-toolbar">{toolbar}</div>}
    <div className="admin-collection-body">{children}</div>
    {pagination && <div className="admin-collection-footer">{pagination}</div>}
  </Card>;
}
