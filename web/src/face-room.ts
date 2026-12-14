// 表情预览只读订阅本机器人 Room 的三个频道：reb_sam（表情帧）、reb_voice（播放进度）、reb_main（她做的动作）。
// 握手和其它网页 Room 连接一样：WELCOME 核对房间和频道，SUBSCRIBE *，等 ACK；断了自动重连。

export type RoomState='connecting'|'open'|'closed';
export type RoomSubscription={close():void};

export function subscribeRoom(url:string,room:string,channel:string,
  onMessage:(message:Record<string,unknown>)=>void,onState:(state:RoomState)=>void):RoomSubscription{
  let socket:WebSocket|null=null,timer:number|null=null,closed=false,backoff=1000;
  const open=()=>{
    if(closed)return;
    onState('connecting');
    let stage:'welcome'|'ack'|'open'='welcome';
    const ws=new WebSocket(url);socket=ws;
    ws.onmessage=event=>{
      if(socket!==ws||typeof event.data!=='string')return;
      let message:Record<string,unknown>;
      try{message=JSON.parse(event.data) as Record<string,unknown>;}catch{return;}
      if(stage==='welcome'){
        if(message.type!=='WELCOME'||message.ok!==true||message.room!==room||message.robotId!==channel){ws.close();return;}
        stage='ack';ws.send(JSON.stringify({type:'SUBSCRIBE',data:{types:['*']}}));return;
      }
      if(stage==='ack'){
        const data=message.data as {what?:string}|undefined;
        if(message.type==='ACK'&&data?.what==='subscribed'){stage='open';backoff=1000;onState('open');}
        return;
      }
      onMessage(message);
    };
    ws.onclose=()=>{
      if(socket!==ws)return;
      socket=null;onState('closed');
      if(!closed)timer=window.setTimeout(open,backoff);
      backoff=Math.min(backoff*2,15000);
    };
  };
  open();
  return {close(){
    closed=true;
    if(timer!==null)window.clearTimeout(timer);
    const ws=socket;socket=null;ws?.close();
  }};
}
