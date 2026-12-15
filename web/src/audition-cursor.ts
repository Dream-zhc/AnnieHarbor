// 同一页的试听和表情预览共享 AudioWorklet 已消费的位置。不增加 Room 回执，不影响音频线程。
type Progress={stream:string;state:string;held:boolean;playedMs:number;bufferMs:number};
type Meter=Pick<AnalyserNode,'getFloatTimeDomainData'>;
let latest:{room:string;key:string;at:number;played:number;buffer:number;playing:boolean;meter?:Meter}|null=null;

export function updateAudition(room:string,report:Progress|null,now:number,meter?:Meter){
  if(!report){
    if(latest?.room===room)latest=null;
    return;
  }
  latest={room,key:report.stream,at:now,played:report.playedMs*24,buffer:report.bufferMs*24,
    playing:!report.held&&report.state==='playing',meter};
}

// 只有同页正在消费的音频才可补口型。掉线、暂停、断粮都不能靠推算继续动嘴。
export function liveAudition(room:string|undefined,now:number){
  if(!latest||latest.room!==room||!latest.playing||!latest.meter||now-latest.at>250||
    (now-latest.at)*24>=latest.buffer)return null;
  return {key:latest.key,meter:latest.meter};
}

export class AuditionJaw{
  private pcm=new Float32Array(1024);
  private key='';
  private level=0;
  private lastGap=-Infinity;

  // 仅在 A2F 缺帧时读取扬声器输出。恢复时在 80ms 内交接，不重播已错过的帧。
  sample(key:string,meter:Meter,now:number,dt:number,modelJaw:number|null){
    if(this.key!==key){this.key=key;this.level=0;this.lastGap=-Infinity;}
    if(modelJaw!==null){
      const blend=Math.min(1,(now-this.lastGap)/80);
      return this.level*(1-blend)+modelJaw*blend;
    }
    meter.getFloatTimeDomainData(this.pcm);
    let power=0;
    for(const value of this.pcm)power+=value*value;
    const rms=Math.sqrt(power/this.pcm.length);
    const target=Math.min(0.56,1.48*Math.sqrt(Math.max(0,rms-0.005)));
    if(now-this.lastGap>120)this.level=0;
    this.lastGap=now;
    this.level+=(target-this.level)*(1-Math.exp(-dt/(target>this.level?0.021:0.042)));
    return this.level;
  }
}

export function auditionCursor(room:string|undefined,key:string,now:number){
  if(!latest||latest.room!==room||latest.key!==key)return null;
  // Interpolate only within audio already buffered. A network gap cannot advance the face.
  const advance=Math.min(latest.buffer,Math.max(0,now-latest.at)*24);
  return {samples:latest.played+advance,source:'browser_test',state:latest.playing?'playing':'held'};
}
