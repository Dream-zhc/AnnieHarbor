// Vision V3（算法视觉）发给大脑的消息换成事实和时刻：谁在、多远、有没有正对着她、举着什么、脸上什么表情。
// 主程序开了 [vision.v3] 才有，原样转到网页。这些消息不带坐标，方位只有「左边的人」这种说法，
// 所以眼睛往哪看仍以嵌入式逐帧坐标为准。字段见 robot_vision_v3 的 docs/PROTOCOL_V3.md。
import type {MomentKind} from './face-director.ts';
import {type PerceptionFact,positionTextToAngles} from './face-perception.ts';

export type V3Reading={
  fact:PerceptionFact|null;
  moments:MomentKind[];
  /** 有人走过，往哪边走（1 是她自己的左边）。 */
  passer:-1|1|null;
  /** 面前的人嘴在动。 */
  talking:boolean;
  /** 对方盯着屏幕、书或手机做事；null 是这条消息没说。 */
  focused:boolean|null;
};
type Person={person_id?:unknown;name?:unknown;label?:unknown;identity_state?:unknown;distance_m?:unknown;facing_robot?:unknown;
  lip_speaking?:unknown;is_waving?:unknown;liveness_ok?:unknown};

const NEAR_M=2;       // 和 V3 的交互距离一致：更远的人看过来，不当成在看她
const RANGE_M=3.5;
const REARM_S=10;     // 举着的东西每帧都报，放下这么久再举才算又一次
const SAME_MOOD_S=40; // 同一种表情这么久内不重复回应
/** 九种表情里要回应的；`neutral`、`curious` 不用，`focused` 是别打扰。 */
const MOODS:Record<string,MomentKind>={sad:'sad',surprised:'amazed',confused:'confused',tired:'weary',annoyed:'upset'};

export class VisionV3{
  private subject='';
  private facing=false;
  private held=new Map<string,number>();
  private passedAt=-Infinity;
  private mood='';
  private moodAt=-Infinity;

  /** 不是这两种消息、或者格式不对，返回 null。 */
  read(message:unknown,now:number):V3Reading|null{
    const m=message as {type?:unknown;people?:unknown;gaze_target?:{target_person_id?:unknown}|null;events?:unknown;
      feedback?:{status?:unknown;emotion?:unknown;emotion_intensity?:unknown}|null}|null|undefined;
    const reading:V3Reading={fact:null,moments:[],passer:null,talking:false,focused:null};
    if(m?.type==='vision_feedback')return this.look(m.feedback,now,reading);
    if(m?.type!=='gaze_summary'||!Array.isArray(m.people))return null;
    const metres=(p:Person)=>typeof p.distance_m==='number'?p.distance_m:null;
    const people=(m.people as Person[]).filter(p=>p&&p.liveness_ok!==false&&(metres(p)??0)<=RANGE_M);
    const target=people.find(p=>p.person_id===m.gaze_target?.target_person_id)??people[0];
    if(!target){
      this.subject='';this.facing=false;
      reading.fact={kind:'vision',people:0,label:'',known:false,yaw:0,pitch:0,v3:{distance:null,facing:false,near:0}};
    }else{
      const id=String(target.person_id??''),label=typeof target.label==='string'?target.label:'';
      const name=target.identity_state==='identified'&&typeof target.name==='string'?target.name.slice(0,24):'';
      const facing=target.facing_robot===true,distance=metres(target),direction=/左|右|中间|面前/.test(label);
      // 刚来的由「有人来了」回应；本来就在、忽然看过来的，才算对上目光。
      if(facing&&!this.facing&&id===this.subject&&(distance??0)<=NEAR_M)reading.moments.push('look');
      this.subject=id;this.facing=facing;reading.talking=target.lip_speaking===true;
      reading.fact={kind:'vision',people:people.length,label:name||label||'面前的朋友',known:!!name,subject:id||undefined,
        ...(direction?positionTextToAngles(label):{yaw:0,pitch:0}),hasDirection:direction,wave:target.is_waving===true,
        v3:{distance,facing,near:people.length}};
    }
    for(const event of Array.isArray(m.events)?m.events:[]){
      const [kind,who,what='']=String(event).split(':');
      if(kind==='object_presented'&&who===this.subject){
        const again=now-(this.held.get(what)??-Infinity)<REARM_S;
        this.held.set(what,now);
        if(!again)reading.moments.push('object');
      }else if(kind==='person_passing'&&now-this.passedAt>2){
        this.passedAt=now;reading.passer=what==='moving_right'?-1:1;
      }
    }
    return reading;
  }

  private look(feedback:{status?:unknown;emotion?:unknown;emotion_intensity?:unknown}|null|undefined,now:number,reading:V3Reading){
    if(feedback?.status!=='ok')return null;
    const emotion=String(feedback.emotion??'neutral');
    reading.focused=emotion==='focused';
    const kind=emotion==='happy'?feedback.emotion_intensity==='strong'?'laugh':feedback.emotion_intensity==='moderate'?'smile':undefined:MOODS[emotion];
    // 约 15 秒看一次图，心情没变就不重复回应。
    if(kind&&(kind!==this.mood||now-this.moodAt>SAME_MOOD_S)){reading.moments.push(kind);this.moodAt=now;}
    this.mood=kind??'';
    return reading;
  }
}
