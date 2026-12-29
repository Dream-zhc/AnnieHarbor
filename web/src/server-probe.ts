// 服务存活探测：识别本机 /health（200 或 503 JSON 且含布尔 ready 字段）与停服/断连/隧道错误页。
export const DEFAULT_PROBE_TIMEOUT_MS=2200;

export async function probeServerAlive(
  signal:AbortSignal,
  fetchImpl:typeof fetch=globalThis.fetch,
  timeoutMs=DEFAULT_PROBE_TIMEOUT_MS,
):Promise<boolean>{
  const ctrl=new AbortController();
  const onParentAbort=()=>ctrl.abort();
  signal.addEventListener('abort',onParentAbort,{once:true});
  const timer=globalThis.setTimeout(()=>ctrl.abort(),timeoutMs);
  try{
    const res=await fetchImpl('/health',{cache:'no-store',credentials:'same-origin',signal:ctrl.signal});
    if(res.status!==200&&res.status!==503)return false;
    const ct=res.headers.get('content-type')??'';
    if(!ct.includes('application/json'))return false;
    const body=await res.json() as {ready?:unknown};
    return typeof body?.ready==='boolean';
  }catch{
    return false;
  }finally{
    globalThis.clearTimeout(timer);
    signal.removeEventListener('abort',onParentAbort);
  }
}
