import {useEffect,useState} from 'react';

const ANNA=['anna.pmx','anna_二阶段.pmx'];
export type Avatar=File|string|null;
export type Selection={files:File[];model:Avatar;chosen?:boolean};
export const modelName=(model:Avatar)=>typeof model==='string'?model:model?.name??'';
export function modelLabel(model:Avatar){
  const name=modelName(model);
  return !name?'白模':/^anna(_二阶段)?\.pmx$/i.test(name)?(name.includes('二阶段')?'安娜 · 二阶段':'安娜'):name;
}

// No filesystem paths, model bytes or user-selected handles in browser storage.
export function useAnnaLibrary(){
  const [names,setNames]=useState<string[]|null>(null);
  useEffect(()=>{
    const controller=new AbortController();
    const timeout=window.setTimeout(()=>controller.abort(),2500);
    let active=true;
    fetch('/api/local-avatar/models',{signal:controller.signal}).then(r=>r.ok?r.json():[])
      .then(list=>{if(active)setNames(ANNA.filter(name=>Array.isArray(list)&&list.includes(name)));})
      .catch(()=>{if(active)setNames([]);}).finally(()=>window.clearTimeout(timeout));
    return ()=>{active=false;window.clearTimeout(timeout);controller.abort();};
  },[]);
  return names;
}

export async function localFile(path:string,signal:AbortSignal){
  const relative=path.replaceAll('\\','/');
  if(!ANNA.includes(relative)&&!/^textures\/[^/:]+\.png$/i.test(relative))throw Error('模型引用的贴图不在安娜目录内');
  const name=relative.split('/').at(-1)!;
  const response=await fetch('/api/local-avatar/asset/'+encodeURIComponent(name),{signal,mode:'same-origin'});
  if(!response.ok)throw Error('缺少本机模型资源 '+name);
  return new File([await response.blob()],name);
}
