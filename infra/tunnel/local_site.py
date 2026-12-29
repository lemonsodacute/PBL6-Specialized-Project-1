from pathlib import Path
import sys,os,shutil,subprocess as sp,time,socket,json,secrets
base=Path(__file__).resolve().parent
os.chdir(base)
logs=base/'logs'/'local'
logs.mkdir(parents=True,exist_ok=True)
repo=base.parents[1]
web=repo
api=repo/'backend'

import re,urllib.request,msvcrt
lock=open(base/'local.lock','a+b')
def active():
 try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
 except OSError:return True
 return False
stop=base/'stop-local.request'
info=base/'TRUY-CAP-LOCAL.txt'
urlfile=base/'local-url.txt'
if active():
 if 'stop' in sys.argv:
  stop.touch()
  for i in range(60):
   time.sleep(.4)
   if not active():break
  print('Da gui yeu cau dung.')
 else:print('ProctoOwl dang chay. Mo TRUY-CAP-LOCAL.txt de xem link.')
 sys.exit(0)
if 'stop' in sys.argv:
 print('ProctoOwl da tat.')
 sys.exit(0)
stop.unlink(missing_ok=True)
urlfile.unlink(missing_ok=True)
processes=[]
def launch(name,cmd,cwd=base,envp=None):
 print('Starting',name,flush=True)
 with open(logs/(name+'.log'),'wb') as f:
  p=sp.Popen([str(a) for a in cmd],cwd=cwd,env=envp,stdin=sp.DEVNULL,stdout=f,stderr=f,creationflags=sp.CREATE_NO_WINDOW)
 processes.append((name,p))
def check():
 if stop.exists():raise SystemExit(0)
 for name,p in processes:
  if p.poll()!=None:raise RuntimeError('Stopped: '+name+' - see logs/'+name+'.log')
def ready(port):
 for i in range(180):
  check()
  try:
   with socket.create_connection(('127.0.0.1',port),.3):return
  except OSError:time.sleep(.3)
 raise RuntimeError('Port timeout '+str(port))
def readcf():return (logs/'cloudflare.log').read_text(errors='ignore')
def listening(port):
 try:
  with socket.create_connection(('127.0.0.1',port),.3):return True
 except OSError:return False

def local_db():
 sys.path.insert(0,str(api))
 from app.core.database import engine
 from alembic.script import ScriptDirectory
 head=ScriptDirectory(str(api/'alembic')).get_current_head()
 target=engine.url
 local=target.host in ('localhost','127.0.0.1')
 neon=(target.host or '').endswith('.neon.tech') and target.query.get('sslmode')=='verify-full' and target.query.get('channel_binding')=='require' and not {'host','hostaddr','service'}.intersection(target.query)
 if target.database!='pbl6' or not (local or neon):
  raise RuntimeError('Expected local pbl6 or a verified Neon pbl6 connection')
 if local and not listening(5432):
  print('Starting the existing localhost database',flush=True)
  docker=shutil.which('docker.exe')
  if not docker:raise RuntimeError('Docker Desktop required')
  sp.run([docker,'desktop','start','--timeout','110'],check=True,timeout=125)
  config=json.loads(sp.check_output([docker,'inspect','pbl6-postgres','--format','{{json .HostConfig.PortBindings}}']))
  if config.get('5432/tcp')!=[{'HostIp':'127.0.0.1','HostPort':'5432'}]:raise RuntimeError('Expected private PostgreSQL on localhost')
  sp.run([docker,'start','pbl6-postgres'],check=True,timeout=60)
  ready(5432)
 for i in range(30):
  try:
   with engine.connect() as conn:
    conn.exec_driver_sql('SET TRANSACTION READ ONLY')
    version=conn.exec_driver_sql('select version_num from alembic_version').scalar_one()
    if version!=head:raise RuntimeError(f'Database is at migration {version}, the code needs {head}. Run alembic upgrade head in backend first')
    print('PostgreSQL pbl6 OK' if local else 'Neon pbl6 TLS OK',flush=True)
    break
  except RuntimeError:raise
  except Exception:
   if i==29:raise RuntimeError('Database connection unavailable') from None
   time.sleep(1)
 engine.dispose()

def status(url,headers={}):
 req=urllib.request.Request(url,headers=headers)
 with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req,timeout=4) as r:return json.load(r)

def boot():
 for port in [18987,18988,18989,18990]:
  with socket.socket() as s:s.bind(('127.0.0.1',port))
 local_db()
 node=shutil.which('node.exe')
 child=dict(os.environ,NEXT_PUBLIC_OWL_SAME_ORIGIN='1',PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1',NEXT_TELEMETRY_DISABLED='1')
 if not listening(8765):
  launch('worker',[api/'.venv-proctor/Scripts/python.exe','-B','-m','proctor_worker'],api,child)
 if not (web/'.next/BUILD_ID').is_file():raise RuntimeError('Run infra/tunnel/build.cmd before starting the tunnel')
 launch('next',[node,'node_modules/next/dist/bin/next','start','-H','127.0.0.1','-p','18988'],web,child)
 ready(18988)
 ready(8765)
 key=(api/'private/proctor-worker.key').read_text().strip()
 health=status('http://127.0.0.1:8765/health',{'X-Proctor-Worker-Key':key})
 if not health.get('model_loaded') or health.get('yolo')!='READY' or health.get('gaze')=='UNAVAILABLE':raise RuntimeError('Worker is not ready')
 print('Worker:',health['yolo'],health.get('gaze'),flush=True)
 for asset in ('worker.js','screen.mjs','runtime/objects.onnx','runtime/face.task','runtime/vision_wasm_internal.wasm','runtime/ort-wasm-simd-threaded.wasm'):
  p=web/'public/proctor-v1'/asset
  if not p.is_file() or p.stat().st_size==0:raise RuntimeError('Missing proctor asset '+asset)
 launch('cloudflare',[shutil.which('cloudflared.exe') or base/'cloudflared.exe','tunnel','--no-autoupdate','--metrics','127.0.0.1:18990','--protocol','http2','--url','http://127.0.0.1:18987'])
 for _ in range(150):
  check()
  m=re.search(r'https://[a-zA-Z0-9-]+(?:\.z[0-9]+)?\.trycloudflare\.com\b',readcf())
  if m:break
  time.sleep(.4)
 else:raise RuntimeError('Cloudflare URL timeout')
 origin=m[0]
 from sfu import spec
 exe,sfu_env,lk_env=spec(api)
 launch('livekit',[exe],exe.parent,sfu_env)
 ready(7880)
 print('LiveKit SFU ready',flush=True)
 e=dict(child,ENVIRONMENT='production',COOKIE_SECURE='true',CORS_ORIGINS=json.dumps([origin,'http://localhost:3000','http://127.0.0.1:3000']),JWT_SECRET=secrets.token_urlsafe(64),PROCTOR_MODEL_ENABLED='true',PROCTOR_CLIENT_SCREENING='true',PROCTOR_GAZE_CALIBRATION='false',PROCTOR_SIMULATOR_ENABLED='false',PROCTOR_DIAGNOSTICS='false')
 e.update(**lk_env,LIVEKIT_URL='wss://'+origin[8:])
 launch('api',[sys.executable,'-B','-m','uvicorn','app.main:app','--host','127.0.0.1','--port','18989','--no-access-log'],api,e)
 ready(18989)
 if status('http://127.0.0.1:18989/api/v1/health')['data']['database']!='ok':raise RuntimeError('Database not ready')
 code=secrets.token_urlsafe(20)
 launch('gate',[node,'local-gate-screened.cjs'],base,dict(child,OWL_ORIGIN=origin,OWL_CODE=code))
 ready(18987)
 for _ in range(120):
  check()
  if 'Registered tunnel connection' in readcf():break
  time.sleep(.5)
 else:raise RuntimeError('Tunnel connection timeout')
 check()
 note='ProctoOwl | Truy cập riêng vào hệ thống trên máy chủ\n\n'+origin+'\nMã truy cập    '+code+'\n\nTừ máy khác, nhập mã trước, sau đó đăng nhập với tài khoản và mật khẩu localhost.\n\nDữ liệu dùng chung với localhost. Thao tác thay đổi dữ liệu và nộp bài được ghi vào hệ thống gốc.\nGiữ kín mã này. Không gửi tệp này cho người khác. Mã từng dùng cho bản mẫu không còn hiệu lực.\nGiữ máy chủ và mạng hoạt động trong suốt buổi thi. Dùng stop.cmd để dừng đường hầm. Lần chạy start.cmd tiếp theo sau khi tắt sẽ tạo địa chỉ và mã mới.\n'
 info.write_text(note,encoding='utf-8-sig')
 urlfile.write_text(origin,encoding='ascii')
 print('Ready:',origin,flush=True)
 while True:
  check()
  time.sleep(.8)

try:boot()
finally:
 for name,p in sorted(processes,key=lambda item:item[0]!='cloudflare'):
  if p.poll()==None:
   if name in ('worker','api'):
    sp.run(['taskkill.exe','/PID',str(p.pid),'/T','/F'],stdout=sp.DEVNULL,stderr=sp.DEVNULL)
   else:p.terminate()
 for name,p in processes:
  try:p.wait(6)
  except sp.TimeoutExpired:p.kill()
 stop.unlink(missing_ok=True)
 urlfile.unlink(missing_ok=True)
 if info.exists():info.write_text('Phiên đã tắt. Chạy start.cmd để mở lại.',encoding='utf-8-sig')
