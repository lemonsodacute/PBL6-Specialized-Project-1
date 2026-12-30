const http = require('http'), crypto = require('crypto')
const proxy = require('next/dist/compiled/http-proxy').createProxyServer({ws:true, prependPath:false})
const origin=process.env.OWL_ORIGIN, host=new URL(origin).host, code=process.env.OWL_CODE
if(!code || code.length<20 || !/^https:\/\/[a-z0-9-]+(?:\.z[0-9]+)?\.trycloudflare\.com$/.test(origin)) throw Error('Invalid settings')
const key=crypto.randomBytes(32).toString('hex')
const cookie='__Host-owl='+key
const gateCookie=cookie+'; Secure; HttpOnly; SameSite=Lax; Path=/; Max-Age=28800'
// Slide the gate's 8-hour window only when the application actually issues
// a fresh access cookie. Traffic, failed logins and logout cannot extend it.
function renewGateOnAuth(p,r){
 if(local(r)||r.method!=='POST'||p.statusCode!==200||r.headers.origin!==origin)return
 if(!/^\/api\/v1\/auth\/(?:login|register|refresh)$/.test(r.url))return
 const issued=p.headers['set-cookie']
 if(!Array.isArray(issued)||!issued.some(value=>/^auth_token=[^;]+;/.test(value)))return
 p.headers['set-cookie']=[...issued,gateCookie]
}
function local(r){return r.socket.localPort===3000}
function ok(r){return local(r)||(r.headers.cookie||'').split(/;\s*/).includes(cookie)}
function valid(r){
 const localHost=['localhost:3000','127.0.0.1:3000'].includes(r.headers.host)
 const trusted=local(r)?localHost:r.headers.host===host
 const ownOrigin=local(r)?'http://'+r.headers.host:origin
 return trusted && r.url.startsWith('/') && !r.url.startsWith('//') && (!r.headers.origin || r.headers.origin===ownOrigin) && r.headers['sec-fetch-site']!=='cross-site' || (trusted && r.method==='GET' && r.url==='/' && !r.headers.origin)
}
// Only the room signaling endpoint. Never route LiveKit admin APIs.
function rtcRequest(r){
 return r.method==='GET' && /^\/rtc(?:\/v1)?(?:\/validate)?(?:\?|$)/.test(r.url)
}
function dest(r){
 const isAPI=/^\/(api\/v1|uploads)(\/|\?|$)/.test(r.url)
 for(const k of Object.keys(r.headers)) if(k.startsWith('x-forwarded-')||k.startsWith('x-middleware-')||k==='forwarded'||k==='x-real-ip') delete r.headers[k]
 r.headers['x-forwarded-proto']=local(r)?'http':'https'
 r.headers['x-forwarded-for']=r.headers['cf-connecting-ip']||'127.0.0.1'
 r.headers.cookie=(r.headers.cookie||'').split(/;\s*/).filter(x=>!x.startsWith('__Host-owl=')).join('; ')
 if(rtcRequest(r)){
  delete r.headers.cookie
  return {target:'http://127.0.0.1:7880'}
 }
 return {target:'http://127.0.0.1:'+(isAPI?18989:18988)}
}
proxy.on('error',(_,r,s)=>{if(s.writeHead && !s.headersSent) s.writeHead(502);s.end()})
proxy.on('proxyRes',(p,r)=>{
 renewGateOnAuth(p,r)
 // Only static inference binaries can be reused. Never cache requests or evidence.
 const runtime=r.method==='GET' && p.statusCode===200 && !p.headers['set-cookie'] &&
   /^\/proctor-v1\/runtime\/[a-zA-Z0-9_.-]+\.(?:js|mjs|wasm|task|onnx)$/.test(r.url)
 p.headers['cache-control']=runtime?'private, max-age=86400':'private, no-store'
 delete p.headers['x-powered-by']
})
const page=bad=>`<!doctype html><html lang="vi"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>ProctoOwl · Truy cập riêng</title>
<style>*{box-sizing:border-box}body{margin:0;background:radial-gradient(#d6e7e6 .9px,transparent 1px) 0 0/22px 22px,#f4faf9;display:grid;place-items:center;min-height:100dvh;color:#102b43;font:16px/1.5 system-ui}form{background:white;border:1px solid #d4e7e6;border-top:6px solid #006e75;box-shadow:0 12px 54px #103d4512;border-radius:22px;padding:36px;width:min(92vw,425px)}b{color:#006e75;font-size:22px;letter-spacing:-.8px}span{float:right;font-size:13px;background:#ffe489;border-radius:9px;padding:5px 11px}h1{font-size:24px;margin:28px 0 8px}p{color:#536576;font-size:15px}input,button{font:inherit;width:100%;padding:12px 14px;border:1px solid #b6c9cd;border-radius:12px;margin:7px 0 14px}button{color:#fff;font-weight:bold;background:#00666c;cursor:pointer;border:none;margin-bottom:0}input:focus{outline:2px solid #04797e}</style>
<form method="post" action="/_owl"><b>ProctoOwl</b><span>PBL6</span><h1>Truy cập ProctoOwl</h1><p>Nhập mã truy cập riêng của phiên này, sau đó đăng nhập bằng tài khoản ProctoOwl trên máy chủ.</p>${bad?'<p style="color:#a12b2b">Mã chưa đúng. Vui lòng thử lại.</p>':''}<label>Mã truy cập<input type="password" name="code" required autofocus autocomplete="off" maxlength="60"></label><button>Vào ProctoOwl</button></form></html>`
const handle=(r,s)=>{
 s.setHeader('Cache-Control','private, no-store')
 s.setHeader('X-Robots-Tag','noindex, nofollow, noarchive')
 s.setHeader('X-Frame-Options','SAMEORIGIN')
 s.setHeader('Referrer-Policy','same-origin')
 s.setHeader('Permissions-Policy','camera=(self), microphone=(self), display-capture=(self)')
 if(!valid(r)){s.writeHead(403);return s.end()}
 if(!local(r) && r.url==='/_owl' && r.method==='POST'){
  let data=''
  r.on('data',b=>{data+=b;if(data.length>512)r.destroy()})
  r.on('end',()=>{
   if(r.headers.origin!==origin || new URLSearchParams(data).get('code')!==code){
    s.writeHead(403,{'content-type':'text/html; charset=utf-8'});return s.end(page(true))
   }
   s.writeHead(303,{'Set-Cookie':gateCookie,Location:'/login'});s.end()
  })
  return
 }
 if(!ok(r)){
  if(r.method!=='GET'||/^\/(api|uploads|_next)(\/|$)/.test(r.url)){s.writeHead(403);return s.end()}
  s.writeHead(200,{'content-type':'text/html; charset=utf-8'});return s.end(page(false))
 }
 proxy.web(r,s,dest(r))
}
function serve(port){
const server=http.createServer(handle)
server.on('upgrade',(r,s,h)=>{
 if(!valid(r)||!r.headers.origin||!ok(r)||(!r.url.startsWith('/api/v1/')&&!rtcRequest(r)))return s.destroy()
 proxy.ws(r,s,h,dest(r))
})
server.listen(port,'127.0.0.1',()=>console.log('Ready',port))
}
serve(18987)
