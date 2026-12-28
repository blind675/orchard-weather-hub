#!/usr/bin/env node
'use strict';

/* Read-only FieldClimate fetch through an already-authorized Chromium profile.
 * Authentication values are read and used inside page memory and are never
 * returned to this process or printed. Optional login credentials are accepted
 * only through environment variables. */

const cdpBase = (process.argv[2] || 'http://127.0.0.1:9222').replace(/\/$/, '');
const targetNeedle = process.argv[3];
const endpoint = process.argv[4];
const pageUrl = process.argv[5];
if (!targetNeedle || !pageUrl || !endpoint || !endpoint.startsWith('https://api.fieldclimate.com/v2/')) {
  console.error(JSON.stringify({error: 'CDP target, station page, or FieldClimate v2 endpoint is invalid.'}));
  process.exit(2);
}

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

async function getTarget() {
  let targets = await (await fetch(`${cdpBase}/json/list`)).json();
  let target = targets.find(t => t.type === 'page' && t.url.includes(targetNeedle));
  if (!target) {
    const response = await fetch(`${cdpBase}/json/new?${encodeURIComponent(pageUrl)}`, {method: 'PUT'});
    if (!response.ok) throw new Error(`Nu am putut deschide pagina (${response.status}).`);
    target = await response.json();
    await sleep(6000);
  }
  return target;
}

async function connect(wsUrl) {
  const ws = new WebSocket(wsUrl);
  await new Promise((resolve, reject) => {
    ws.addEventListener('open', resolve, {once: true});
    ws.addEventListener('error', () => reject(new Error('Conexiunea CDP a eșuat.')), {once: true});
  });
  let seq = 0;
  const pending = new Map();
  ws.addEventListener('message', event => {
    const message = JSON.parse(event.data);
    if (message.id && pending.has(message.id)) {
      const {resolve, reject} = pending.get(message.id);
      pending.delete(message.id);
      message.error ? reject(new Error(message.error.message)) : resolve(message.result);
    }
  });
  const call = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++seq;
    pending.set(id, {resolve, reject});
    ws.send(JSON.stringify({id, method, params}));
  });
  return {ws, call};
}

async function evaluate(call, expression) {
  const response = await call('Runtime.evaluate', {
    expression, awaitPromise: true, returnByValue: true, userGesture: false
  });
  if (response.exceptionDetails) throw new Error('Evaluarea în pagina FieldClimate a eșuat.');
  return response.result?.value;
}

async function ensureLogin(call) {
  const ready = await evaluate(call, `Boolean(localStorage.getItem('currentUser'))`);
  if (ready) return;
  const username = process.env.FIELDCLIMATE_USERNAME;
  const password = process.env.FIELDCLIMATE_PASSWORD;
  if (!username || !password) throw new Error('AUTH_REQUIRED: sesiunea FieldClimate a expirat.');
  const expr = `(()=>{
    const set=(el,v)=>{const s=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;s.call(el,v);el.dispatchEvent(new Event('input',{bubbles:true}));el.dispatchEvent(new Event('change',{bubbles:true}));};
    const inputs=[...document.querySelectorAll('input')].filter(x=>x.offsetParent!==null);
    const p=inputs.find(x=>x.type==='password');
    const u=inputs.find(x=>x!==p && ['text','email'].includes(x.type));
    if(!u||!p)return false;
    set(u,${JSON.stringify(username)});set(p,${JSON.stringify(password)});
    const b=document.querySelector('button[type="submit"]')||[...document.querySelectorAll('button')].find(x=>/login|sign in|accedi/i.test(x.innerText));
    if(!b)return false;b.click();return true;
  })()`;
  const submitted = await evaluate(call, expr);
  if (!submitted) throw new Error('AUTH_REQUIRED: formularul de autentificare nu a fost recunoscut.');
  await sleep(8000);
  const logged = await evaluate(call, `Boolean(localStorage.getItem('currentUser'))`);
  if (!logged) throw new Error('AUTH_REQUIRED: autentificarea automată nu a reușit.');
}

async function fetchPayload(call) {
  const expr = `(async()=>{
    const raw=localStorage.getItem('currentUser');
    if(!raw)return JSON.stringify({status:401,error:'AUTH_REQUIRED'});
    const u=JSON.parse(raw);
    const r=await fetch(${JSON.stringify(endpoint)},{headers:{Authorization:String(u.token_type)+' '+String(u.access_token),Accept:'application/json'}});
    let body;try{body=await r.json()}catch(e){body={error:'Răspunsul nu este JSON.'}}
    return JSON.stringify({status:r.status,body});
  })()`;
  return JSON.parse(await evaluate(call, expr));
}

(async () => {
  let socket;
  try {
    const target = await getTarget();
    const connected = await connect(target.webSocketDebuggerUrl);
    socket = connected.ws;
    await connected.call('Runtime.enable');
    await ensureLogin(connected.call);
    let result = await fetchPayload(connected.call);
    if (result.status === 401 || result.status === 403) {
      await connected.call('Page.reload', {ignoreCache: true});
      await sleep(7000);
      await ensureLogin(connected.call);
      result = await fetchPayload(connected.call);
    }
    if (result.status !== 200) throw new Error(`FieldClimate API a răspuns cu ${result.status}.`);
    process.stdout.write(JSON.stringify(result.body));
  } catch (error) {
    console.error(JSON.stringify({error: String(error.message || error)}));
    process.exit(1);
  } finally {
    if (socket) socket.close();
  }
})();
