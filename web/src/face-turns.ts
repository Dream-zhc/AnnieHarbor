// 话轮动作：每一轮对话都有的空档和收尾。对方停下后先接住目光，再移开想，声音快到时看回来；
// 想久了每隔一两秒换个样子，不僵住；问完抬着眉等，没人接就慢慢放松。纯计算，时间由调用方给。
import {type Axis,follow} from './face-curves.ts';
import type {ArkitName} from './face-frames.ts';
import type {Attention} from './face-perception.ts';
import type {HeadPose} from './face-rig.ts';

const HOLD_LOOK_S=0.3;     // 先看着对方：我听到了
const LOOK_BACK_S=0.28;    // 声音能听见之前这么久看回来
const LONG_THINK_S=2;      // 超过这么久换成「思考」保持
const EXPECT_S=1.8;        // 问完抬着眉等这么久，再慢慢放松
const CALLED_S=2.2;        // 叫了她又没说话：这么久后歪头等着，「怎么了？」
const LAST_LOOK_S=4.5;     // 不用喊名字就能接话的时间快到了：再看对方一眼，还有事吗

const FACE=['browInnerUp','browOuterUp','browDown','eyeWide','eyeSquint','mouthPress','mouthSmile'] as const;
type Part=typeof FACE[number];
type Goal=Partial<Record<Part,number>>&{pitch?:number;yaw?:number;roll?:number};
/** 想事情的几种样子：看哪里（x 是这次选定的那一侧，y 往上为正）、脸和头跟着怎样。 */
const THINKING:readonly {weight:number;x:number;y:number;goal:Goal}[]=[
  {weight:0.45,x:0.44,y:0.30,goal:{browInnerUp:0.15,browOuterUp:0.09,mouthPress:0.08,pitch:-0.05,yaw:0.07,roll:0.045}},
  {weight:0.30,x:0.34,y:-0.42,goal:{browDown:0.17,browInnerUp:0.07,mouthPress:0.19,eyeSquint:0.09,pitch:0.07,yaw:0.05,roll:-0.04}},
  {weight:0.25,x:0.52,y:0.04,goal:{browInnerUp:0.09,mouthPress:0.13,eyeSquint:0.05,yaw:0.085,roll:0.07}},
];
/** 想久了中间瞥对方一眼：还在想，别走。 */
const CHECK_IN:Goal={browInnerUp:0.2,browOuterUp:0.13,mouthSmile:0.08,roll:0.02};
const EXPECTING:Goal={browInnerUp:0.3,browOuterUp:0.25,eyeWide:0.08,mouthSmile:0.15,pitch:-0.02,roll:0.085};

/** 这段回复是不是以问句收尾：说完她会等对方接话。 */
export const asksBack=(text:string)=>/[?？][\s”"』」）)~～]*$/.test(text)||
  /(吗|好不好|行不行|对不对|是不是|要不要|怎么样)[。~～…\s]*$/.test(text);

export type TurnInput={
  attention:Attention;
  /** 这个阶段持续了多久（秒），以及听对方说话的窗口还有多久关（没有窗口是 null）。 */
  age?:number;closingIn?:number|null;
  /** 她的声音还有多久能听见（秒），不知道就是 null。 */
  voiceIn:number|null;
  /** 刚说完的那一刻给一次：问句还是陈述。 */
  ending:'question'|'statement'|null;
  /** 别的动作正在用脸（按钮、云端动作、说话）。 */
  busy:boolean;
};
export type TurnCue={
  weights:Partial<Record<ArkitName,number>>;head:HeadPose;
  /** 视线偏开对方多少；null 是看着对方。 */
  look:{x:number;y:number}|null;
  /** 刚接过话头，可以轻轻点一下表示听到了。 */
  caught:boolean;
  state:'none'|'gap'|'thinking'|'expect';
};

export class TurnActs{
  private random:()=>number;
  private gapAt:number|null=null;
  private side=1;
  private pose=0;
  private look:{x:number;y:number}|null=null;
  private nextChange=0;
  private checked=false;
  private returned=false;
  private expectAt:number|null=null;
  private settledAt=-Infinity;
  private expectSide=1;
  private nudged=false;
  private value:Record<string,Axis>={};

  constructor(random:()=>number){this.random=random;}

  step(now:number,dt:number,input:TurnInput):TurnCue{
    let caught=false,state:TurnCue['state']='none',goal:Goal={},speed=6;
    if(input.ending)this.settledAt=now;
    if(input.ending==='question'){this.expectAt=now;this.expectSide=this.random()<0.6?1:-1;}
    const {attention,voiceIn,busy,closingIn=null,age:waited=0}=input;
    if(attention!=='wake'&&attention!=='followup')this.nudged=false;
    else if(!busy&&!this.nudged&&(attention==='wake'?waited>CALLED_S:closingIn!==null&&closingIn<LAST_LOOK_S&&closingIn>0.5)){
      this.nudged=true;this.expectAt=now;this.expectSide=this.random()<0.6?1:-1;
    }
    // 刚说完那一下，状态可能还停在「准备回答」：不当成又开始想。
    if(attention==='think'&&!busy&&now-this.settledAt>1){
      this.expectAt=null;
      if(this.gapAt===null){
        this.gapAt=now;this.look=null;this.checked=this.returned=false;this.nextChange=now+HOLD_LOOK_S;
        // 想事情时多半习惯看同一侧，不是左右各一半。
        this.side=this.random()<0.68?1:-1;
        caught=this.random()<0.4;
      }
      const age=now-this.gapAt;
      state=age>LONG_THINK_S?'thinking':'gap';
      if(voiceIn!==null&&voiceIn<=LOOK_BACK_S)this.returned=true;
      if(this.returned)this.look=null;
      else if(now>=this.nextChange)this.change(now,age);
      if(this.look){
        const pose=THINKING[this.pose],k=age>LONG_THINK_S?1.25:0.8;
        goal=scale(pose.goal,k,this.side);
      }else if(!this.returned&&age>LONG_THINK_S)goal=scale(CHECK_IN,1,this.side);
    }else{
      this.gapAt=null;this.look=null;
      if(this.expectAt!==null){
        const age=now-this.expectAt;
        // 对方一开口就换成倾听；被别的事接管也放下。
        if(busy||attention==='listen'||attention==='wake'&&!this.nudged||age>EXPECT_S+5)this.expectAt=null;
        else{
          state='expect';speed=age<EXPECT_S?9:3;
          goal=scale(EXPECTING,age<EXPECT_S?1:0.34*Math.exp(-(age-EXPECT_S)/3.5),this.expectSide);
        }
      }
    }
    if(this.returned||state==='none')speed=8;
    const weights:TurnCue['weights']={};
    for(const part of FACE){
      const v=this.follow(part,goal[part]??0,speed,dt);
      if(v<1e-3)continue;
      if(part==='browInnerUp')weights.browInnerUp=v;
      else{weights[(part+'Left') as ArkitName]=v;weights[(part+'Right') as ArkitName]=v*0.92;}
    }
    return {weights,look:this.look,caught,state,head:{pitch:this.follow('pitch',goal.pitch??0,speed*0.8,dt),
      yaw:this.follow('yaw',goal.yaw??0,speed*0.8,dt),roll:this.follow('roll',goal.roll??0,speed*0.8,dt)}};
  }

  private change(now:number,age:number){
    // 想久了中间瞥对方一眼，只停半秒多，下一次一定移开。
    if(age>LONG_THINK_S&&!this.checked&&this.random()<0.45){
      this.checked=true;this.look=null;this.nextChange=now+0.55+0.25*this.random();
      return;
    }
    this.checked=false;
    const others=THINKING.map((item,index)=>({...item,index})).filter(item=>!this.look||item.index!==this.pose);
    let at=this.random()*others.reduce((sum,item)=>sum+item.weight,0);
    const next=others.find(item=>(at-=item.weight)<=0)??others[0];
    if(age>LONG_THINK_S&&this.random()<0.35)this.side=-this.side;
    this.pose=next.index;
    this.look={x:next.x*this.side*(0.85+0.3*this.random()),y:next.y*(0.85+0.3*this.random())};
    this.nextChange=now+(age<LONG_THINK_S?1.5:1.2)+1.1*this.random();
  }

  private follow(name:string,goal:number,omega:number,dt:number){
    return follow(this.value[name]??={pos:0,vel:0},goal,omega,dt);
  }
}

const scale=(goal:Goal,k:number,side:number):Goal=>Object.fromEntries(Object.entries(goal).map(([name,value])=>
  [name,(value??0)*k*(name==='yaw'||name==='roll'?side:1)]));
