from pathlib import Path
import os,sys,socket,time,subprocess as sp
base=Path(__file__).resolve().parent
os.chdir(base)
logs=base/'logs'/'local'
logs.mkdir(parents=True,exist_ok=True)
import re
def url():
 path=base/'local-url.txt'
 if path.exists():
  val=path.read_text().strip()
  if re.fullmatch(r'https://[a-z0-9-]+(?:\.z[0-9]+)?\.trycloudflare\.com',val):return val
def running():
 if not url():return False
 try:
  with socket.create_connection(('127.0.0.1',18987),1):return True
 except OSError:return False
def start():
 if running():return
 with open(logs/'controller.log','wb') as out,open(logs/'controller.err','wb') as err:
  proc=sp.Popen([sys.executable,'-u','local_site.py'],stdout=out,stderr=err,stdin=sp.DEVNULL,creationflags=sp.CREATE_NO_WINDOW|sp.CREATE_NEW_PROCESS_GROUP)
 print('Dang khoi dong ProctoOwl va Cloudflare Tunnel...')
 for _ in range(420):
  if running():return
  if proc.poll()!=None:break
  time.sleep(.75)
 raise RuntimeError('Khong mo duoc. Kiem tra thu muc logs/local, dac biet controller.err va cloudflare.log.')

if __name__=='__main__':
 mode=sys.argv[1]
 if mode=='stop':
  sp.run([sys.executable,'-B',str(base/'local_site.py'),'stop'],check=True)
 elif mode=='start':
  start()
  print(url())
  print('Ma truy cap rieng: TRUY-CAP-LOCAL.txt')
 else:
  raise SystemExit('Use start or stop')
