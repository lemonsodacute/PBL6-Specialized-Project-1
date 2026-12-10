'use client';

import { useEffect, useRef, useState } from 'react';

const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000').replace(/\/$/, '');
type CameraState = { status: 'connecting' | 'live' | 'unavailable'; message: string };

/** One receive-only connection per attempt. Never opens the teacher's devices. */
export function useMonitorCamera(attemptId: string, iceServers: RTCIceServer[]) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const [state, setState] = useState<CameraState>({ status: 'connecting', message: 'Đang kết nối camera…' });
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    let disposed = false;
    let peer: RTCPeerConnection | null = null;
    let socket: WebSocket | null = null;
    let timeout: ReturnType<typeof setTimeout> | undefined;
    const video = videoRef.current;
    const candidates: RTCIceCandidateInit[] = [];
    let messages = Promise.resolve();
    const stop = () => {
      disposed = true;
      clearTimeout(timeout);
      if (socket) {
        socket.onopen = null; socket.onmessage = null; socket.onclose = null; socket.onerror = null;
        if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: 'call-end' }));
        socket.close();
      }
      if (peer) { peer.ontrack = null; peer.onicecandidate = null; peer.onconnectionstatechange = null; peer.close(); }
      if (video) video.srcObject = null;
    };
    const fail = (message: string) => {
      if (disposed) return;
      stop();
      setState({ status: 'unavailable', message });
    };
    const playing = () => {
      if (disposed) return;
      clearTimeout(timeout);
      setState({ status: 'live', message: 'Đang trực tiếp' });
    };
    video?.addEventListener('playing', playing);
    setState({ status: 'connecting', message: 'Đang kết nối camera…' });
    try {
      peer = new RTCPeerConnection({ iceServers });
      const connection = peer;
      connection.addTransceiver('video', { direction: 'recvonly' });
      socket = new WebSocket(`${API_URL.replace(/^http/, 'ws')}/api/v1/ws/call/${encodeURIComponent(attemptId)}?role=teacher`);
      const signaling = socket;
      const send = (message: unknown) => {
        if (!disposed && signaling.readyState === WebSocket.OPEN) signaling.send(JSON.stringify(message));
      };
      connection.onicecandidate = event => {
        if (event.candidate) send({ type: 'ice-candidate', payload: event.candidate.toJSON() });
      };
      connection.ontrack = event => {
        if (disposed || event.track.kind !== 'video' || !video) return;
        video.srcObject = event.streams[0] ?? new MediaStream([event.track]);
        event.track.onended = () => fail('Camera sinh viên đã ngắt kết nối.');
        event.track.onmute = () => {
          if (!disposed) {
            setState({ status: 'connecting', message: 'Đang chờ hình ảnh từ sinh viên…' });
            clearTimeout(timeout);
            timeout = setTimeout(() => fail('Không nhận được hình ảnh từ sinh viên.'), 20000);
          }
        };
        event.track.onunmute = () => { if (video.readyState >= 2) playing(); };
        void video.play().catch(() => fail('Chưa phát được camera. Hãy thử kết nối lại.'));
      };
      connection.onconnectionstatechange = () => {
        if (connection.connectionState === 'failed') fail('Mất kết nối camera. Hãy thử kết nối lại.');
        if (connection.connectionState === 'disconnected' && !disposed) {
          setState({ status: 'connecting', message: 'Kết nối gián đoạn, đang chờ khôi phục…' });
          clearTimeout(timeout);
          timeout = setTimeout(() => fail('Mất kết nối camera. Hãy thử kết nối lại.'), 20000);
        }
        if (connection.connectionState === 'connected' && video && video.readyState >= 2) playing();
      };
      signaling.onopen = () => {
        void (async () => {
          const offer = await connection.createOffer();
          if (disposed) return;
          await connection.setLocalDescription(offer);
          if (!disposed) send({ type: 'offer', payload: connection.localDescription, purpose: 'monitor' });
        })().catch(() => fail('Không thể mở camera sinh viên.'));
      };
      signaling.onmessage = event => {
        // ICE can arrive before the answer; serialize messages and queue it until SDP is ready.
        messages = messages.then(async () => {
          if (disposed) return;
          const message = JSON.parse(event.data) as { type: string; payload?: RTCSessionDescriptionInit | RTCIceCandidateInit };
          if (message.type === 'answer' && message.payload) {
            await connection.setRemoteDescription(message.payload as RTCSessionDescriptionInit);
            for (const candidate of candidates.splice(0)) {
              if (disposed) return;
              await connection.addIceCandidate(candidate);
            }
          } else if (message.type === 'ice-candidate' && message.payload) {
            if (connection.remoteDescription) await connection.addIceCandidate(message.payload as RTCIceCandidateInit);
            else candidates.push(message.payload as RTCIceCandidateInit);
          } else if (message.type === 'call-end') fail('Sinh viên chưa sẵn sàng hoặc đã ngắt camera.');
        }).catch(() => fail('Không thể nhận hình ảnh. Hãy thử kết nối lại.'));
      };
      signaling.onclose = event => fail(event.reason === 'Call room is full'
        ? 'Camera đang được xem ở một cửa sổ giám sát khác.'
        : event.code === 1008 ? 'Không có quyền xem camera của phiên thi này.' : 'Kết nối camera đã đóng.');
      signaling.onerror = () => fail('Không thể kết nối camera. Hãy kiểm tra kết nối mạng.');
      timeout = setTimeout(() => fail('Sinh viên chưa kết nối camera hoặc đường truyền bị gián đoạn.'), 20000);
    } catch { fail('Trình duyệt chưa mở được kết nối camera.'); }
    return () => { video?.removeEventListener('playing', playing); stop(); };
  }, [attemptId, iceServers, revision]);

  return { videoRef, ...state, retry: () => setRevision(value => value + 1) };
}
