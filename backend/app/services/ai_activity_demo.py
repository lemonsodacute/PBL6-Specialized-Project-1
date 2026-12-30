"""Read-only sample for the dashboard. Never persisted or exported as telemetry."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as Item


def preview_dataset(start, end):
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    rows, reviews, sessions, turns = [], [], [], []
    for day in range(6, -1, -1):
        for index in range(3 + (day * 2) % 5):
            at = now - timedelta(days=day, minutes=(8-index)*39)
            if not start <= at < end:
                continue
            support = index % 3 == 1
            failed = (day, index) in {(2, 0), (5, 2)}
            metrics = dict(success=not failed, latency_ms=(450 if support else 2450) + day*97 + index*53)
            role = 'teacher'
            if support:
                role = 'student' if (day + index) % 3 else 'teacher'
                escalated = day == 3 and index == 1
                metrics.update(retrieval_count=0 if escalated else 3, kb_miss=escalated)
                sessions.append(Item(escalated_at=at if escalated else None))
                turns.append(Item(session_id=len(sessions), action='unresolved' if escalated else 'resolved'))
            else:
                requested = 4 + index
                generated = 0 if failed else requested
                metrics.update(requested_questions=requested, generated_questions=generated,
                               grounded_questions=generated, questions_with_source=generated,
                               image_questions=int(not failed and index == 2),
                               structured_parse_success=not failed, provider_failure_count=int(failed))
                for j in range(generated):
                    variant = (day + index + j) % 10
                    choice = 'rejected' if variant == 9 else 'edited' if variant in (2, 7) else 'accepted'
                    reviews.append(Item(decision=choice, quality_rating={'accepted': 5, 'edited': 4, 'rejected': 2}[choice]))
            rows.append(Item(created_at=at, role=role, feature='support' if support else 'question', metrics=metrics))
    return rows, reviews, sessions, turns
