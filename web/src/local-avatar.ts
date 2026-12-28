import {useEffect,useState} from 'react';

const HAKU='现代都市真实弱音拖鞋_1.pmx';
export type ModelCategory='realistic'|'anime'|'mmd'|'white';
export const MODEL_CATEGORY_LABELS:Record<ModelCategory,string>={
  realistic:'真人仿生 · 写实',
  anime:'二次元 · 3D / VRM',
  mmd:'MMD 角色',
  white:'基础白模',
};

// 带 ARKit 52 形态的模型（sidecars/ARKit模型/）：A2F 的 52 个通道直接驱动，咬字细节不丢。
const ARKIT_MODELS:Record<string,{label:string;credit:string;title:string;category:ModelCategory;tags?:string}>={
  'Sora05.glb':{label:'Sora 05 · 写实',credit:'Humanoit · Sora 05',category:'realistic',tags:'51 原生表情 · 写实校准',
    title:'本机导出，51 个原生表情，闭唇由预览层补偿。支持本机与私有局域网预览。'},
  'Lily-ARKit.glb':{label:'Lily · 表情试绑',credit:'Lily · 本机表情试绑',category:'realistic',tags:'51 表情 · 写实',
    title:'基于本机 Lily 导出模型补制的表情形态，保留原模型署名。支持本机与私有局域网预览。'},
  'Emma.glb':{label:'Emma · 写实全身',credit:'Microsoft Rocketbox / Avatar Studio · Emma',category:'realistic',tags:'52 表情 · 13 段全身动作',
    title:'Avatar Studio 写实角色（含 52 ARKit 表情与 13 段全身骨骼动作）'},
  'Mei.glb':{label:'Mei · 写实全身',credit:'Microsoft Rocketbox / Avatar Studio · Mei',category:'realistic',tags:'52 表情 · 13 段全身动作',
    title:'Avatar Studio 写实角色（含 52 ARKit 表情与 13 段全身骨骼动作）'},
  'Mia.glb':{label:'Mia · 写实全身',credit:'Microsoft Rocketbox / Avatar Studio · Mia',category:'realistic',tags:'52 表情 · 13 段全身动作',
    title:'Avatar Studio 写实角色（含 52 ARKit 表情与 13 段全身骨骼动作）'},
  'Sophia.glb':{label:'Sophia · 写实全身',credit:'Microsoft Rocketbox / Avatar Studio · Sophia',category:'realistic',tags:'52 表情 · 13 段全身动作',
    title:'Avatar Studio 写实角色（含 52 ARKit 表情与 13 段全身骨骼动作）'},
  'mpfb.glb':{label:'写实 · MPFB（CC0）',credit:'模型　TalkingHead 示例 · MPFB/MakeHuman（CC0）',category:'realistic',tags:'52 表情 · CC0',
    title:'met4citizen/TalkingHead avatars/mpfb.glb，CC0，可商用'},
  'avaturn.glb':{label:'Avaturn 写实（非商用）',credit:'模型　Avaturn · TalkingHead 示例（非商用）',category:'realistic',tags:'52 表情',
    title:'仅限非商业用途'},
  'brunette.glb':{label:'RPM 棕发（非商用）',credit:'模型　Ready Player Me · TalkingHead 示例（CC BY-NC 4.0）',category:'realistic',tags:'52 表情 · 轻量',
    title:'仅限非商业用途'},
  'PS_Female.vrm':{label:'VRoid · 完美同步（可商用）',credit:'模型　hinzka 52blendshapes-for-VRoid-face',category:'anime',tags:'52 表情 · 可商用',
    title:'作者说明：个人与商用均可，可再配布与改变，无需署名'},
  'Firefly.vrm':{label:'流萤 · 完美面捕（本机研究）',credit:'模型　流萤 52 面捕 · 神帝宇/阿卡阿卡啊卡卡卡 · 版权 miHoYo',category:'anime',tags:'52 表情 · 发丝物理',
    title:'模之屋配布：禁止商用、禁止二次配布；仅内网研究'},
  'Sherry.vrm':{label:'橘雪莉 · ARKit（本机研究）',credit:'模型　橘雪莉 · CK-迭代型',category:'anime',tags:'52 表情',
    title:'模之屋配布：禁止商用、禁止二次配布、禁止修改；仅内网研究'},
  'Ema.pmx':{label:'樱羽艾玛 · ARKit（本机研究）',credit:'模型　樱羽艾玛 · SisyPhe_0w0 / PMX 转换 桔橙_',category:'mmd',tags:'ARKit PMX',
    title:'模之屋配布：禁止商用、禁止二次配布；仅内网研究'},
};
// 保留既有工作台顺序（首位仍为 Firefly.vrm，确保原有工作台行为零变化）；新增 AvatarStudio 四款写实模型。
const LOCAL_MODELS=['Firefly.vrm','anna.pmx','anna_二阶段.pmx',HAKU,
  ...Object.keys(ARKIT_MODELS).filter(name=>name!=='Firefly.vrm'),'BlueMaid-Lite.glb'];
const STUDIO_DEFAULT_ORDER=['Sora05.glb','Lily-ARKit.glb','Emma.glb','Mei.glb','mpfb.glb','Firefly.vrm','BlueMaid-Lite.glb'];

export type Avatar=File|string|null;
export type Selection={files:File[];model:Avatar;chosen?:boolean};
export const modelName=(model:Avatar)=>typeof model==='string'?model:model?.name??'';
export const isGlbModel=(model:Avatar)=>/\.(glb|vrm)$/i.test(modelName(model));
export function modelCategory(model:Avatar):ModelCategory{
  const name=modelName(model);
  if(!name)return 'white';
  if(ARKIT_MODELS[name])return ARKIT_MODELS[name].category;
  if(name===HAKU)return 'realistic';
  if(/^bluemaid(-lite)?\.(glb|vrm)$/i.test(name))return 'anime';
  if(/\.pmx$/i.test(name))return 'mmd';
  if(/\.vrm$/i.test(name))return 'anime';
  return 'realistic';
}
export function isRealisticModel(model:Avatar):boolean{
  return modelCategory(model)==='realistic';
}
export function modelTags(model:Avatar):string{
  const name=modelName(model);
  if(!name)return '52 表情 · 轻量基准';
  if(ARKIT_MODELS[name]?.tags)return ARKIT_MODELS[name].tags!;
  if(/^bluemaid(-lite)?\.(glb|vrm)$/i.test(name))return '7 段全身动作 · VRM/GLB';
  if(name===HAKU)return '写实 MMD';
  if(/^anna(_二阶段)?\.pmx$/i.test(name))return 'MMD 表情';
  return '';
}
export function pickStudioDefaultModel(available:readonly string[]|null):string|null{
  if(!available?.length)return null;
  for(const preferred of STUDIO_DEFAULT_ORDER){
    if(available.includes(preferred))return preferred;
  }
  return available[0]??null;
}
export function modelLabel(model:Avatar){
  const name=modelName(model);
  if(!name)return '白模';
  if(/^anna(_二阶段)?\.pmx$/i.test(name))return name.includes('二阶段')?'安娜 · 二阶段':'安娜';
  if(/^bluemaid(-lite)?\.(glb|vrm)$/i.test(name))return '大肥鱼 · BlueMaid';
  if(name===HAKU)return '弱音 · 写实';
  return ARKIT_MODELS[name]?.label??name;
}
export function modelCredit(model:Avatar):{text:string;title?:string}|null{
  const name=modelName(model);
  if(/^anna(_二阶段)?\.pmx$/i.test(name))return {text:'模型　鸣潮 / 白泽'};
  if(name===HAKU)return {text:'模型　现代都市真实弱音 · 编辑 优秀O1O',title:'作者要求：请勿二次配布、请勿商用。只在本机或内网预览，不入库、不上传'};
  const arkit=ARKIT_MODELS[name];
  if(arkit)return {text:arkit.credit,title:arkit.title};
  if(/^bluemaid(-lite)?\.(glb|vrm)$/i.test(name)){
    return {
      text:'模型　大肥鱼 6.2 · BlueMaid（CC BY-NC-SA 4.0）',
      title:'原型「溟月」@上善无形 / 女仆设计 @ZipZipPipe / 3D 建模 BlueMaid（CC BY-NC-SA 4.0 非商业使用）',
    };
  }
  return null;
}

// No filesystem paths, model bytes or user-selected handles in browser storage.
export function useAnnaLibrary(){
  const [names,setNames]=useState<string[]|null>(null);
  useEffect(()=>{
    const controller=new AbortController();
    const timeout=window.setTimeout(()=>controller.abort(),4000);
    let active=true;
    fetch('/api/local-avatar/models',{signal:controller.signal}).then(r=>r.ok?r.json():[])
      .then(list=>{if(active)setNames(LOCAL_MODELS.filter(name=>Array.isArray(list)&&list.includes(name)));})
      .catch(()=>{if(active)setNames([]);}).finally(()=>window.clearTimeout(timeout));
    return ()=>{active=false;window.clearTimeout(timeout);controller.abort();};
  },[]);
  return names;
}

/** `model`: the local model whose textures/ (or spa/) folder holds `path`. */
async function localResource(path:string,signal:AbortSignal,model?:string){
  const relative=path.replaceAll('\\','/');
  const texture=/^(textures?|spa)\/([^/:]+\.(?:png|jpe?g))$/i.exec(relative);
  if(!LOCAL_MODELS.includes(relative)&&!texture)throw Error('模型引用的资源不在允许的本机模型目录内');
  const name=relative.split('/').at(-1)!;
  const query=texture&&model?'?'+new URLSearchParams({model,folder:texture[1]}):'';
  const response=await fetch('/api/local-avatar/asset/'+encodeURIComponent(name)+query,{signal,mode:'same-origin'});
  if(!response.ok)throw Error('缺少本机模型资源 '+name);
  return {response,name};
}

export async function localFile(path:string,signal:AbortSignal,model?:string){
  const {response,name}=await localResource(path,signal,model);
  return new File([await response.blob()],name);
}

// GLTFLoader 直接使用 ArrayBuffer。大模型在 Ego Lite 中经 Response.blob() 中转可能读取失败。
// 支持可选 onProgress 回调，在局域网读取 60 MB 写实模型时实时显示下载进度。
export async function readGlbBuffer(
  model:File|string,
  signal:AbortSignal,
  onProgress?:(loaded:number,total:number|null)=>void,
){
  signal.throwIfAborted();
  const source=typeof model==='string'?(await localResource(model,signal)).response:model;
  const limit=64*1024*1024;
  const tooLarge='请选择不超过 64 MiB 的 GLB / VRM 文件';
  const rawSize='size' in source?source.size:Number(source.headers.get('content-length'));
  const total=Number.isFinite(rawSize)&&rawSize>0?rawSize:null;
  if(total!==null&&total>limit)throw Error(tooLarge);

  if(onProgress&&!('size' in source)&&source.body&&typeof source.body.getReader==='function'){
    const reader=source.body.getReader();
    const chunks:Uint8Array[]=[];
    let loaded=0;
    onProgress(0,total);
    try{
      while(true){
        signal.throwIfAborted();
        const {done,value}=await reader.read();
        if(done)break;
        if(!value)continue;
        loaded+=value.byteLength;
        if(loaded>limit){
          await reader.cancel().catch(()=>{});
          throw Error(tooLarge);
        }
        chunks.push(value);
        onProgress(loaded,total);
      }
    }catch(error){
      await reader.cancel().catch(()=>{});
      throw error;
    }
    signal.throwIfAborted();
    const combined=new Uint8Array(loaded);
    let offset=0;
    for(const chunk of chunks){combined.set(chunk,offset);offset+=chunk.byteLength;}
    return combined.buffer;
  }

  if(onProgress)onProgress(0,total);
  const buffer=await source.arrayBuffer();
  signal.throwIfAborted();
  if(buffer.byteLength>limit)throw Error(tooLarge);
  if(onProgress)onProgress(buffer.byteLength,total??buffer.byteLength);
  return buffer;
}
