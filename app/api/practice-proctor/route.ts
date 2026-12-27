import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import type { NextRequest } from 'next/server';

export const runtime = 'nodejs';
const maxFrame = 1024 * 1024;
const localHosts = new Set(['localhost:3000', '127.0.0.1:3000']);
const fail = (status: number) => new Response(null, {status});

// Local teacher preview only. Never accept a target URL, exam ID or attempt ID.
export async function POST(request: NextRequest) {
  const host = request.headers.get('host');
  if (process.env.NODE_ENV !== 'development' || !host || !localHosts.has(host)) return fail(404);
  if (request.headers.get('origin') !== 'http://' + host) return fail(403);
  if (request.headers.get('content-type') !== 'image/jpeg') return fail(415);
  const length = Number(request.headers.get('content-length'));
  if (!Number.isInteger(length) || length <= 0 || length > maxFrame) return fail(413);
  const token = request.cookies.get('auth_token')?.value;
  const auth = request.headers.get('authorization') ?? (token ? 'Bearer ' + token : '');
  if (!auth.startsWith('Bearer ')) return fail(401);
  try {
    const profile = await fetch('http://127.0.0.1:8000/api/v1/auth/me', {
      headers: {Authorization: auth}, cache: 'no-store', redirect: 'error', signal: AbortSignal.timeout(3500),
    });
    if (!profile.ok) return fail(profile.status === 401 ? 401 : 403);
    const {user} = await profile.json();
    if (!['teacher', 'admin'].includes(user?.role)) return fail(403);
    const frame = await request.arrayBuffer();
    if (frame.byteLength !== length || frame.byteLength > maxFrame) return fail(413);
    const key = await readFile(/* turbopackIgnore: true */ join(process.cwd(), 'backend/private/proctor-worker.key'), 'utf8');
    const response = await fetch('http://127.0.0.1:8765/infer?module=both', {
      method: 'POST', body: frame, cache: 'no-store', redirect: 'error', signal: AbortSignal.timeout(8000),
      headers: {'Content-Type': 'image/jpeg', 'X-Proctor-Worker-Key': key.trim()},
    });
    if (!response.ok) return fail(response.status);
    const {object_detection, gaze, timings_ms} = await response.json();
    return Response.json({
      objects: object_detection?.status === 'OK' ? object_detection.detections : null,
      face: gaze?.status === 'OK' ? {
        detected: gaze.face_detected, box: gaze.face_bbox, quality: gaze.quality_reason,
        yaw: gaze.yaw, pitch: gaze.pitch,
      } : null,
      ms: Math.round(timings_ms?.total ?? 0),
    }, {headers: {'Cache-Control':'private, no-store'}});
  } catch {
    return fail(503);
  }
}
