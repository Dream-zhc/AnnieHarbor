import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import {probeServerAlive} from '../src/server-probe.ts';

test('probeServerAlive recognizes live 200 and degraded 503 Annie /health JSON',async()=>{
  const ok200=await probeServerAlive(
    new AbortController().signal,
    async()=>new Response(JSON.stringify({ready:true,robots:[]}),{
      status:200,
      headers:{'content-type':'application/json; charset=utf-8'},
    }),
  );
  assert.equal(ok200,true);

  const ok503=await probeServerAlive(
    new AbortController().signal,
    async()=>new Response(JSON.stringify({ready:false,robots:[]}),{
      status:503,
      headers:{'content-type':'application/json'},
    }),
  );
  assert.equal(ok503,true);
});

test('probeServerAlive detects stopped server, proxy/tunnel errors, and timeouts',async()=>{
  for(const status of [502,504,530]){
    const alive=await probeServerAlive(
      new AbortController().signal,
      async()=>new Response('<html>Gateway Error</html>',{
        status,
        headers:{'content-type':'text/html'},
      }),
    );
    assert.equal(alive,false,`status ${status} HTML must count as disconnected`);
  }

  const proxyJson503=await probeServerAlive(
    new AbortController().signal,
    async()=>new Response(JSON.stringify({error:'upstream unavailable'}),{
      status:503,
      headers:{'content-type':'application/json'},
    }),
  );
  assert.equal(proxyJson503,false);

  const refused=await probeServerAlive(
    new AbortController().signal,
    async()=>{throw new TypeError('Failed to fetch');},
  );
  assert.equal(refused,false);

  const timedOut=await probeServerAlive(
    new AbortController().signal,
    async(_url,init)=>new Promise((_resolve,reject)=>{
      init?.signal?.addEventListener('abort',()=>reject(new DOMException('aborted','AbortError')),{once:true});
    }),
    30,
  );
  assert.equal(timedOut,false);
});

test('main.tsx mounts ServerGuard at application root',()=>{
  const src=fs.readFileSync(new URL('../src/main.tsx',import.meta.url),'utf8');
  assert.match(src,/import\s+\{ServerGuard\}\s+from\s+'\.\/server-guard'/);
  assert.match(src,/<ServerGuard>[\s\S]*<\/ServerGuard>/);
});
