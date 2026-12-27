"""Run from backend with python -m scripts.export_proctor_feedback > feedback.jsonl.

Each record is an adjudicated event for offline evaluation or annotation. Boxes
are model proposals. Review each image before using its boxes as training labels.
Image IDs reference JPEGs in PROCTOR_EVIDENCE_ROOT under the usual retention.
"""
import json

from sqlalchemy import select

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.entities import DetectionEvent
from app.services.proctor_evidence import live_samples


def reviewed_examples(db):
    query = select(DetectionEvent).where(DetectionEvent.provider == 'local_yolo',
        DetectionEvent.is_simulated.is_(False), DetectionEvent.status == 'DISMISSED',
        DetectionEvent.metadata_json['corrected_object'].as_string().is_not(None)
    ).order_by(DetectionEvent.id).execution_options(yield_per=100)
    for event in db.scalars(query):
        samples = []
        for sample in live_samples(event.evidence_json):
            path = settings.PROCTOR_EVIDENCE_ROOT / (sample['id'] + '.jpg')
            if path.is_file() and not path.is_symlink():
                samples.append({'image_id': sample['id'], 'proposed_boxes': sample['bounding_boxes']})
        yield {'event_id': str(event.id), 'model_version': event.metadata_json.get('model_version'),
               'prediction': event.event_type, 'correction': event.metadata_json['corrected_object'],
               'confidence': float(event.confidence_score) if event.confidence_score is not None else None,
               'samples': samples}


if __name__ == '__main__':
    with SessionLocal() as session:
        for example in reviewed_examples(session):
            print(json.dumps(example))
