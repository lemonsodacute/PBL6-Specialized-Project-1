const assert=require('node:assert/strict')
const {test}=require('node:test')
const path=require('node:path'), fs=require('node:fs'),vm=require('node:vm')
const file=process.argv[2]||path.join(__dirname,'../infra/tunnel/local-gate-screened.cjs')
const origin='https://test-auth.trycloudflare.com'
const listeners={}
let onRequest
const mockHTTP={createServer(handle){ onRequest=handle;return {on(){},listen(){}} }}
const proxy={on(n,h){listeners[n]=h},web(r,s){s.forwarded=true}}
vm.runInNewContext(fs.readFileSync(file,'utf8'),{
 require(name){
  if(name==='http')return mockHTTP
  if(name==='crypto')return require('node:crypto')
  if(name.endsWith('http-proxy'))return {createProxyServer(){return proxy}}
  throw Error(name)
 },
 URL,URLSearchParams,process:{env:{OWL_ORIGIN:origin, OWL_CODE:'unit-test-code-not-a-real-one'}},console
})
function req(url,method='POST',site=origin,port=18987){
 return {url,method,socket:{localPort:port},headers:{origin:site,host:new URL(origin).host}}
}
function response(url,method='POST',status=200,issued=true,site=origin,port=18987){
 const headers={'set-cookie':issued?['auth_token=fixture; HttpOnly','refresh_token=fixture; Secure']:[]}
 listeners.proxyRes({headers,statusCode:status},req(url,method,site,port))
 return headers['set-cookie']
}
for(const path of ['login','register','refresh']){
 test('successful '+path+' keeps each auth cookie and extends the protected gate',()=>{
  const cookies=response('/api/v1/auth/'+path)
  assert.equal(cookies.length,3)
  assert.equal(cookies[0],'auth_token=fixture; HttpOnly')
  assert.equal(cookies[1],'refresh_token=fixture; Secure')
  assert.match(cookies[2],/^__Host-owl=[a-f0-9]{64}; Secure; HttpOnly; SameSite=Lax; Path=\/; Max-Age=28800$/)
 })
}
test('no renewal for unrelated traffic, other origins, local port or failures',()=>{
 const url='/api/v1/auth/refresh'
 for(const args of [[url,'POST',401],[url,'POST',403],[url,'POST',500],[url,'POST',200,false],[url,'POST',200,true,'https://other.invalid'],[url,'POST',200,true,origin,3000],['/api/v1/auth/logout'],['/api/v1/auth/me'],['/other'],[url,'GET']]){
  assert.ok(!response(...args).some(v=>v.startsWith('__Host-owl=')))
 }
})
test('a refresh request requires a valid gate first',()=>{
 const request=req('/api/v1/auth/refresh')
 const result={setHeader(){},end(){},writeHead(status){this.status=status}}
 onRequest(request,result)
 assert.equal(result.status,403)
 assert.ok(!result.forwarded)
})
