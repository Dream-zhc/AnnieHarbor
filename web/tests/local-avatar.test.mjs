import assert from 'node:assert/strict';
import test from 'node:test';
import {
  isRealisticModel,
  modelCategory,
  modelLabel,
  pickStudioDefaultModel,
  readGlbBuffer,
} from '../src/local-avatar.ts';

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
  assert.equal(modelLabel('Emma.glb'),'Emma · 写实全身');
  assert.equal(isRealisticModel('Sora05.glb'),true);
  assert.equal(isRealisticModel('Emma.glb'),true);
  assert.equal(modelCategory('Firefly.vrm'),'anime');
  assert.equal(modelCategory('anna.pmx'),'mmd');
  assert.equal(modelCategory(null),'white');
  assert.equal(pickStudioDefaultModel(['Firefly.vrm','Sora05.glb','Emma.glb']),'Sora05.glb');
  assert.equal(pickStudioDefaultModel(['Firefly.vrm','Emma.glb']),'Emma.glb');
  assert.equal(pickStudioDefaultModel([]),null);
  for(const name of ['Sora05.glb','Firefly.vrm','Emma.glb']){
    assert.deepEqual(new Uint8Array(await readGlbBuffer(name,signal)),bytes);
  }
  const manual=new File([bytes],'manual.glb');
  assert.deepEqual(new Uint8Array(await readGlbBuffer(manual,signal)),bytes);
  await assert.rejects(readGlbBuffer('Sora05-game.glb',signal),/允许/);
  await assert.rejects(readGlbBuffer('Sora05.glb',AbortSignal.abort()),{name:'AbortError'});
  assert.deepEqual(requested,['/api/local-avatar/asset/Sora05.glb','/api/local-avatar/asset/Firefly.vrm','/api/local-avatar/asset/Emma.glb']);
});

test('readGlbBuffer reports streaming progress and enforces 64 MiB cap on chunked bodies',async t=>{
  const chunk1=new Uint8Array([1,2,3,4]);
  const chunk2=new Uint8Array([5,6,7,8]);
  t.mock.method(globalThis,'fetch',async()=>{
    const stream=new ReadableStream({
      start(controller){
        controller.enqueue(chunk1);
        controller.enqueue(chunk2);
        controller.close();
      },
    });
    return new Response(stream,{headers:{'content-length':'8'}});
  });
  const steps=[];
  const buf=await readGlbBuffer('Sora05.glb',new AbortController().signal,(loaded,total)=>steps.push([loaded,total]));
  assert.deepEqual(Array.from(new Uint8Array(buf)),[1,2,3,4,5,6,7,8]);
  assert.deepEqual(steps,[[0,8],[4,8],[8,8]]);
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
