"""One place that replaces a password, so every caller also ends the old sessions."""
from datetime import datetime, timezone

from sqlalchemy import update

from app.core.security import hash_password
from app.models.entities import PasswordResetToken


def set_password(db, user, password: str) -> None:
    user.password_hash = hash_password(password)
    user.session_version = (user.session_version or 0) + 1
    # Codes requested earlier must not be able to undo this change.
    db.execute(update(PasswordResetToken).where(
        PasswordResetToken.user_id == user.id, PasswordResetToken.used_at.is_(None),
    ).values(used_at=datetime.now(timezone.utc)))
