// 几个动作模块共用的曲线。纯计算。

export const clamp=(value:number,low:number,high:number)=>Math.min(high,Math.max(low,value));
export const smooth=(x:number)=>{const t=clamp(x,0,1);return t*t*(3-2*t);};
/** 0→1→0：attack 秒升起，保持 hold 秒，release 秒落下。 */
export function envelope(t:number,attack:number,hold:number,release:number){
  if(t<0||t>attack+hold+release)return 0;
  if(t<attack)return smooth(t/attack);
  if(t<attack+hold)return 1;
  return 1-smooth((t-attack-hold)/release);
}

export type Axis={pos:number;vel:number};
/** 临界阻尼：慢慢到位，不过冲，换目标时速度连续。约 4.7/omega 秒走完 95%。 */
export function follow(axis:Axis,goal:number,omega:number,dt:number){
  const e=Math.exp(-omega*dt),d=axis.pos-goal,c=axis.vel+omega*d;
  axis.pos=goal+(d+c*dt)*e;axis.vel=(axis.vel-omega*c*dt)*e;
  return axis.pos;
}
