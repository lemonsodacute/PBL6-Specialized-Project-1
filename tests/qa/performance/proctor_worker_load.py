"""How many students can the local AI worker follow at the same time?

Run on the machine that will host the exam, with the worker already started:

    python tests/qa/performance/proctor_worker_load.py IMAGE.jpg [students ...]

Every simulated student sends the same frame the way the API does: objects and
gaze in parallel, one frame at a time, at the browser cadence. This is the worst
case, when screening in the browser is off or has fallen back to the server.
"""
import asyncio
from pathlib import Path
import statistics
import sys
import time

import httpx

ROOT = Path(__file__).resolve().parents[3]
KEY = ROOT / 'backend/private/proctor-worker.key'
CADENCE = .25
SECONDS = 8


async def measure(client, image, students):
    results = {'object_detection': [], 'gaze': []}

    async def infer(module):
        started = time.perf_counter()
        try:
            response = await client.post('/infer', params={'module': module}, content=image)
            data = response.json() if response.status_code == 200 else {}
            ok = (data.get(module) or {}).get('status') == 'OK'
        except httpx.HTTPError:
            ok = False
        results[module].append((ok, time.perf_counter() - started))

    async def student(index):
        await asyncio.sleep(CADENCE * index / students)
        end = time.perf_counter() + SECONDS
        while (started := time.perf_counter()) < end:
            await asyncio.gather(infer('object_detection'), infer('gaze'))
            await asyncio.sleep(max(0, CADENCE - (time.perf_counter() - started)))

    await asyncio.gather(*(student(index) for index in range(students)))
    row = [f'{students:>8}']
    for module in results:
        times = sorted(duration for ok, duration in results[module] if ok)
        accepted = len(times) / len(results[module])
        p95 = times[int(len(times) * .95)] * 1000 if times else float('nan')
        median = statistics.median(times) * 1000 if times else float('nan')
        row.append(f'{accepted:>7.0%} {len(times) / SECONDS / students:>9.1f} {median:>7.0f} {p95:>6.0f}')
    print(' | '.join(row), flush=True)


async def main():
    image = Path(sys.argv[1]).read_bytes()
    counts = [int(value) for value in sys.argv[2:]] or [1, 2, 3, 5, 10, 20]
    headers = {'X-Proctor-Worker-Key': KEY.read_text(encoding='ascii').strip(), 'Content-Type': 'image/jpeg'}
    async with httpx.AsyncClient(base_url='http://127.0.0.1:8765', headers=headers, timeout=10, trust_env=False) as client:
        print((await client.get('/health')).json())
        columns = 'answered fps/student  p50ms  p95ms'
        print(f'students | objects: {columns} | gaze: {columns}')
        for students in counts:
            await measure(client, image, students)


if __name__ == '__main__':
    asyncio.run(main())
