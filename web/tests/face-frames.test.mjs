import test from 'node:test';
import assert from 'node:assert/strict';
import {ARKIT_COUNT,ARKIT_INDEX,ARKIT_NAMES,decodeFaceFrames,decodeFaceStop,FaceTimeline,PlaybackClock,
  streamKey,emotionText,semanticEmotionText} from '../src/face-frames.ts';

const frames=(count,fill)=>Buffer.from(Array.from({length:count*ARKIT_COUNT},(_,i)=>fill(Math.floor(i/ARKIT_COUNT),i%ARKIT_COUNT))).toString('base64');
const message=(seq,start,count,fill=()=>0,extra={})=>({type:'face_frames',robot_id:'annie-a',conversation_id:'turn-a',
  stream_epoch:1,seq,start_sample:start,sample_rate:24000,fps:30,frame_count:count,layout:'arkit52',encoding:'u8',
  weights:frames(count,fill),final:false,latency_ms:40,infer_ms:12,engine:'lam',...extra});

test('the 52 ARKit names are the sidecar order: alphabetical, jawOpen at 24',()=>{
  assert.equal(ARKIT_COUNT,52);
  assert.deepEqual([...ARKIT_NAMES],[...ARKIT_NAMES].sort());
  assert.equal(ARKIT_INDEX.jawOpen,24);assert.equal(ARKIT_INDEX.eyeBlinkLeft,8);
});

test('face_frames decode to weights on the reb_tts sample cursor; anything else is ignored',()=>{
  const chunk=decodeFaceFrames(message(1,2400,3,(frame,index)=>index===24?255*frame/2:0));
  assert.equal(chunk.key,streamKey('turn-a',1));
  assert.deepEqual([chunk.startSample,chunk.count,chunk.samplesPerFrame,chunk.seq],[2400,3,800,1]);
  assert.deepEqual([0,1,2].map(frame=>Math.round(chunk.weights[frame*52+24]*1000)/1000),[0,0.498,1]);
  assert.equal(decodeFaceFrames({type:'mouth_script'}),null);
  assert.throws(()=>decodeFaceFrames({...message(1,0,3),frame_count:4}),/长度/);
  assert.throws(()=>decodeFaceFrames({...message(1,0,3),sample_rate:22050}),/格式/);
  assert.deepEqual(decodeFaceStop({type:'face_stop',conversation_id:'turn-a',stream_epoch:1,at_sample:9600,reason:'stop'}),
    {key:streamKey('turn-a',1),atSample:9600,reason:'stop'});
});

test('the timeline interpolates across chunk joints and knows before, after and stop',()=>{
  const timeline=new FaceTimeline(),out=new Float32Array(52);
  timeline.add(decodeFaceFrames(message(1,0,2,(frame,index)=>index===24?(frame?100:0):0)),0);
  timeline.add(decodeFaceFrames(message(2,1600,2,(frame,index)=>index===24?200:0)),0);
  assert.equal(timeline.sample(400,out),'active');
  assert.equal(Math.round(out[24]*255),50);  // halfway between frames 0 and 1
  assert.equal(timeline.sample(1200,out),'active');
  assert.equal(Math.round(out[24]*255),150);  // frame 1 (100) towards the next chunk's first frame (200)
  assert.equal(timeline.sample(3300,out),'after');
  timeline.stop(streamKey('turn-a',1),1000);
  assert.equal(timeline.sample(1200,out),'after');
  timeline.add(decodeFaceFrames(message(1,800,2,()=>0,{conversation_id:'turn-b'})),5);
  assert.equal(timeline.key,streamKey('turn-b',1));
  assert.deepEqual([timeline.sample(0,out),timeline.frames,timeline.stoppedAt],['before',2,null]);
});

test('frames that arrive after their sound was played are counted as late',()=>{
  const timeline=new FaceTimeline();
  timeline.add(decodeFaceFrames(message(1,0,12)),0,2400);
  assert.equal(timeline.late,3);
  timeline.add(decodeFaceFrames(message(1,0,12)),0,9000);  // a repeat of seq 1 changes nothing
  assert.deepEqual([timeline.late,timeline.frames],[3,12]);
});

test('the clock follows playback receipts, prefers the robot speaker and never runs away',()=>{
  const clock=new PlaybackClock(),key=streamKey('turn-a',1);
  const receipt=(type,played,source='speaker')=>({type,data:{conversation_id:'turn-a',stream_epoch:1,
    played_sample_count:played,sample_rate:24000,source}});
  assert.equal(clock.cursor(key,0),null);
  clock.onReceipt(receipt('tts.playback.progress',2400,'browser_test'),0);
  clock.onReceipt(receipt('tts.playback.progress',4800),0);
  assert.deepEqual(clock.cursor(key,100),{samples:4800+2400,source:'speaker',state:'playing'});
  assert.equal(clock.cursor(key,2000).source,'browser_test');  // the speaker went quiet: the browser audition
  const alone=new PlaybackClock();
  alone.onReceipt(receipt('tts.playback.progress',4800),0);
  assert.equal(alone.cursor(key,5000).samples,4800+12000);  // at most 0.5 s past the last receipt
  assert.equal(alone.cursor(key,5000).state,'held','a disconnected speaker must not freeze the last lip shape');
  alone.onReceipt(receipt('tts.playback.progress',18400),5010);
  assert.equal(alone.cursor(key,5010).state,'playing');
  clock.onReceipt(receipt('tts.playback.held',6000),200);
  assert.deepEqual(clock.cursor(key,900),{samples:6000,source:'speaker',state:'held'});
  clock.onReceipt(receipt('tts.playback.stopped',6100),300);
  assert.equal(clock.cursor(key,400).state,'ended');
  assert.equal(clock.onReceipt({...receipt('tts.playback.progress',1),data:{...receipt('x',1).data,sample_rate:16000}},0),null);
  assert.equal(clock.onReceipt({type:'tts.playback.hold',data:{}},0),null);
});

test('the browser audition only says started and drained: its cursor keeps running in between',()=>{
  const clock=new PlaybackClock(),key=streamKey('turn-a',1);
  const receipt=(type,played)=>({type,data:{conversation_id:'turn-a',stream_epoch:1,played_sample_count:played,
    sample_rate:24000,source:'browser_test'}});
  clock.onReceipt(receipt('tts.playback.started',0),1000);
  assert.equal(clock.cursor(key,4000).samples,72000);  // 3 s later: 3 s of audio, not frozen at 0.5 s
  clock.onReceipt(receipt('tts.playback.drained',96000),5000);
  assert.deepEqual(clock.cursor(key,6000),{samples:96000,source:'browser_test',state:'ended'});
});

test('face_frames may carry what Audio2Emotion hears; the panel shows the two strongest',()=>{
  const weights=btoa(String.fromCharCode(...new Uint8Array(52)));
  const chunk=decodeFaceFrames({type:'face_frames',conversation_id:'turn-a',stream_epoch:1,seq:1,start_sample:0,
    frame_count:1,layout:'arkit52',encoding:'u8',sample_rate:24000,fps:30,weights,emotion:{joy:0.62,amazement:1.4,x:'?'}});
  assert.deepEqual(chunk.emotion,{joy:0.62,amazement:1});
  assert.equal(emotionText(chunk.emotion),'惊奇 100 · 开心 62');
  assert.equal(emotionText(null),'');
  const plain=decodeFaceFrames({type:'face_frames',conversation_id:'turn-a',stream_epoch:1,seq:2,start_sample:800,
    frame_count:1,layout:'arkit52',encoding:'u8',sample_rate:24000,fps:30,weights});
  assert.equal(plain.emotion,null);
});

test('emotions follow the playing frame, clear on neutral, and never follow future packets',()=>{
  const timeline=new FaceTimeline(),out=new Float32Array(52);
  timeline.add(decodeFaceFrames(message(1,0,8,undefined,{emotion_changes:[
    [2,{joy:0.4}],[5,{}],[-1,{fear:0.5}],[8,{anger:1}],'broken',
  ]})),0);
  timeline.add(decodeFaceFrames(message(2,6400,4,undefined,{emotion:{sadness:0.3}})),1);
  for(const [cursor,want] of [[0,null],[1599,null],[1600,{joy:0.4}],[4000,null],[6400,{sadness:0.3}],[2000,{joy:0.4}]]){
    assert.equal(timeline.sample(cursor,out),'active');
    assert.deepEqual(timeline.emotion,want);
  }
});

test('an interruption ends even prebuffered animation, including stop before frames and late old turns',()=>{
  const timeline=new FaceTimeline(),out=new Float32Array(52);
  const block=(epoch,seq=1,start=0)=>decodeFaceFrames(message(seq,start,15,()=>100,{stream_epoch:epoch}));
  timeline.stop(block(1).key,null);
  timeline.add(block(1),1);
  assert.equal(timeline.sample(0,out),'empty');
  timeline.add(block(2),2);
  timeline.add(block(2,2,12000),3);
  timeline.stop(block(2).key,24000);
  assert.equal(timeline.sample(800,out),'after');
  timeline.add(block(3),4);
  timeline.add(block(4),5);
  timeline.add(block(2,3,24000),6);
  timeline.add(block(3,2,12000),7);
  assert.equal(timeline.key,block(4).key);
  timeline.stop(block(4).key,null,'replaced');
  timeline.add(block(4,1,96000),8);
  assert.equal(timeline.sample(96000,out),'active');
  timeline.reset();
  timeline.add(block(1),9);
  assert.equal(timeline.sample(0,out),'active');
});

test('late progress cannot revive an ended speaker',()=>{
  const clock=new PlaybackClock(),key=streamKey('turn-a',1);
  const data={conversation_id:'turn-a',stream_epoch:1,played_sample_count:4800,sample_rate:24000,source:'speaker'};
  clock.onReceipt({type:'tts.playback.stopped',data},0);
  clock.onReceipt({type:'tts.playback.progress',data},20);
  assert.deepEqual(clock.cursor(key,200),{state:'ended',samples:4800,source:'speaker'});
});

test('local audition follows consumed samples through rebuffering and stops on cleanup',async()=>{
  const {auditionCursor,updateAudition}=await import('../src/audition-cursor.ts');
  const stream=streamKey('turn-a',2);
  const report={stream,playedMs:500,bufferMs:40,held:false,state:'playing'};
  updateAudition('roomv2',report,50);
  assert.equal(auditionCursor('roomv2',stream,60).samples,510*24);
  assert.equal(auditionCursor('roomv2',stream,950).samples,540*24);
  assert.equal(auditionCursor('roomv3',stream,60),null);
  assert.equal(auditionCursor('roomv2','other',60),null);
  updateAudition('roomv2',{...report,playedMs:540,state:'rebuffering'},1000);
  assert.equal(auditionCursor('roomv2',stream,1040).state,'held');
  updateAudition('roomv2',{...report,playedMs:550},1500);
  assert.equal(auditionCursor('roomv2',stream,1510).samples,560*24);
  updateAudition('roomv2',null,1600);
  assert.equal(auditionCursor('roomv2',stream,1610),null);
});

test('face_frames carry cloud semantic emotion and sound tags aligned to the playing frame and clear on stop',()=>{
  const timeline=new FaceTimeline(),out=new Float32Array(52);
  const c1=decodeFaceFrames(message(1,0,4,undefined,{semantic_emotion:'excited',semantic_sound:['laughing']}));
  const c2=decodeFaceFrames(message(2,3200,4,undefined,{semantic_emotion:'sad',semantic_sound:['sighing']}));
  assert.equal(c1.semanticEmotion,'excited');
  assert.deepEqual(c1.semanticSound,['laughing']);
  assert.equal(semanticEmotionText(c1.semanticEmotion,c1.semanticSound),'开心兴奋 · 笑声');
  assert.equal(semanticEmotionText('neutral',[]),'');
  assert.equal(semanticEmotionText('中',[]),'');

  timeline.add(c1,0);
  timeline.add(c2,1);
  assert.equal(timeline.sample(800,out),'active');
  assert.equal(timeline.semanticEmotion,'excited');
  assert.deepEqual(timeline.semanticSound,['laughing']);
  assert.equal(timeline.sample(4000,out),'active');
  assert.equal(timeline.semanticEmotion,'sad');
  assert.deepEqual(timeline.semanticSound,['sighing']);

  timeline.stop(c1.key,4800);
  assert.equal(timeline.semanticEmotion,null);
  assert.deepEqual(timeline.semanticSound,[]);
});

test('lookahead tells a phrase pause from the end of the reply and from frames not received yet',()=>{
  // 30 fps → 800 samples per frame. Voice, 0.6 s closed (18 frames), voice again.
  const open=(frame,index)=>index===24&&(frame<6||frame>=24)?160:0;
  const timeline=new FaceTimeline();
  timeline.add(decodeFaceFrames(message(1,0,30,open)),0);
  assert.deepEqual(timeline.lookahead(0),{silentS:0,until:'voice'});
  const pause=timeline.lookahead(6*800);
  assert.equal(pause.until,'voice');
  assert.ok(Math.abs(pause.silentS-0.6)<1e-9,`pause ${pause.silentS}`);
  assert.equal(timeline.lookahead(6*800,0.3*24000).until,'horizon');
  // The last received frames are closed but the reply is not final: the pause length is unknown.
  assert.equal(timeline.lookahead(26*800).until,'voice');
  const tail=new FaceTimeline();
  tail.add(decodeFaceFrames(message(1,0,10,(frame,index)=>index===24&&frame<4?160:0)),0);
  assert.equal(tail.lookahead(4*800).until,'unknown');
  tail.add(decodeFaceFrames(message(2,8000,5,()=>0,{final:true})),0);
  const end=tail.lookahead(4*800);
  assert.equal(end.until,'end');
  assert.ok(Math.abs(end.silentS-0.366667)<1e-3);
  // A missing chunk in the middle is not silence.
  const gap=new FaceTimeline();
  gap.add(decodeFaceFrames(message(1,0,4,()=>0)),0);
  gap.add(decodeFaceFrames(message(3,8000,4,()=>0,{final:true})),0);
  assert.equal(gap.lookahead(0).until,'unknown');
  gap.stop(streamKey('turn-a',1),0);
  assert.equal(gap.lookahead(0).until,'unknown');
});

test('optional lip cues follow the 24 kHz cursor across packets and cannot survive a gap or stop',()=>{
  const timeline=new FaceTimeline(),out=new Float32Array(ARKIT_COUNT);
  const add=(seq,start,values,epoch=1)=>timeline.add(decodeFaceFrames(message(seq,start,1,()=>51,
    {stream_epoch:epoch,lip_jrc_u8:values&&Buffer.from(values).toString('base64')})),0);
  add(1,0,[0,0,255]);add(2,800,[255,204,0]);add(3,2400,[0,255,0]);
  assert.equal(timeline.sample(400,out),'active');
  assert.deepEqual(timeline.lipCue,{jaw:0.5,round:0.4,close:0.5});
  assert.ok(out.every(v=>Math.abs(v-.2)<1e-6));
  timeline.sample(1200,out);
  assert.deepEqual(timeline.lipCue,{jaw:1,round:0.8,close:0});
  timeline.sample(1800,out);
  assert.equal(timeline.lipCue,undefined);
  timeline.sample(2400,out);
  timeline.stop(timeline.key,99900);
  assert.equal(timeline.lipCue,undefined);
  add(4,3200,[255,0,0]);
  assert.equal(timeline.sample(3200,out),'after');
  add(1,0,[0,255,0],2);
  timeline.sample(0,out);
  assert.equal(timeline.lipCue.round,1);
  add(1,0,null,3);
  assert.equal(timeline.lipCue,undefined);
  add(2,800,[0,255],3);
  for(const cursor of [0,800]){
    assert.equal(timeline.sample(cursor,out),'active');
    assert.equal(timeline.lipCue,undefined);
  }
  assert.equal(decodeFaceFrames(message(1,0,1,()=>0,{lip_jrc_u8:'!!!!'})).lips,undefined);
});
