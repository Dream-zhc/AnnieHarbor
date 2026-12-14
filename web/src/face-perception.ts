// 借鉴 HTurlet15/reachy_alive（Apache-2.0）的四层活人感架构：
// 感知（Room 视觉/听觉/触摸/靠近/气味） -> 共享状态（带 TTL 衰减） -> 优先级仲裁 -> 动作/注视目标。
// 感知层只向状态写入事实，不直接操作骨骼或舵机；说话、云端指令与手动按钮始终优先。

export type AliveLayer='manual'|'cloud'|'speaking'|'reflex'|'social_gaze'|'patrol'|'idle';
export type ReflexKind='touch'|'radar'|'gas'|'wave';
export type SimPerceptionEvent=
  |'person_left'|'person_center'|'person_right'|'wave'|'touch_head'|'radar_close'|'gas'|'user_speaking'|'clear';

export type PerceptionFact=
  |{kind:'vision';people:number;label:string;known:boolean;yaw:number;pitch:number;expression?:string;wave?:boolean}
  |{kind:'touch';level:number;part?:string}
  |{kind:'radar';close:boolean}
  |{kind:'gas';level:number}
  |{kind:'hearing';speaking:boolean};

export type ActiveReflex={
  kind:ReflexKind;
  label:string;
  clip:string;
  clipDispatched?:boolean;
  moodHint?:string;
  yaw:number;
  pitch:number;
  roll:number;
  startedAt:number;
  until:number;
};

export type PerceptionSnapshot={
  layer:AliveLayer;
  summary:string;
  visionLabel:string;
  hearingLabel:string;
  touchLabel:string;
  proximityLabel:string;
  energy:number;
  faceInView:boolean;
  userSpeaking:boolean;
  reflexLabel:string|null;
  nextSpontaneousIn:number|null;
};

export type AliveDirective={
  layer:AliveLayer;
  gazeTarget:{yaw:number;pitch:number;roll:number}|null;
  triggerClip:string|null;
  moodHint:string|null;
  energy:number;
  summary:string;
};

const FACE_HOLD_S=10.0;        // reachy_alive: hold social gaze for 10 s in silence
const FACE_SPEAK_HOLD_S=16.0;  // extended while user is speaking
const REFLEX_COOLDOWN_S=3.0;
const LISTEN_NOD_GAP_S=4.5;
const SPONTANEOUS_MIN_S=16.0;
const SPONTANEOUS_MAX_S=32.0;

const clamp=(v:number,min:number,max:number)=>Math.min(max,Math.max(min,v));

/** Parses Chinese position text (from room_monitor observations_v1) into rough neck yaw/pitch (rad). */
export function positionTextToAngles(text:string|undefined):{yaw:number;pitch:number}{
  if(!text)return {yaw:0,pitch:0};
  let yaw=0,pitch=0;
  // Robot's own left is +yaw, right is -yaw. Camera "画面左侧" is to the robot's right unless mirrored;
  // in Annie's room_monitor ("左侧/右边"), match intuitive viewer-facing left/right cues cleanly.
  if(/极左|最左/.test(text))yaw=0.38;
  else if(/偏左|左侧|左边/.test(text))yaw=0.25;
  else if(/极右|最右/.test(text))yaw=-0.38;
  else if(/偏右|右侧|右边/.test(text))yaw=-0.25;
  if(/偏上|上方|站着|较高/.test(text))pitch=-0.10;
  else if(/偏下|下方|蹲着|较低/.test(text))pitch=0.10;
  return {yaw,pitch};
}

/** Normalizes real Room visualdata / visualllm / main messages into PerceptionFact, or null. */
export function parseRoomPerception(channel:string,message:unknown):PerceptionFact|null{
  if(!message||typeof message!=='object')return null;
  const m=message as Record<string,unknown>;
  const type=String(m.type??'');

  // 1. visualllm observations v1
  if(type==='visualllm'){
    const obs=m.observations as Record<string,unknown>|undefined;
    const people=Array.isArray(obs?.people)?obs!.people as Record<string,unknown>[]:null;
    if(!people)return null;
    if(!people.length)return {kind:'vision',people:0,label:'',known:false,yaw:0,pitch:0};
    const target=people.find(p=>p&&p.is_gaze_target===true)??people[0];
    const pos=target?.position as {text?:unknown}|undefined;
    const angles=positionTextToAngles(typeof pos?.text==='string'?pos.text:undefined);
    const action=typeof target?.action==='string'?target.action:'';
    const known=target?.known===true;
    const label=String((known&&typeof target?.name==='string'&&target.name)||target?.label||'一位朋友').slice(0,24);
    return {
      kind:'vision',people:people.length,label,known,yaw:angles.yaw,pitch:angles.pitch,
      expression:typeof target?.expression==='string'?target.expression:undefined,
      wave:/挥手|招手|打招呼/.test(action),
    };
  }

  // 2. visualdata / main sensor packets (matching packages/annie-adapters normalize_room_event)
  if(type==='touch'||type==='pressure'||type==='gas'){
    const data=(m.data&&typeof m.data==='object'?m.data:{}) as Record<string,unknown>;
    const sensorType=String(data.sensor_type??m.sensor_type??'').toLowerCase();
    const isRadar=type==='pressure'&&(
      sensorType==='radar'||data.radar===true||m.radar===true||/雷达|靠近|too_close/.test(String(data.text??m.text??''))
    );
    if(isRadar)return {kind:'radar',close:true};
    const rawLevel=data.level??m.level;
    const parsedLevel=typeof rawLevel==='number'?rawLevel:typeof rawLevel==='string'&&rawLevel.trim()?Number(rawLevel):NaN;
    const level=Number.isFinite(parsedLevel)?parsedLevel:0;
    if(level<=0)return null;
    if(type==='gas')return {kind:'gas',level:1};
    const part=typeof data.name==='string'?data.name:typeof m.name==='string'?m.name:
      typeof data.id==='string'?data.id:undefined;
    return {kind:'touch',level:clamp(Math.round(level),1,5),part};
  }

  // 3. vision.perception / face / gesture on visualdata
  const subKind=type==='vision.perception'?String(m.kind??''):type;
  if(subKind==='gesture'){
    const g=(m.gesture&&typeof m.gesture==='object'?m.gesture:{}) as Record<string,unknown>;
    const name=String(g.name??g.gesture??'');
    const state=String(g.state??'');
    if(/wave|挥手|招手|hello/i.test(name)&&state!=='ended'){
      return {kind:'vision',people:1,label:'挥手的人',known:false,yaw:0,pitch:-0.04,wave:true};
    }
  }
  if(subKind==='face'){
    const tracks=Array.isArray(m.tracks)?m.tracks as Record<string,unknown>[]:
      (m.face&&typeof m.face==='object'?[m.face as Record<string,unknown>]:[]);
    if(!tracks.length)return {kind:'vision',people:0,label:'',known:false,yaw:0,pitch:0};
    const first=tracks[0];
    const cx=typeof first.x==='number'?first.x:typeof first.cx==='number'?first.cx:0.5;
    const cy=typeof first.y==='number'?first.y:typeof first.cy==='number'?first.cy:0.5;
    const yaw=clamp((0.5-cx)*0.68,-0.38,0.38);
    const pitch=clamp((cy-0.5)*0.34,-0.16,0.16);
    const name=typeof first.name==='string'&&first.name.trim()?first.name.trim():'面前的朋友';
    return {
      kind:'vision',people:tracks.length,label:name,known:name!=='unknown'&&name!=='面前的朋友',
      yaw,pitch,expression:typeof first.expression==='string'?first.expression:undefined,
    };
  }
  if(channel==='voice'&&(type==='vad.speech_start'||type==='asr.speech_started')){
    return {kind:'hearing',speaking:true};
  }
  if(channel==='voice'&&(type==='vad.speech_end'||type==='asr.speech_ended')){
    return {kind:'hearing',speaking:false};
  }
  return null;
}

/** Stateful reachy_alive-inspired perception state + priority decision arbiter. */
export class AliveEngine{
  private random:()=>number;
  private peopleCount=0;
  private faceLabel='';
  private faceKnown=false;
  private faceYaw=0;
  private facePitch=0;
  private faceSeenAt=-Infinity;
  private faceExpression:string|undefined=undefined;
  private userSpeaking=false;
  private speechStartAt=-Infinity;
  private lastSpeechAt=-Infinity;
  private lastListenNodAt=-Infinity;
  private lastTouchAt=-Infinity;
  private lastTouchPart='';
  private radarCloseAt=-Infinity;
  private lastGasAt=-Infinity;
  private lastReflexAt=-Infinity;
  private reflex:ActiveReflex|null=null;
  private lastInteractionAt=0;
  private energy=0.85;
  private nextSpontaneousAt:number;
  private lastStepAt:number;
  private lastLayer:AliveLayer='idle';
  private lastSummary='安静待机';

  constructor(nowSec=0,random=Math.random){
    this.random=random;
    this.lastStepAt=nowSec;
    this.lastInteractionAt=nowSec;
    this.nextSpontaneousAt=nowSec+SPONTANEOUS_MIN_S+random()*(SPONTANEOUS_MAX_S-SPONTANEOUS_MIN_S);
  }

  /** Perception -> State only (never triggers hardware directly). */
  observe(fact:PerceptionFact,nowSec:number){
    if(fact.kind==='vision'){
      this.peopleCount=fact.people;
      if(fact.people>0){
        this.faceLabel=fact.label;
        this.faceKnown=fact.known;
        this.faceYaw=clamp(fact.yaw,-0.4,0.4);
        this.facePitch=clamp(fact.pitch,-0.18,0.18);
        this.faceSeenAt=nowSec;
        this.faceExpression=fact.expression;
        this.lastInteractionAt=nowSec;
        this.energy=Math.min(1,this.energy+0.12);
        if(fact.wave&&nowSec-this.lastReflexAt>=REFLEX_COOLDOWN_S){
          this.setReflex({
            kind:'wave',label:'看到挥手打招呼',clip:'smile',moodHint:'warm',
            yaw:this.faceYaw,pitch:-0.05,roll:0.08,startedAt:nowSec,until:nowSec+2.0,
          });
        }
      }else{
        this.faceExpression=undefined;
      }
      return;
    }
    if(fact.kind==='hearing'){
      if(fact.speaking){
        if(!this.userSpeaking)this.speechStartAt=nowSec;
        this.userSpeaking=true;
        this.lastSpeechAt=nowSec;
        this.lastInteractionAt=nowSec;
        this.energy=Math.min(1,this.energy+0.15);
      }else{
        this.userSpeaking=false;
        this.lastSpeechAt=nowSec;
      }
      return;
    }
    if(fact.kind==='touch'){
      this.lastTouchAt=nowSec;
      this.lastTouchPart=fact.part||'头部';
      this.lastInteractionAt=nowSec;
      this.energy=1;
      if(nowSec-this.lastReflexAt>=REFLEX_COOLDOWN_S*0.6){
        const strong=fact.level>=4;
        this.setReflex({
          kind:'touch',label:strong?`用力碰了${this.lastTouchPart}`:`轻摸了${this.lastTouchPart}`,
          clip:strong?'surprise':'shy',moodHint:strong?'amazed':'shy',
          // Complement clip head pose without cancelling yaw or doubling pitch.
          yaw:strong?0:-0.06,pitch:strong?-0.04:0.04,roll:strong?0:0.14,
          startedAt:nowSec,until:nowSec+(strong?1.6:2.2),
        });
      }
      return;
    }
    if(fact.kind==='radar'&&fact.close){
      this.radarCloseAt=nowSec;
      this.lastInteractionAt=nowSec;
      this.energy=Math.min(1,this.energy+0.2);
      if(nowSec-this.lastReflexAt>=REFLEX_COOLDOWN_S){
        this.setReflex({
          kind:'radar',label:'有人凑近',clip:'double_blink',moodHint:'curious',
          yaw:0,pitch:-0.06,roll:0.06,startedAt:nowSec,until:nowSec+1.6,
        });
      }
      return;
    }
    if(fact.kind==='gas'){
      this.lastGasAt=nowSec;
      this.lastInteractionAt=nowSec;
      if(nowSec-this.lastReflexAt>=REFLEX_COOLDOWN_S){
        this.setReflex({
          kind:'gas',label:'闻到气味',clip:'sniff',moodHint:'curious',
          yaw:0,pitch:-0.03,roll:-0.06,startedAt:nowSec,until:nowSec+1.8,
        });
      }
    }
  }

  /** Workbench simulation helper to exercise all senses without physical hardware. */
  simulate(event:SimPerceptionEvent,nowSec:number){
    if(event==='clear'){
      this.peopleCount=0;this.faceLabel='';this.faceKnown=false;this.faceSeenAt=-Infinity;
      this.userSpeaking=false;this.reflex=null;this.lastTouchAt=-Infinity;this.radarCloseAt=-Infinity;
      this.lastGasAt=-Infinity;this.lastReflexAt=-Infinity;
      return;
    }
    // Manual demo/test clicks bypass hardware sensor debounce so rapid clicks always respond.
    this.lastReflexAt=-Infinity;
    if(event==='person_left')this.observe({kind:'vision',people:1,label:'左侧的朋友',known:false,yaw:0.38,pitch:-0.02},nowSec);
    else if(event==='person_center')this.observe({kind:'vision',people:1,label:'面前的朋友',known:true,yaw:0,pitch:0},nowSec);
    else if(event==='person_right')this.observe({kind:'vision',people:1,label:'右侧的朋友',known:false,yaw:-0.38,pitch:-0.02},nowSec);
    else if(event==='wave')this.observe({kind:'vision',people:1,label:'挥手的朋友',known:false,yaw:0.06,pitch:-0.03,wave:true},nowSec);
    else if(event==='touch_head')this.observe({kind:'touch',level:2,part:'头顶'},nowSec);
    else if(event==='radar_close')this.observe({kind:'radar',close:true},nowSec);
    else if(event==='gas')this.observe({kind:'gas',level:1},nowSec);
    else if(event==='user_speaking')this.observe({kind:'hearing',speaking:!this.userSpeaking},nowSec);
  }

  /** Priority decision tick: manual > cloud > speaking > reflex > social_gaze > patrol > idle. */
  step(nowSec:number,options:{
    speaking:boolean;
    hasManual:boolean;
    hasCloud:boolean;
    idlePatrol:boolean;
    perceptionEnabled:boolean;
  }):AliveDirective{
    const dt=Math.max(0,Math.min(0.25,nowSec-this.lastStepAt));
    this.lastStepAt=nowSec;
    if(options.speaking||options.hasCloud||options.hasManual){
      this.lastInteractionAt=nowSec;
      this.energy=Math.min(1,this.energy+dt*0.18);
    }else if(nowSec-this.lastInteractionAt>25){
      this.energy=Math.max(0.3,this.energy-dt*0.008);
    }
    if(this.reflex&&nowSec>this.reflex.until)this.reflex=null;

    // 1..3: Manual / Cloud / Speaking always outrank perception & idle.
    if(options.hasManual){
      return this.emit('manual',null,null,null,'手动指令接管');
    }
    if(options.hasCloud){
      return this.emit('cloud',null,null,null,'云端动作接管');
    }
    if(options.speaking){
      this.nextSpontaneousAt=nowSec+SPONTANEOUS_MIN_S+this.random()*(SPONTANEOUS_MAX_S-SPONTANEOUS_MIN_S);
      return this.emit('speaking',null,null,null,'说话同步驱动');
    }

    // 4. Perception reflex (touch / wave / radar / gas) — dispatch clip exactly once.
    if(options.perceptionEnabled&&this.reflex){
      const r=this.reflex;
      const fireClip=!r.clipDispatched;
      if(fireClip)r.clipDispatched=true;
      return this.emit(
        'reflex',
        {yaw:r.yaw,pitch:r.pitch,roll:r.roll},
        fireClip?r.clip:null,
        r.moodHint??null,
        `反射：${r.label}`,
      );
    }

    // 5. Social gaze & attentive listening (reachy_alive face hold + listening micro-nod)
    if(options.perceptionEnabled){
      const hold=this.userSpeaking?FACE_SPEAK_HOLD_S:FACE_HOLD_S;
      const faceFresh=this.peopleCount>0&&nowSec-this.faceSeenAt<=hold;
      const listening=this.userSpeaking||(nowSec-this.lastSpeechAt<=2.0);
      if(listening||faceFresh){
        let nod:string|null=null;
        if(this.userSpeaking&&nowSec-this.speechStartAt>1.8&&nowSec-this.lastListenNodAt>LISTEN_NOD_GAP_S){
          if(this.random()<0.65){
            nod='nod';
            this.lastListenNodAt=nowSec;
          }
        }
        const yaw=faceFresh?this.faceYaw:0;
        const pitch=faceFresh?this.facePitch:-0.02;
        const roll=listening?0.06:(faceFresh?this.faceYaw*0.18:0);
        const targetText=listening?(faceFresh?`倾听并注视 ${this.faceLabel}`:'认真倾听中'):`注视 ${this.faceLabel}`;
        return this.emit('social_gaze',{yaw,pitch,roll},nod,listening?'curious':null,targetText);
      }
    }

    // 6. Idle alive patrol + organic spontaneous micro-behaviors (IdleManager)
    if(options.idlePatrol){
      let clip:string|null=null;
      if(nowSec>=this.nextSpontaneousAt){
        const pool=this.energy<0.48
          ?['yawn','double_blink','tilt_left','glance_up']
          :['tilt_left','tilt_right','double_blink','glance_left','glance_right','brow_flash'];
        clip=pool[Math.floor(this.random()*pool.length)]??'double_blink';
        this.nextSpontaneousAt=nowSec+SPONTANEOUS_MIN_S+this.random()*(SPONTANEOUS_MAX_S-SPONTANEOUS_MIN_S);
      }
      return this.emit('patrol',null,clip,null,clip?`待机自发动作 · ${clip}`:'待机活人感巡视');
    }

    return this.emit('idle',null,null,null,'安静待机');
  }

  snapshot(nowSec:number,options:{idlePatrol:boolean;perceptionEnabled:boolean}):PerceptionSnapshot{
    const faceFresh=this.peopleCount>0&&nowSec-this.faceSeenAt<=FACE_HOLD_S;
    const visionLabel=!options.perceptionEnabled?'已关闭':faceFresh
      ?`${this.faceLabel}（${this.peopleCount}人）`:'未见人';
    const hearingLabel=!options.perceptionEnabled?'已关闭':this.userSpeaking?'正在听你说话':'安静';
    const touchLabel=!options.perceptionEnabled?'已关闭':(nowSec-this.lastTouchAt<8?`刚碰过${this.lastTouchPart}`:'无触碰');
    const proximityLabel=!options.perceptionEnabled?'已关闭':
      nowSec-this.radarCloseAt<8?'有人凑近':nowSec-this.lastGasAt<8?'检测到气味':'正常';
    const nextIn=options.idlePatrol&&this.lastLayer==='patrol'
      ?Math.max(0,Math.round(this.nextSpontaneousAt-nowSec)):null;
    return {
      layer:this.lastLayer,summary:this.lastSummary,
      visionLabel,hearingLabel,touchLabel,proximityLabel,
      energy:Math.round(this.energy*100),
      faceInView:faceFresh,userSpeaking:this.userSpeaking,
      reflexLabel:this.reflex&&nowSec<=this.reflex.until?this.reflex.label:null,
      nextSpontaneousIn:nextIn,
    };
  }

  private setReflex(reflex:ActiveReflex){
    this.reflex=reflex;
    this.lastReflexAt=reflex.startedAt;
  }

  private emit(
    layer:AliveLayer,
    gazeTarget:{yaw:number;pitch:number;roll:number}|null,
    triggerClip:string|null,
    moodHint:string|null,
    summary:string,
  ):AliveDirective{
    this.lastLayer=layer;
    this.lastSummary=summary;
    return {layer,gazeTarget,triggerClip,moodHint,energy:this.energy,summary};
  }
}
