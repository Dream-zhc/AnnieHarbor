import test from 'node:test';
import assert from 'node:assert/strict';
import {ARKIT_COUNT,ARKIT_INDEX,ARKIT_NAMES} from '../src/face-frames.ts';
import {AliveEngine,parseRoomPerception,positionTextToAngles,maaiText} from '../src/face-perception.ts';
import {ExpressionLayer} from '../src/face-rig.ts';

test('parseRoomPerception normalizes real visualllm, touch, radar, gas, face and gesture packets',()=>{
  const vis=parseRoomPerception('visualllm',{
    type:'visualllm',
    observations:{people:[{label:'小明',name:'小明',known:true,is_gaze_target:true,position:{text:'偏左'},action:'挥手'}]},
  });
  assert.equal(vis?.kind,'vision');
  assert.equal(vis?.label,'小明');
  assert.equal(vis?.wave,true);
  assert.ok(vis&&vis.yaw>0.2);

  const touch=parseRoomPerception('visualdata',{type:'touch',data:{level:2,name:'头顶'}});
  assert.deepEqual(touch,{kind:'touch',level:2,part:'头顶'});

  const radar=parseRoomPerception('visualdata',{type:'pressure',data:{sensor_type:'radar',level:3}});
  assert.deepEqual(radar,{kind:'radar',close:true});

  const gas=parseRoomPerception('visualdata',{type:'gas',data:{level:1}});
  assert.deepEqual(gas,{kind:'gas',level:1});

  const face=parseRoomPerception('visualdata',{type:'vision.perception',kind:'face',tracks:[{x:0.2,y:0.4,name:'Alice'}]});
  assert.equal(face?.kind,'vision');
  assert.ok(face&&face.yaw>0.15);

  const right=positionTextToAngles('画面偏右，偏下');
  assert.ok(right.yaw<-0.2&&right.pitch>0.05);
});

test('AliveEngine enforces reachy_alive priority: speaking/cloud > reflex > social_gaze > patrol > idle',()=>{
  let randIdx=0;
  const vals=[0.2,0.7,0.4,0.1];
  const alive=new AliveEngine(0,()=>vals[randIdx++%vals.length]);

  // Idle patrol by default when nobody is around.
  const d0=alive.step(1,{speaking:false,hasManual:false,hasCloud:false,idlePatrol:true,perceptionEnabled:true});
  assert.equal(d0.layer,'patrol');

  // Seeing a person on the left triggers social_gaze toward their yaw and suppresses wandering.
  alive.observe({kind:'vision',people:1,label:'小明',known:true,yaw:0.28,pitch:-0.02},2);
  const d1=alive.step(2.1,{speaking:false,hasManual:false,hasCloud:false,idlePatrol:true,perceptionEnabled:true});
  assert.equal(d1.layer,'social_gaze');
  assert.ok(d1.gazeTarget&&d1.gazeTarget.yaw>0.25);

  // A touch is answered a quarter of a second later, when every signal about it is in.
  alive.observe({kind:'touch',level:2,part:'头顶'},9);
  const felt=alive.step(9.05,{speaking:false,hasManual:false,hasCloud:false,idlePatrol:true,perceptionEnabled:true});
  assert.equal(felt.cue.play,null);
  alive.observe({kind:'vision',people:1,label:'小明',known:true,yaw:0.28,pitch:-0.02},9.1);
  const d2=alive.step(9.3,{speaking:false,hasManual:false,hasCloud:false,idlePatrol:true,perceptionEnabled:true});
  assert.equal(d2.layer,'reflex');
  assert.equal(d2.cue.play.group,'enjoy');
  assert.equal(d2.moodHint,'warm');
  assert.ok(d2.gazeTarget.yaw>0.25,'still facing the person');

  // Speaking outranks reflex & gaze immediately.
  const d3=alive.step(9.5,{speaking:true,hasManual:false,hasCloud:false,idlePatrol:true,perceptionEnabled:true});
  assert.equal(d3.layer,'speaking');

  // After face hold expires (>10 s) and nobody speaks, returns cleanly to patrol.
  const d4=alive.step(26,{speaking:false,hasManual:false,hasCloud:false,idlePatrol:true,perceptionEnabled:true});
  assert.equal(d4.layer,'patrol');

  // Turning off patrol & perception yields clean idle.
  const d5=alive.step(27,{speaking:false,hasManual:false,hasCloud:false,idlePatrol:false,perceptionEnabled:false});
  assert.equal(d5.layer,'idle');
});

test('ExpressionLayer smoothly tracks multi-stage neck transitions with eye-lead, single reflex fire and listening nod',()=>{
  const alive=new AliveEngine(0,()=>0.2);
  const layer=new ExpressionLayer(0,()=>0.5,{idlePatrol:true});
  const base=new Float32Array(ARKIT_COUNT),out=new Float32Array(ARKIT_COUNT);
  let head={pitch:0,yaw:0,roll:0},prev={pitch:0,yaw:0,roll:0},prevT=0,maxSpeed=0;
  const dt=1/60;
  const stepAt=(t,dir,speaking=false)=>{
    head=layer.apply(base,t,speaking,out,1,dir);
    const actualDt=Math.max(1e-3,t-prevT);
    const speed=Math.max(
      Math.abs(head.yaw-prev.yaw)/actualDt,
      Math.abs(head.pitch-prev.pitch)/actualDt,
      Math.abs(head.roll-prev.roll)/actualDt,
    );
    maxSpeed=Math.max(maxSpeed,speed);
    prev={...head};prevT=t;
    return head;
  };
  const run=(fromT,steps,speaking=false)=>{
    let peak={pitch:0,yaw:0,roll:0};
    for(let i=1;i<=steps;i++){
      const t=fromT+i*dt;
      const dir=alive.step(t,{speaking,hasManual:false,hasCloud:false,idlePatrol:true,perceptionEnabled:true});
      stepAt(t,dir,speaking);
      if(Math.abs(head.yaw)>Math.abs(peak.yaw))peak.yaw=head.yaw;
      if(Math.abs(head.pitch)>Math.abs(peak.pitch))peak.pitch=head.pitch;
      if(Math.abs(head.roll)>Math.abs(peak.roll))peak.roll=head.roll;
    }
    return peak;
  };

  // Stage 1: person_left -> smooth convergence to +yaw with eye-lead
  alive.simulate('person_left',0.1);
  run(0.1,90);
  assert.equal(layer.mode,'reflex','taking in who it is');
  assert.ok(head.yaw>0.32,'neck clearly tracks left person');

  // Stage 2: person_right -> smooth cross-field swing to -yaw without velocity spike
  alive.simulate('person_right',1.7);
  run(1.7,110);
  assert.ok(head.yaw<-0.32,'neck smoothly swings to right person');

  // Stage 3: a touch is answered exactly once, adding to the head pose without turning her away
  alive.simulate('touch_head',3.6);
  let plays=0;
  const before={...head};
  let lean=0;
  for(let i=1;i<=75;i++){
    const t=3.6+i*dt;
    const dir=alive.step(t,{speaking:false,hasManual:false,hasCloud:false,idlePatrol:true,perceptionEnabled:true});
    if(dir.cue.play)plays++;
    stepAt(t,dir,false);
    lean=Math.max(lean,Math.hypot(head.pitch-before.pitch,head.roll-before.roll));
  }
  assert.equal(plays,1,'one answer to one touch');
  assert.ok(lean>0.05,`the head visibly moves with it (${lean.toFixed(3)})`);
  assert.ok(head.yaw<-0.28,'and she keeps facing the person');

  // Stage 4: with the listener gone, speaking takes over and returns near center.
  alive.observe({kind:'vision',people:0,label:'',known:false,yaw:0,pitch:0},5);
  run(5.0,90,true);
  assert.equal(layer.mode,'speaking');
  assert.ok(Math.abs(head.yaw)<0.08,'speaking smoothly recenters neck');

  // Stage 5: without MaAI she nods only where the server heard the speaker pause, never at random
  alive.simulate('clear',6.6);
  alive.observe({kind:'hearing',speaking:true},6.7);
  const nods=[];
  for(let i=1;i<=420;i++){
    const t=6.7+i*dt;
    if(i===270)alive.observePause(t);
    const dir=alive.step(t,{speaking:false,hasManual:false,hasCloud:false,idlePatrol:true,perceptionEnabled:true});
    if(dir.triggerClip)nods.push([i,dir.triggerClip]);
    stepAt(t,dir,false);
  }
  assert.deepEqual(nods,[[270,'listen_nod']]);
  assert.ok(maxSpeed<=2.75,`all transitions stay servo-safe (maxSpeed=${maxSpeed.toFixed(2)} rad/s)`);
});

test('panel buttons always get an answer, even in quick succession, and touch levels may arrive as text',()=>{
  const parsed=parseRoomPerception('visualdata',{type:'touch',data:{level:'3',name:'脸颊'}});
  assert.deepEqual(parsed,{kind:'touch',level:3,part:'脸颊'});
  // The board sends V1 part numbers: 1 forehead, 2 nose, 3 cheek, 4 shoulder.
  assert.equal(parseRoomPerception('visualdata',{type:'touch',data:{level:1,id:2}}).part,'鼻子');

  const alive=new AliveEngine(0,()=>0.5),picks=[];
  for(const [event,at] of [['touch_head',1],['wave',1.4],['gas',1.8],['press',2.2]]){
    alive.simulate(event,at);
    for(let t=at;t<at+0.4;t+=1/60){
      const play=alive.step(t,{speaking:false,hasManual:false,hasCloud:false,idlePatrol:true,perceptionEnabled:true}).cue.play;
      if(play)picks.push(play.group);
    }
  }
  // Pressed hard right after being patted: annoyed rather than startled.
  assert.deepEqual(picks,['enjoy','soft_smile','curious','disgust']);
});

const settings={speaking:false,hasManual:false,hasCloud:false,idlePatrol:true,perceptionEnabled:true};
function live(state,wakes=1,fields={}){
  return {ready:true,state:'connected',speech_active:false,wakeword:{enabled:true,state,wakes},
    speech_output:{state:'idle'},...fields};
}

test('KWS prompts one silent wake gesture per new hit, with no initial, duplicate or reconnect replay',()=>{
  const alive=new AliveEngine(0,()=>0.5);
  const wake=live('WAKE_WAIT');
  alive.syncRealtime(wake,0);
  assert.equal(alive.step(0.1,settings).wakeAge,Infinity);
  alive.syncRealtime(live('SLEEP'),0.15);
  alive.syncRealtime(live('WAKE_WAIT',2),0.2);
  assert.equal(alive.step(0.2,settings).attention,'wake');
  alive.syncRealtime(live('WAKE_WAIT',2),0.3);
  assert.ok(alive.step(0.4,settings).wakeAge>0.19);
  alive.syncRealtime(live('WAKE_WAIT',2,{speech_active:true}),0.5);
  assert.equal(alive.step(0.51,settings).attention,'listen');
  alive.syncRealtime(null,0.55);
  assert.equal(alive.step(0.6,settings).attention,'settle');
  alive.syncRealtime(live('WAKE_WAIT',4),0.8);
  assert.equal(alive.step(0.85,settings).wakeAge,Infinity);
  assert.equal(alive.step(5.3,settings).layer,'patrol','lost snapshots cannot leave a permanent stare');
});

test('admission, playback, barge-in, followup and timeout share gaze but do not manufacture speech',()=>{
  const alive=new AliveEngine(0,()=>0.5);
  alive.simulate('person_right',0);
  const cycle=[
    [live('SLEEP',0),'rest'],
    [live('WAKE_WAIT'),'wake'],
    [live('WAKE_WAIT',1,{speech_active:true}),'listen'],
    [live('ACTIVE',1,{response_id:'r'}),'think'],
    [live('ACTIVE',1,{speech_output:{state:'active'}}),'think'],
    [live('ACTIVE',1,{speech_output:{playback_source:'speaker',playback_state:'started'}}),'answer'],
    [live('ACTIVE',1,{speech_output:{playback_source:'speaker',playback_state:'held'},speech_active:true}),'listen'],
    [live('ACTIVE',1,{speech_output:{playback_source:'speaker',playback_state:'resumed'}}),'answer'],
    [live('FOLLOWUP',1,{speech_output:{playback_source:'speaker',playback_state:'drained'}}),'followup'],
    [live('SLEEP'),'settle'],
  ];
  for(const [i,[row,state]] of cycle.entries()){
    alive.syncRealtime(row,i/2);
    const d=alive.step(i/2,settings);
    assert.equal(d.attention,state);
    assert.equal(d.layer,'social_gaze');
    assert.ok(d.gazeTarget.yaw<-0.3);
    assert.equal(d.triggerClip,null);
  }
  assert.equal(alive.step(6,settings).attention,'rest');
  assert.equal(alive.step(6,settings).facing,true,'the person is still there, even if she has looked away');
  assert.equal(alive.step(11,settings).layer,'patrol');
  alive.syncRealtime(live('ACTIVE',1,{speech_output:{playback_source:'browser_test',playback_state:'drained'}}),12);
  assert.equal(alive.step(12,settings).attention,'rest','browser draining does not open a followup window');
  alive.syncRealtime(live('SLEEP',1,{response_id:'typed'}),13);
  assert.equal(alive.step(13,settings).attention,'think','typed reply during mic sleep');
  alive.syncRealtime(live('WAKE_WAIT',2,{wakeword:{enabled:true,state:'WAKE_WAIT',wakes:2,deadline_remaining_ms:450}}),14);
  assert.equal(alive.step(14,settings).attention,'wake');
  assert.equal(alive.step(14.5,settings).attention,'settle');
  assert.equal(alive.step(15.1,settings).layer,'patrol');
});

test('a momentary lost face preserves direction, repeated empty packets cannot extend it',()=>{
  const alive=new AliveEngine(0,()=>0.1);
  const lost={kind:'vision',people:0,label:'',known:false,yaw:0,pitch:0};
  alive.simulate('person_left',1);
  alive.step(1,settings);
  alive.observe(lost,1.05);
  alive.observe(lost,1.45);
  assert.ok(alive.step(1.48,settings).gazeTarget.yaw>0.3);
  assert.equal(alive.snapshot(1.5,settings).faceInView,false);
  assert.equal(alive.step(1.65,settings).gazeTarget?.yaw??0,0,'gone: no more facing an empty spot');
  assert.equal(alive.step(4.5,settings).layer,'patrol');
  alive.observe({kind:'hearing',speaking:false},4.6);
  assert.equal(alive.step(4.6,settings).attention,'rest','no false listening when opening the panel');
  alive.observe({kind:'hearing',speaking:true},4.7);
  assert.equal(alive.step(4.75,settings).attention,'listen');
  assert.equal(alive.step(18,settings).layer,'patrol','missing voice stop eventually expires');
});

test('wake and dialogue handoffs away from patrol at 24/30/60/120 Hz stay bounded and preserve lip samples',()=>{
  for(const fps of [24,30,60,120]){
    const alive=new AliveEngine(0,()=>0.6),layer=new ExpressionLayer(0,()=>0.92,{idlePatrol:true});
    const base=new Float32Array(ARKIT_COUNT),out=base.slice();
    let prev={pitch:0,yaw:0,roll:0},peak=0,earlyEye=0,delta=0,angle=0;
    const play={...settings,speaking:true};
    for(let i=0;i<=10*fps;i++){
      const t=i/fps,speaking=t>=6&&t<8;
      if(i===3*fps)alive.syncRealtime(live('SLEEP',0),t);
      if(i===4*fps){
        alive.simulate('person_right',t);
        alive.syncRealtime(live('WAKE_WAIT'),t);
        angle=prev.yaw;
      }
      if(i===5*fps)alive.syncRealtime(live('ACTIVE',1,{speech_active:true}),t);
      if(i===6*fps)alive.syncRealtime(live('ACTIVE',1,{speech_output:{state:'active'}}),t);
      if(i===8*fps)alive.syncRealtime(live('FOLLOWUP'),t);
      const dir=alive.step(t,speaking?play:settings);
      base[ARKIT_INDEX.jawOpen]=speaking?(i%2?0:0.4):0;
      base[ARKIT_INDEX.mouthPucker]=speaking?0.32:0;
      const head=layer.apply(base,t,speaking,out,1,dir);
      for(const k of ['pitch','yaw','roll'])delta=Math.max(delta,Math.abs(head[k]-prev[k])*fps);
      prev=head;
      if(speaking){
        assert.equal(out[ARKIT_INDEX.jawOpen],base[ARKIT_INDEX.jawOpen]);
        assert.equal(out[ARKIT_INDEX.mouthPucker],base[ARKIT_INDEX.mouthPucker]);
      }
      if(t>4&&t<4.1)earlyEye=Math.max(earlyEye,out[ARKIT_INDEX.eyeLookInLeft]);
      if(t>=4&&t<4.5)peak=Math.max(peak,out[ARKIT_INDEX.browInnerUp]);
      if(t>5.8)assert.ok(head.yaw<-0.30,'facing the same person across speech and followup');
    }
    assert.ok(angle>0.17&&earlyEye>0.15&&peak>0.36,'eyes lead the turn with visible eyebrow lift');
    assert.ok(delta<1.26,'bounded yaw, pitch and roll per second '+delta);
    const after=layer.apply(base,70,false,out,1,alive.step(70,settings));
    assert.ok(Math.abs(after.yaw-prev.yaw)<0.061,'return from background tab');
  }
});

test('an interrupted idle yawn and a reflex cannot resume during the next utterance',()=>{
  const alive=new AliveEngine(0,()=>0.5),layer=new ExpressionLayer(0,()=>0.6,{idlePatrol:true});
  const base=new Float32Array(ARKIT_COUNT),out=base.slice();
  layer.trigger('yawn',0,1,'auto','patrol');
  layer.apply(base,0.55,false,out,1,alive.step(0.55,settings));
  assert.ok(out[ARKIT_INDEX.jawOpen]>0.8);
  alive.simulate('wake',0.6);
  for(let i=1;i<=20;i++){
    const t=0.6+i/60;
    layer.apply(base,t,false,out,1,alive.step(t,settings));
  }
  assert.ok(!layer.activeNames.includes('yawn'));
  assert.equal(out[ARKIT_INDEX.jawOpen],0);
  assert.ok(alive.snapshot(1,settings).simulated);
  alive.simulate('clear',1.2);
  alive.simulate('touch_head',1.25);
  alive.syncRealtime(live('ACTIVE',1,{speech_active:true}),1.4);
  assert.equal(alive.step(1.4,settings).attention,'listen');
  // Someone started talking before the touch was answered: a smile, not eyes shut in bliss.
  assert.equal(alive.step(1.52,settings).cue.play.group,'soft_smile');
  alive.syncRealtime(live('SLEEP'),1.6);
  assert.equal(alive.step(1.7,settings).cue.play,null);
  assert.equal(alive.step(5,{...settings,perceptionEnabled:false}).layer,'patrol');
  assert.equal(alive.step(5.2,{...settings,idlePatrol:false}).layer,'idle');
});

test('expired faces stay retired when woken later, and an ASR candidate alone cannot keep nodding',()=>{
  const alive=new AliveEngine(0,()=>0.2);
  alive.simulate('person_left',0);
  // The tab was in the background: what happened back then is dropped, not acted out late.
  assert.equal(alive.step(11,settings).layer,'patrol');
  assert.equal(alive.director.last.skip,'过期');
  alive.syncRealtime(live('WAKE_WAIT',1,{wakeword:{enabled:true,state:'WAKE_WAIT',candidate_speech:true}}),12);
  for(let i=0;i<180;i++){
    const d=alive.step(12+i/60,settings);
    assert.equal(d.gazeTarget.yaw,0);
    assert.equal(d.attention,'listen');
    assert.equal(d.triggerClip,null);
  }
});

test('a blink, a background pause, or a change to reduced motion cannot snap the head to center',()=>{
  const alive=new AliveEngine(0,()=>0.5),layer=new ExpressionLayer(0,()=>0.5,{idlePatrol:true});
  const base=new Float32Array(ARKIT_COUNT),out=base.slice();
  alive.simulate('person_left',0);
  let prev=0;
  for(let i=0;i<300;i++){
    const t=i/60;
    if(i===110)layer.trigger('blink',t,1,'cloud');
    const d=alive.step(t,{...settings,hasCloud:layer.hasCloudActive(t)});
    const head=layer.apply(base,t,false,out,1,{...d,reducedMotion:i>=160});
    if(i>=110&&i<160)assert.ok(head.yaw>0.33);
    assert.ok(Math.abs(head.yaw-prev)<0.021);
    prev=head.yaw;
  }
  assert.ok(prev>0.08&&prev<0.13);
});

test('stale receipts relax without inventing drained, truncating browser playback or losing a resumed speaker',()=>{
  const alive=new AliveEngine(0,()=>0.5);
  const output={state:'idle',playback_id:'one',playback_source:'browser_test',playback_state:'started',
    pcm_samples_published:240000,played_sample_count:0};
  const sample=(t,patch={})=>{
    const row=live('ACTIVE',1,{speech_output:{...output,...patch}});
    alive.syncRealtime(row,t);
    assert.equal(row.speech_output.playback_state,patch.playback_state??'started');
    return alive.step(t,settings).attention;
  };
  for(let t=0;t<=13;t++)assert.equal(sample(t),'answer');
  assert.equal(sample(13.1),'settle');
  for(let t=14;t<=18;t++)assert.equal(sample(t),'rest');
  const speaker={playback_id:'two',playback_source:'speaker',playback_state:'progress'};
  for(let t=19;t<=30;t++)assert.equal(sample(t,{...speaker,played_sample_count:t*2400}),'answer');
  for(let t=31;t<=35;t++)sample(t,{...speaker,played_sample_count:30*2400});
  assert.equal(sample(36,{...speaker,played_sample_count:30*2400}),'rest');
  assert.equal(sample(36.2,{...speaker,played_sample_count:31*2400}),'answer');
});

test('reopening a preview never replays a stale answer while waiting for new speech',()=>{
  const alive=new AliveEngine(0,()=>0.5);
  alive.syncRealtime(live('ACTIVE',1,{speech_output:{state:'idle',playback_source:'browser_test',
    playback_state:'started',playback_receipt_age_ms:90000,pcm_samples_published:249939,played_sample_count:0}}),0);
  assert.equal(alive.step(0,settings).attention,'rest');
});

test('vision keeps a subject through reordered people, explicit selection wins, and waves cannot steer',()=>{
  const alive=new AliveEngine(0,()=>0.5);
  const see=(t,...people)=>alive.observeRoom('visualllm',{type:'visualllm',observations:{people}},t);
  const a={subject_id:'a',position:{text:'偏左'}},b={subject_id:'b',position:{text:'偏右'}};
  see(0,a,b);
  assert.equal(alive.step(0,settings).idleMood,'curious');
  see(2,b,a);
  assert.equal(alive.step(2,settings).idleMood,'company');
  assert.equal(alive.step(2,settings).gazeTarget.yaw,0.25);
  alive.step(2.02,settings);
  see(2.1,{subject_id:'a',action:'站着'});
  assert.equal(alive.step(2.1,settings).gazeTarget.yaw,0.25,'a description without a bearing cannot recenter a tracked face');
  alive.observeRoom('visualdata',{type:'gesture',gesture:{name:'wave'}},2.2);
  const wave=alive.step(2.48,settings);
  assert.equal(wave.gazeTarget.yaw,0.25);
  assert.equal(wave.cue.play.group,'soft_smile');
  see(5,{...b,is_gaze_target:true},a);
  assert.equal(alive.step(5,settings).gazeTarget.yaw,-0.25);
  see(16,{...b,action:'挥手'});
  assert.equal(alive.step(16.3,settings).cue.play.group,'soft_smile');
  see(21,{...b,action:'挥手'});
  assert.equal(alive.step(21.3,settings).cue.play,null,'the same raised hand is one wave');
  see(22);
  assert.equal(alive.step(23,settings).layer,'patrol');
});

test('a simulated person never overwrites live tracking, manual center releases to the current target',()=>{
  const alive=new AliveEngine(0,()=>0.5),layer=new ExpressionLayer(0,()=>0.5,{idlePatrol:true});
  const base=new Float32Array(ARKIT_COUNT),out=base.slice();
  alive.observe({kind:'vision',people:1,label:'人',known:false,yaw:-0.33,pitch:0},0);
  for(let i=0;i<=480;i++){
    const t=i/60;
    if(i===120)layer.trigger('look_center',t);
    const dir=alive.step(t,{...settings,previewYaw:t<6.5?0.36:null,hasManual:layer.hasManualActive(t)});
    const head=layer.apply(base,t,false,out,1,dir);
    if(i===5){
      assert.ok(out[ARKIT_INDEX.eyeLookOutLeft]>0.2);
      assert.ok(Math.abs(head.yaw)<0.01);
    }
    if(i===118||i===388)assert.ok(head.yaw>0.30);
    if(i===225)assert.ok(Math.abs(head.yaw)<0.04);
    if(i===480)assert.ok(head.yaw<-0.28);
  }
  assert.equal(alive.step(12,settings).layer,'patrol','expired target not revived');
});

test('tiny movements only shift pupils, passing glance and touch preserve the mouth and head direction',()=>{
  const alive=new AliveEngine(0,()=>0.5),layer=new ExpressionLayer(0,()=>0.8);
  const base=new Float32Array(ARKIT_COUNT),out=base.slice();
  for(const [i,name] of ARKIT_NAMES.entries())if(/^(jaw|mouth)/.test(name))base[i]=(i%8)*0.08;
  let glance=false,touch=false,eyeShift=false;
  for(let i=0;i<360;i++){
    const t=i/60;
    if(i===175)alive.simulate('passer',t);
    if(i===210)alive.simulate('touch_head',t);
    const speaking=i>=60&&i<230;
    const d=alive.step(t,{...settings,previewYaw:t<1?0.048:0.34,speaking});
    const head=layer.apply(base,t,speaking,out,1,d);
    if(i<60){
      eyeShift||=out[ARKIT_INDEX.eyeLookOutLeft]>0.045;
      assert.ok(Math.abs(head.yaw)<0.03);
    }
    if(i>=150)assert.ok(head.yaw>0.28);
    if(i>=175&&i<210)glance||=out[ARKIT_INDEX.eyeLookInLeft]>0.2;
    if(i>=210&&i<300)touch||=out[ARKIT_INDEX.cheekSquintLeft]>0.12;
    // The corners may smile along; opening, closing and rounding stay the voice's.
    if(speaking)for(const [j,name] of ARKIT_NAMES.entries())
      if(/^(jaw|mouth(?!Smile|Frown|Dimple))/.test(name))assert.equal(out[j],base[j]);
    if(i>=230)assert.equal(d.cue.play,null,'answered once, not again when the voice ends');
  }
  assert.ok(glance&&touch&&eyeShift);
});

test('quietness alone does not imply fatigue, and a real wake overrides all idle previews',()=>{
  const alive=new AliveEngine(0,()=>0.2);
  assert.equal(alive.step(2,settings).idleMood,'calm');
  assert.equal(alive.step(36,settings).idleMood,'dreamy');
  assert.equal(alive.step(110,settings).idleMood,'calm');
  assert.notEqual(alive.step(120,settings).idleMood,'sleepy');
  assert.equal(alive.step(121,{...settings,energyPct:24}).idleMood,'sleepy');
  assert.equal(alive.step(122,{...settings,previewMood:'curious'}).idleMood,'curious');
  alive.syncRealtime(live('WAKE_WAIT',1),122.1);
  const d=alive.step(122.1,{...settings,previewMood:'sleepy',energyPct:18});
  assert.equal(d.attention,'wake');
  assert.equal(d.idleMood,null);
});

test('a sound at rest cannot supply a bearing, wake the brain or interrupt speech',()=>{
  const a=new AliveEngine(0,()=>0.5);
  a.syncRealtime(live('SLEEP',0),0);
  a.observeRoom('voice',{type:'vad.speech_start'},0.1);
  const d=a.step(0.15,settings);
  assert.equal(d.attention,'rest');
  assert.equal(d.idleMood,'curious');
  assert.equal(d.gazeTarget.yaw,0);
  assert.equal(a.step(1.5,settings).layer,'patrol');
  a.simulate('sound',1.6);
  assert.equal(a.step(1.7,{...settings,previewYaw:0.31}).gazeTarget.yaw,0.31);
  a.syncRealtime(live('WAKE_WAIT',1),1.8);
  assert.equal(a.step(1.85,settings).attention,'wake','old noise cannot become a new question');
  a.simulate('sound',1.9);
  assert.equal(a.step(2,{...settings,speaking:true}).attention,'answer');
});

test('ten simulated minutes of arrival, idle, speech, interruption and departure stay bounded',()=>{
  let seed=17;
  const random=()=>((seed=seed*16807%2147483647)/2147483647);
  const alive=new AliveEngine(0,random),layer=new ExpressionLayer(0,random,{idlePatrol:true});
  const base=new Float32Array(ARKIT_COUNT),out=base.slice();
  const moods=new Set(),attention=new Set();
  let previous=0;
  for(let i=0;i<36000;i++){
    const t=i/60,present=t>=80&&t<330;
    if(i%60===0&&present)alive.observe({kind:'vision',people:1,label:'访客',known:false,yaw:t<210?0.3:-0.32,pitch:0},t);
    if(t===155)alive.simulate('touch_head',t);
    if(t===215)alive.simulate('passer',t);
    if(i%60===0){
      const listen=t>=234&&t<246||t>=251&&t<255;
      alive.syncRealtime(live(t<230||t>=280?'SLEEP':t<234?'WAKE_WAIT':t<260?'ACTIVE':'FOLLOWUP',
        t<230?0:1,{speech_active:listen}),t);
    }
    const speaking=t>=246&&t<251||t>=255&&t<260;
    base[ARKIT_INDEX.jawOpen]=speaking?0.31:0;
    const d=alive.step(t,{...settings,speaking,energyPct:t>520?20:73});
    const head=layer.apply(base,t,speaking,out,1,d);
    attention.add(d.attention);
    if(d.idleMood)moods.add(d.idleMood);
    assert.ok(Math.abs(head.yaw-previous)<0.035&&Number.isFinite(head.pitch+head.roll));
    if(speaking)assert.equal(out[ARKIT_INDEX.jawOpen],base[ARKIT_INDEX.jawOpen]);
    if(t===251)assert.equal(d.attention,'listen');
    if(t===343)assert.equal(d.layer,'patrol');
    previous=head.yaw;
  }
  assert.deepEqual(moods,new Set(['calm','dreamy','curious','company','sleepy']));
  assert.deepEqual(attention,new Set(['rest','wake','listen','answer','followup','settle']));
});

function bc(a,t,patch={}){
  const ms=100000+Math.round(t*1000);
  a.observeBackchannel({type:'face_backchannel',robot_id:'a',room_id:'A',audio_end_ms:ms,
    p_bc:0.47,infer_ms:9,activity:true,candidate:true,...patch},'A','a',t,ms);
}

test('local activity only leads the 3D listener inside an open window and never authorizes nods',()=>{
  const a=new AliveEngine(0,()=>0.1);
  a.syncRealtime(live('SLEEP',0),0);
  bc(a,0.05);
  assert.equal(a.step(0.1,settings).attention,'rest');
  a.syncRealtime(live('WAKE_WAIT',1),0.2);
  assert.equal(a.step(0.3,settings).attention,'wake');
  bc(a,0.4);
  assert.equal(a.step(0.5,settings).attention,'listen');
  assert.equal(a.snapshot(0.5,settings).localAttention,true);
  assert.equal(a.snapshot(0.5,settings).userSpeaking,false);
  bc(a,1.4,{activity:false,candidate:false});
  assert.equal(a.step(2,settings).attention,'listen','no bounce before cloud confirmation');
  bc(a,2.1);
  assert.equal(a.step(2.11,settings).triggerClip,null);
  a.syncRealtime(live('ACTIVE',1,{response_id:'new-reply'}),2.2);
  assert.equal(a.step(2.21,settings).attention,'think');
  a.syncRealtime(live('FOLLOWUP',1,{wakeword:{state:'FOLLOWUP',enabled:true,deadline_remaining_ms:70}}),2.3);
  bc(a,2.35);
  assert.equal(a.step(2.5,settings).attention,'settle');
});

test('MaAI replaces the timer, de-duplicates candidates and alternates subtle gestures on the same story',()=>{
  const a=new AliveEngine(0,()=>0.1),layer=new ExpressionLayer(0,()=>0.5);
  const base=new Float32Array(ARKIT_COUNT),out=base.slice(),clips=[],uses=[];
  const pitches=[];
  for(let i=0;i<=18*60;i++){
    const t=i/60;
    if(i%60===0)a.syncRealtime(live('ACTIVE',1,{speech_active:true}),t);
    if(i%30===0)bc(a,t,{p_bc:0.12,candidate:false});
    if([7.4,9.6,12.6,16,17.8].includes(t)){
      bc(a,t,{audio_end_ms:100000+Math.round(t*1000)-1});
      bc(a,t);
    }
    const d=a.step(t,{...settings,previewYaw:0.31});
    if(d.triggerClip)clips.push([t,d.triggerClip]);
    const use=a.takeBackchannelUse();
    if(use)uses.push([(use.audio_end_ms-100000)/1000,use.used??use.skip,use.p]);
    const pose=layer.apply(base,t,false,out,1,d);
    if(t>=7.3&&t<=8.3)pitches.push(pose.pitch);
    if(t>2)assert.ok(pose.yaw>0.26);
    if(t>5)for(const [j,k] of ARKIT_NAMES.entries())if(/^(jaw|mouth(?!Smile|Dimple))/.test(k))assert.equal(out[j],0);
  }
  assert.deepEqual(clips,[[7.4,'listen_nod'],[12.6,'listen_brow'],[17.8,'listen_nod']]);
  // 16 秒那条和同一时刻的普通分数重号，按重复消息丢弃，不算一个时机。
  assert.deepEqual(uses,[[7.4,'nod',0.47],[9.6,'too_soon',0.47],[12.6,'brow',0.47],[17.8,'nod',0.47]],
    'the log says what became of every cue');
  assert.ok(Math.max(...pitches)-Math.min(...pitches)>0.035);
});

test('misaddressed, stale and invalid BC events cannot nod for her or silence the pause cue',()=>{
  for(const patch of [{room_id:'B'},{robot_id:'b'},{p_bc:NaN},{p_bc:1.5},{infer_ms:Infinity},
    {audio_end_ms:101400},{audio_end_ms:103200},{candidate:1}]){
    const a=new AliveEngine(0,()=>0.1);
    a.syncRealtime(live('ACTIVE',1,{speech_active:true}),0);
    a.step(0,settings);
    bc(a,2,patch);
    assert.equal(a.step(2.01,settings).triggerClip,null);
    a.observePause(2.3);
    assert.equal(a.step(2.31,settings).triggerClip,'listen_nod');
  }
  for(const maai of [true,false]){
    const a=new AliveEngine(0,()=>0.1);
    a.syncRealtime(live('ACTIVE',1,{speech_active:true}),0);
    a.step(0,settings);
    bc(a,1.91,{candidate:false});
    bc(a,1.92,{audio_end_ms:101900});
    // One source of nods at a time: while MaAI is scoring, the server's pause is ignored.
    a.observePause(1.99);
    assert.equal(a.step(2,{...settings,maai}).triggerClip,maai?null:'listen_nod');
    if(maai){
      assert.equal(a.step(3.2,settings).triggerClip,null,'and an old pause is never made up for');
      a.observePause(3.3);
      assert.equal(a.step(3.31,settings).triggerClip,'listen_nod','silence or a disconnected sidecar falls back');
    }
  }
});

test('MaAI never queues a missed gesture behind a command, reply, playback or interruption',()=>{
  const logged={manual:'manual',cloud:'cloud',answer:'speaking',pending:'not_listening',
    paused:'not_listening',lag:'late',stop:'not_listening'};
  for(const reason of ['manual','cloud','answer','pending','paused','lag','stop']){
    const a=new AliveEngine(0,()=>0.1);
    const row=live('ACTIVE',1,{speech_active:true});
    a.syncRealtime(row,0);
    a.step(0,settings);
    bc(a,1.6);
    if(reason==='pending')a.syncRealtime({...row,response_id:'reply'},1.61);
    if(reason==='paused')a.syncRealtime({...row,speech_output:{state:'idle',playback_state:'held'}},1.61);
    if(reason==='stop')a.syncRealtime({...row,speech_active:false},1.61);
    const d=a.step(reason==='lag'?2:1.62,{...settings,hasManual:reason==='manual',
      hasCloud:reason==='cloud',speaking:reason==='answer'});
    assert.equal(d.triggerClip,null,reason);
    assert.equal(a.takeBackchannelUse()?.skip,logged[reason],reason);
    a.syncRealtime(row,2.1);
    assert.equal(a.step(2.11,settings).triggerClip,null,reason);
  }
});

test('a cue that never reached the listener is still logged with the reason',()=>{
  const a=new AliveEngine(0,()=>0.1);
  a.syncRealtime(live('ACTIVE',1),0);
  a.step(0,settings);
  bc(a,1,{candidate:false});
  assert.equal(a.takeBackchannelUse(),null,'plain scores are not cues');
  bc(a,1.2);
  assert.deepEqual(a.takeBackchannelUse(),{audio_end_ms:101200,p:0.47,skip:'not_listening'});
  assert.equal(a.takeBackchannelUse(),null);
  a.observeBackchannel({type:'face_backchannel',robot_id:'a',room_id:'A',audio_end_ms:102000,p_bc:0.5,infer_ms:9,
    candidate:true},'A','a',2,102500);
  assert.equal(a.takeBackchannelUse().skip,'late');
});

test('the workbench says how the automatically started MaAI is doing until scores arrive',()=>{
  assert.equal(maaiText({state:'loading'}),'正在加载模型 · 按停顿点头');
  assert.match(maaiText({state:'retrying',reason:'x'}),/启动失败，会自动重试/);
  for(const none of [undefined,null,{state:'off'},{state:'unavailable'}])assert.match(maaiText(none),/没有自动启动/);
});

test('high-rate empty or frameless visualdata face tracks never wipe or twitch fresh visualllm presence',()=>{
  // 复现真实 roomv2 场景：visualllm 每秒报 1 次远距人形在场，visualdata 同时以 15 Hz 发空 tracks: [] 及偶尔无 frame 像素 bbox。
  const frameless=parseRoomPerception('visualdata',{
    type:'vision.perception',kind:'face',
    tracks:[{bbox:{x1:530,y1:110,x2:550,y2:135},area_ratio:0.000543}],
  });
  assert.equal(frameless?.kind,'vision');
  assert.equal(frameless?.hasDirection,false,'pixel bbox without frame dimensions cannot pretend to be dead-center');

  const framed=parseRoomPerception('visualdata',{
    type:'vision.perception',kind:'face',frame_size:[1280,720],
    tracks:[{bbox:{x1:200,y1:100,x2:360,y2:260}}],
  });
  assert.equal(framed?.hasDirection,true);
  assert.ok(framed&&framed.yaw>0.15,'pixel bbox with frame_size resolves to left yaw');

  const alive=new AliveEngine(0,()=>0.5);
  const p1={subject_id:'person_1',label:'一位朋友',known:false,position:{text:'在左边，离我比较远'}};
  const p2={subject_id:'person_2',label:'另一位朋友',known:false,position:{text:'在正前方，离我比较远'}};
  let arrivals=0;
  for(let step=0;step<=150;step++){
    const t=step/15;
    if(step%15===0){
      const people=step===60?[p2,p1]:[p1];
      alive.observeRoom('visualllm',{type:'visualllm',observations:{people}},t);
    }
    if(step===70||step===71){
      alive.observeRoom('visualdata',{
        type:'vision.perception',kind:'face',
        tracks:[{bbox:{x1:530,y1:110,x2:550,y2:135},area_ratio:0.000543}],
      },t+0.02);
    }else{
      alive.observeRoom('visualdata',{type:'vision.perception',kind:'face',tracks:[]},t+0.02);
    }
    const d=alive.step(t+0.03,settings);
    if(d.cue.play&&d.cue.play.moment==='stranger')arrivals++;
    assert.equal(d.facing,true,`presence must stay continuous at t=${t.toFixed(2)}s`);
    assert.equal(d.gazeTarget?.yaw,0.25,`empty/frameless face tracks must not snap yaw away from left at t=${t.toFixed(2)}s`);
  }
  assert.equal(arrivals,1,'a single continuous person must only trigger arrival once');

  // 当 visualllm 真正报没人时，正常在宽限期后回到待机巡视。
  alive.observeRoom('visualllm',{type:'visualllm',observations:{people:[]}},11);
  assert.equal(alive.step(11.7,settings).layer,'patrol');

  // 没有 visualllm 时，纯 visualdata 人脸轨道仍正常用 tracks: [] 判定离开。
  const faceOnly=new AliveEngine(0,()=>0.5);
  faceOnly.observeRoom('visualdata',{type:'vision.perception',kind:'face',tracks:[{x:0.2,y:0.4}]},1);
  assert.equal(faceOnly.step(1.05,settings).facing,true);
  faceOnly.observeRoom('visualdata',{type:'vision.perception',kind:'face',tracks:[]},1.1);
  assert.equal(faceOnly.step(1.75,settings).facing,false);
});
