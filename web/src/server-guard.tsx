// 服务存活守护：定时探测本机 /health；一旦项目停止或隧道断开，立即卸载整个页面（含 3D 画布与面板）并显示连接丢失。
import {useEffect,useState,type ReactNode} from 'react';
import {probeServerAlive} from './server-probe';

const FOREGROUND_POLL_MS=1500;
const BACKGROUND_POLL_MS=3000;
const CONFIRM_DELAY_MS=350;

export {probeServerAlive};

export function ServerGuard({children}:{children:ReactNode}){
  const [lost,setLost]=useState(false);

  useEffect(()=>{
    if(lost){
      document.title='连接已丢失';
      return;
    }
    let active=true;
    let checking=false;
    let timer=0;
    const controller=new AbortController();

    const nextInterval=()=>document.visibilityState==='hidden'?BACKGROUND_POLL_MS:FOREGROUND_POLL_MS;
    const schedule=(ms:number)=>{
      window.clearTimeout(timer);
      if(active)timer=window.setTimeout(()=>{void check();},ms);
    };

    const waitMs=(ms:number)=>new Promise<void>(resolve=>{
      const id=window.setTimeout(resolve,ms);
      controller.signal.addEventListener('abort',()=>{window.clearTimeout(id);resolve();},{once:true});
    });

    const check=async()=>{
      if(!active||checking)return;
      checking=true;
      try{
        const ok=await probeServerAlive(controller.signal);
        if(!active)return;
        if(ok){
          schedule(nextInterval());
          return;
        }
        // 首次失败后 350ms 复检一次，避免单次瞬时网络抖动误判；连续两次失败立即判定服务停止
        await waitMs(CONFIRM_DELAY_MS);
        if(!active)return;
        const confirmOk=await probeServerAlive(controller.signal);
        if(!active)return;
        if(!confirmOk){
          setLost(true);
          return;
        }
        schedule(nextInterval());
      }finally{
        checking=false;
      }
    };

    const triggerNow=()=>{
      if(!active)return;
      window.clearTimeout(timer);
      void check();
    };
    const onVisibility=()=>{if(document.visibilityState==='visible')triggerNow();};

    document.addEventListener('visibilitychange',onVisibility);
    window.addEventListener('offline',triggerNow);
    schedule(FOREGROUND_POLL_MS);

    return ()=>{
      active=false;
      window.clearTimeout(timer);
      controller.abort();
      document.removeEventListener('visibilitychange',onVisibility);
      window.removeEventListener('offline',triggerNow);
    };
  },[lost]);

  if(lost){
    return <main
      role="alert"
      style={{
        minHeight:'100dvh',
        width:'100vw',
        display:'flex',
        flexDirection:'column',
        alignItems:'center',
        justifyContent:'center',
        padding:'24px',
        background:'#0b0e14',
        color:'#e2e8f0',
        fontFamily:'system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
        textAlign:'center',
        boxSizing:'border-box',
      }}
    >
      <div style={{
        width:56,height:56,borderRadius:16,
        display:'grid',placeItems:'center',
        background:'rgba(239,68,68,0.12)',
        border:'1px solid rgba(239,68,68,0.28)',
        color:'#f87171',
        marginBottom:20,
      }} aria-hidden="true">
        <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M2 2l20 20"/>
          <path d="M8.5 16.5a5 5 0 0 1 7 0"/>
          <path d="M2 8.82a15 15 0 0 1 4.17-2.65"/>
          <path d="M10.66 5c4.01-.36 8.14.9 11.34 3.76"/>
          <path d="M16.85 11.25a10 10 0 0 1 2.22 1.68"/>
          <path d="M5 13a10 10 0 0 1 5.24-2.76"/>
          <line x1="12" y1="20" x2="12.01" y2="20"/>
        </svg>
      </div>
      <h1 style={{margin:'0 0 10px',fontSize:20,fontWeight:600,letterSpacing:'0.01em',color:'#f8fafc'}}>
        连接已丢失
      </h1>
      <p style={{margin:'0 0 22px',maxWidth:360,fontSize:14,lineHeight:1.6,color:'#94a3b8'}}>
        服务已停止或网络中断，当前页面已断开连接。
      </p>
      <button
        type="button"
        onClick={()=>window.location.reload()}
        style={{
          padding:'9px 20px',
          borderRadius:999,
          border:'1px solid rgba(148,163,184,0.28)',
          background:'rgba(30,41,59,0.75)',
          color:'#e2e8f0',
          fontSize:13,
          cursor:'pointer',
        }}
      >
        重新加载
      </button>
    </main>;
  }

  return <>{children}</>;
}
