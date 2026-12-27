"""Loopback management + gated WebSocket signaling + direct WebRTC."""
import os, json, socket, secrets
from dotenv import dotenv_values

def spec(backend, prod=True):
  port,api=(7880,18989) if prod else (19180,19089)
  exe=backend/'private/livekit/livekit-server.exe'
  if prod:
    env=dotenv_values(backend/'.env')
    key,secret=env['LIVEKIT_API_KEY'],env['LIVEKIT_API_SECRET']
    if not key or not secret or len(secret)<32 or env.get('LIVEKIT_URL') not in ('ws://localhost:7880','ws://127.0.0.1:7880'):
      raise ValueError('Check local LiveKit settings in backend/.env')
  else:
    key,secret='QA'+secrets.token_hex(9),secrets.token_urlsafe(42)
  for i in range(3):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM if i==2 else socket.SOCK_STREAM) as s:
      s.bind(('127.0.0.1',port+i))
  conf=dict(port=port,bind_addresses=['127.0.0.1'],
   rtc=dict(tcp_port=port+1,udp_port=port+2,use_external_ip=True,advertise_internal_ip=True,enable_loopback_candidate=True),
   room=dict(auto_create=False,enable_remote_unmute=False),
   webhook=dict(api_key=key,urls=[f'http://127.0.0.1:{api}/api/v1/live-classes/provider-webhook']),
   keys={key:secret}, logging=dict(level='warn'))
  if prod and env.get('LIVEKIT_REDIS_ADDRESS') in ['localhost:6382','127.0.0.1:6382']:
    try:
      with socket.create_connection(('127.0.0.1',6382),1) as c:
        c.sendall(b'PING\r\n')
        if c.recv(32).startswith(b'+PONG'):conf['redis']={'address':'127.0.0.1:6382'}
    except OSError:pass
  return exe,dict(os.environ,LIVEKIT_CONFIG=json.dumps(conf)),dict(LIVEKIT_API_URL=f'http://127.0.0.1:{port}',LIVEKIT_API_KEY=key,LIVEKIT_API_SECRET=secret)
