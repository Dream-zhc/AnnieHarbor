// 同一页的试听和表情预览共享 AudioWorklet 已消费的位置。不增加 Room 回执，不影响音频线程。
type Progress={stream:string;state:string;held:boolean;playedMs:number;bufferMs:number};
let latest:{room:string;key:string;at:number;played:number;buffer:number;playing:boolean}|null=null;

export function updateAudition(room:string,report:Progress|null,now:number){
  if(!report){
    if(latest?.room===room)latest=null;
    return;
  }
  latest={room,key:report.stream,at:now,played:report.playedMs*24,buffer:report.bufferMs*24,
    playing:!report.held&&report.state==='playing'};
}

export function auditionCursor(room:string|undefined,key:string,now:number){
  if(!latest||latest.room!==room||latest.key!==key)return null;
  // Interpolate only within audio already buffered. A network gap cannot advance the face.
  const advance=Math.min(latest.buffer,Math.max(0,now-latest.at)*24);
  return {samples:latest.played+advance,source:'browser_test',state:latest.playing?'playing':'held'};
}
