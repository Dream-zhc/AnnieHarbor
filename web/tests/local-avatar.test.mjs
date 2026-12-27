import assert from 'node:assert/strict';
import test from 'node:test';
import {modelLabel,readGlbBuffer} from '../src/local-avatar.ts';

test('local GLB and VRM load directly into ArrayBuffer even when response.blob fails',async t=>{
  const bytes=new Uint8Array([0x67,0x6c,0x54,0x46]);
  const {signal}=new AbortController();
  const requested=[];
  t.mock.method(globalThis,'fetch',async (url,options)=>{
    requested.push(url);
    assert.equal(options.signal,signal);
    assert.equal(options.mode,'same-origin');
    const response=new Response(bytes);
    response.blob=async()=>{throw new TypeError('Failed to fetch');};
    return response;
  });
  assert.equal(modelLabel('Sora05.glb'),'Sora 05 · 写实');
  for(const name of ['Sora05.glb','Firefly.vrm']){
    assert.deepEqual(new Uint8Array(await readGlbBuffer(name,signal)),bytes);
  }
  const manual=new File([bytes],'manual.glb');
  assert.deepEqual(new Uint8Array(await readGlbBuffer(manual,signal)),bytes);
  await assert.rejects(readGlbBuffer('Sora05-game.glb',signal),/允许/);
  await assert.rejects(readGlbBuffer('Sora05.glb',AbortSignal.abort()),{name:'AbortError'});
  assert.deepEqual(requested,['/api/local-avatar/asset/Sora05.glb','/api/local-avatar/asset/Firefly.vrm']);
});

test('GLB limit is checked both before reading and after decoding without Content-Length',async t=>{
  const {signal}=new AbortController();
  const tooLarge=64*1024*1024+1;
  let reads=0;
  const headers=new Headers({'content-length':String(tooLarge)});
  t.mock.method(globalThis,'fetch',async()=>({
    ok:true,headers,arrayBuffer:async()=>{reads++;return {byteLength:tooLarge};},
  }));
  await assert.rejects(readGlbBuffer('Sora05.glb',signal),/64 MiB/);
  assert.equal(reads,0);
  headers.delete('content-length');
  await assert.rejects(readGlbBuffer('Sora05.glb',signal),/64 MiB/);
  assert.equal(reads,1);
});
