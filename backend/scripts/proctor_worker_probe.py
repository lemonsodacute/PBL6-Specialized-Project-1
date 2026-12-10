"""Read-only worker health/latency probe on the bundled validation montage.

No webcam access, identity data, media writes, or production database access.
Run from backend: .venv/Scripts/python.exe -B -m scripts.proctor_worker_probe
"""
import json
from io import BytesIO
from statistics import median
from time import perf_counter
import httpx
from PIL import Image
from proctor_worker.protocol import KEY_FILE, URL
from proctor_worker.yolo_model import VALIDATION_IMAGE


def main():
    source = VALIDATION_IMAGE
    with Image.open(source) as image:
        image.thumbnail((640, 640))
        buffer = BytesIO()
        image.convert('RGB').save(buffer, format='JPEG', quality=75)
    with httpx.Client(base_url=URL, headers={'X-Proctor-Worker-Key': KEY_FILE.read_text().strip()},
                      trust_env=False, timeout=10) as client:
        health = client.get('/health')
        health.raise_for_status()
        print(json.dumps({'health': health.json()}))
        times, labels, statuses = [], set(), set()
        for _ in range(20):
            start = perf_counter()
            response = client.post('/infer', params={'module': 'both'}, content=buffer.getvalue(),
                                   headers={'Content-Type': 'image/jpeg'})
            response.raise_for_status()
            times.append((perf_counter()-start)*1000)
            result = response.json()
            labels.update(box['class_name'] for box in result['object_detection']['detections'])
            statuses.add((result['object_detection']['status'], result['gaze']['status']))
        print(json.dumps({'input': 'bundled_validation_montage_NOT_WEBCAM', 'samples': len(times),
            'labels': sorted(labels), 'statuses': sorted(statuses),
            'round_trip_ms': {'median': round(median(times), 1), 'p95': round(sorted(times)[18], 1),
                              'max': round(max(times), 1)}}, ensure_ascii=False))


if __name__ == '__main__':
    main()
