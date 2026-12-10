"""First-write-wins baseline storage. Never accepts client measurements."""
from sqlalchemy import select
from app.models.entities import ProctorGazeBaseline


def load_baseline(db, attempt_id):
    return db.scalar(select(ProctorGazeBaseline.values_json).where(ProctorGazeBaseline.attempt_id == attempt_id))


def freeze_baseline(db, attempt_id, snapshot):
    if snapshot is None:
        return
    if db.bind.dialect.name == 'postgresql':
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    # Concurrent API processes can finish calibration together. The first
    # committed baseline wins; all processes restore it before the next frame.
    db.execute(insert(ProctorGazeBaseline).values(attempt_id=attempt_id, values_json=snapshot)
               .on_conflict_do_nothing(index_elements=['attempt_id']))
