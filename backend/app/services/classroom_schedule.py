"""One schedule cutoff for list filters, room details and start authorization."""
from datetime import datetime, timezone

from app.models.entities import LiveClass, LiveClassStatus
from app.services.classroom_attendance import utc


def effective_status(item: LiveClass, at: datetime | None = None) -> LiveClassStatus:
    # Only an unopened session expires. A real meeting may run past the timetable.
    if (item.status == LiveClassStatus.scheduled
            and utc(item.scheduled_end) <= (at or datetime.now(timezone.utc))):
        return LiveClassStatus.ended
    return item.status


def status_filter(status: LiveClassStatus, at: datetime):
    # Filter before pagination so that counts and cards use the same cutoff.
    scheduled = LiveClass.status == LiveClassStatus.scheduled
    if status == LiveClassStatus.scheduled:
        return scheduled & (LiveClass.scheduled_end > at)
    if status == LiveClassStatus.ended:
        return (LiveClass.status == status) | (scheduled & (LiveClass.scheduled_end <= at))
    return LiveClass.status == status
