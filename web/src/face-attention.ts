import type {Attention} from './face-perception.ts';

type Target={
  yaw:number;pitch:number;headYaw:number;headPitch:number;focus:Attention;
  watching:boolean;company:boolean;responding:boolean;coordinated:boolean;
};

// 一个注视目标。听说时只在对方脸上换焦，静坐时才允许短暂环顾；思考、换气由话轮层处理。
export class FaceAttention{
  private scan={x:0,y:0};
  private scanAt=0;
  private companyAt=Infinity;
  private away:{yaw:number;pitch:number}|null=null;
  private origin={yaw:0,pitch:0};
  private lastFocus='';
  private heldYaw=0;
  private heldPitch=0;
  private followAt=0;
  private previousYaw=0;
  private previousPitch=0;
  private following=false;
  get tracking(){return this.following;}

  reset(){
    this.following=false;
    this.away=null;
    this.companyAt=Infinity;
    this.lastFocus='';
  }

  step(now:number,random:()=>number,target:Target){
    let {yaw,pitch}=target;
    const {headYaw,headPitch,focus,watching,company,responding,coordinated}=target;
    const changed=focus!==this.lastFocus;
    this.lastFocus=focus;
    const moved=Math.hypot(yaw-this.origin.yaw,pitch-this.origin.pitch)>0.065;
    if(!company||responding||changed||moved){
      this.away=null;
      this.companyAt=Infinity;
    }
    if(company&&!responding){
      if(!Number.isFinite(this.companyAt)){
        this.origin={yaw,pitch};
        this.companyAt=now+4+random()*3;
      }else if(now>=this.companyAt){
        if(this.away){
          this.away=null;
          this.companyAt=now+4+random()*3;
        }else{
          const side=Math.abs(yaw)>0.12?-Math.sign(yaw):random()<0.5?-1:1;
          this.away=random()<0.35?{yaw:side*0.08,pitch:0.16}:{yaw:side*(0.20+0.10*random()),pitch:0.04};
          this.companyAt=now+1.8+random()*2;
        }
      }
    }
    if(this.away){yaw+=this.away.yaw;pitch+=this.away.pitch;}
    if(changed||!watching||this.away||responding){
      this.scan={x:0,y:0};
      this.scanAt=now+0.65;
    }else if(now>=this.scanAt){
      const pick=random();
      this.scan=pick<0.38?{x:0.045,y:0.015}:pick<0.76?{x:-0.045,y:0.015}:pick<0.92?{x:0,y:-0.09}:{x:0,y:0};
      this.scanAt=now+(focus==='answer'?1.6+random()*2.4:0.7+random()*1.6);
    }
    // 目光先落到目标。切换目标时头稍迟起步，连续小幅移动不重置等待。
    const jump=Math.abs(yaw-this.previousYaw)>0.15||coordinated&&Math.abs(pitch-this.previousPitch)>0.15;
    if(!this.following||jump&&now>=this.followAt){
      this.heldYaw=headYaw;
      this.heldPitch=headPitch;
      this.followAt=now+0.1;
    }
    this.following=true;
    this.previousYaw=yaw;
    this.previousPitch=pitch;
    const neckAim=Math.abs(yaw)<0.052?0:yaw*(coordinated?0.76:1);
    if(now>=this.followAt&&(neckAim===0||Math.abs(neckAim-this.heldYaw)>0.052)){
      this.heldYaw=neckAim;
    }
    // 小幅抬头、唤醒与反射保持原来的力度。大幅上下换目标时让眼睛先到。
    const pitchAim=pitch-Math.sign(pitch)*Math.max(0,Math.abs(pitch)-0.05)*0.24;
    const neckPitch=coordinated&&focus!=='wake'?(now<this.followAt?this.heldPitch:pitchAim):pitch;
    return {yaw,pitch,neckYaw:this.heldYaw,neckPitch,scan:this.scan};
  }
}
