// Only the selected PMX and its local diffuse textures are used. Neither PMX paths nor the
// folder name are URLs. The parser converts the geometry (including deltas) to right-handed axes.
import type {Pmx} from 'mmd-parser';

const localPath=(path:string)=>path.replaceAll('\\','/').replace(/^(?:\.\/)+/,'').normalize('NFC').toLowerCase();

export function findTexture(files:readonly File[],model:File,path:string){
  const relative=localPath(path);
  if(!/\.(?:png|jpe?g|webp)$/i.test(relative)||relative.startsWith('/')||relative.includes(':')||relative.split('/').includes('..')){
    throw Error('不支持的本地贴图路径：'+path);
  }
  const dir=localPath(model.webkitRelativePath||model.name).replace(/[^/]*$/,'');
  const matches=files.filter(file=>localPath(file.webkitRelativePath||file.name)===dir+relative);
  if(matches.length!==1)throw Error('请选包含模型和贴图的完整文件夹，找不到唯一的 '+path);
  return matches[0];
}

export type PmxData=ReturnType<typeof packPmx>;
type Shape={name:string;offsets:Uint32Array;delta:Float32Array};

export function packPmx(pmx:Pmx,enabled:ReadonlySet<string>){
  const {vertices,bones,faces}=pmx;
  const head=bones.findIndex(b=>b.name==='頭'),neck=bones.findIndex(b=>b.name==='首');
  if(head<0||neck<0||bones[head].position[1]<=bones[neck].position[1])throw Error('PMX 缺少标准头颈骨骼');
  const eyeL=bones.findIndex(b=>b.name==='左目'),eyeR=bones.findIndex(b=>b.name==='右目');
  // Collapse each descendant to its moving ancestor. Eyeballs keep their own joints for models
  // without gaze morphs. Hair, earrings and hat keep their authored weights without a second clock.
  const joints=bones.map((_,id)=>{
    for(let steps=0;id>=0&&steps<bones.length;steps++){
      if(id===eyeL)return 3;
      if(id===eyeR)return 4;
      if(id===head)return 2;
      if(id===neck)return 1;
      id=bones[id].parentIndex;
    }
    return 0;
  });
  // 形态名按 NFKC 比较：有的模型用半角片假名（ｳｨﾝｸ２右）或全角数字。
  const wanted=new Set([...enabled].map(name=>name.normalize('NFKC')));

  // Put just the animated vertices at the beginning of the position buffer. Some eye
  // highlights are stored after all the clothes, far from the face vertices on disk.
  const remap=new Int32Array(vertices.length).fill(-1);
  let next=0;
  const shapes:Shape[]=[];
  for(const morph of pmx.morphs){
    if(morph.type!==1||!wanted.has(morph.name.normalize('NFKC')))continue;
    const offsets=new Uint32Array(morph.elements.length),delta=new Float32Array(offsets.length*3);
    morph.elements.forEach(({index,position},i)=>{
      if(index<0||index>=vertices.length)throw Error('PMX 表情顶点越界');
      if(remap[index]<0)remap[index]=next++;
      offsets[i]=remap[index]*3;
      delta.set(position,i*3);
    });
    shapes.push({name:morph.name,offsets,delta});
  }
  if(!shapes.some(s=>s.name==='あ')||!shapes.some(s=>s.name==='まばたき'))throw Error('PMX 缺少「あ」或「まばたき」顶点表情');
  const animatedSize=next*3;
  const position=new Float32Array(vertices.length*3),normal=new Float32Array(vertices.length*3);
  const uv=new Float32Array(vertices.length*2);
  const skinIndex=new Uint8Array(vertices.length*4),skinWeight=new Float32Array(vertices.length*4);
  let minY=Infinity,maxY=-Infinity,minX=Infinity,maxX=-Infinity;
  vertices.forEach((v,i)=>{
    if(remap[i]<0)remap[i]=next++;
    const slot=remap[i];
    if(v.position[1]<minY)minY=v.position[1];
    if(v.position[1]>maxY)maxY=v.position[1];
    if(v.position[0]<minX)minX=v.position[0];
    if(v.position[0]>maxX)maxX=v.position[0];
    position.set(v.position,slot*3);normal.set(v.normal,slot*3);uv.set(v.uv,slot*2);
    v.skinIndices.forEach((id,k)=>{
      skinIndex[slot*4+k]=joints[id]??0;
      skinWeight[slot*4+k]=v.skinWeights[k];
    });
  });
  const indices=new Uint32Array(faces.length*3);
  faces.forEach((face,i)=>face.indices.forEach((id,k)=>{
    if(id<0||id>=vertices.length)throw Error('PMX 三角面顶点越界');
    indices[i*3+k]=remap[id];
  }));
  const materials=pmx.materials.map(m=>{
    if(m.textureIndex!==-1&&!pmx.textures[m.textureIndex])throw Error('PMX 材质引用了不存在的贴图');
    return {count:m.faceCount*3,diffuse:m.diffuse,doubleSided:Boolean(m.flag&1),
      texture:m.textureIndex===-1?null:pmx.textures[m.textureIndex]};
  });
  if(!materials.length||materials.reduce((n,m)=>n+m.count,0)!==indices.length)throw Error('PMX 材质与三角面数量不一致');
  return {position,normal,uv,skinIndex,skinWeight,indices,animatedSize,shapes,materials,
    head:bones[head].position,neck:bones[neck].position,
    eyes:eyeL>=0&&eyeR>=0?[bones[eyeL].position,bones[eyeR].position]:null,bounds:{minX,maxX,minY,maxY}};
}

/** Apply deltas to the bind pose, never to the previous frame. No dense morph textures. */
export function applyShapes(position:Float32Array,rest:Float32Array,shapes:readonly Shape[],levels:Float32Array){
  position.set(rest);
  for(let i=0;i<shapes.length;i++){
    const amount=levels[i];
    if(!amount)continue;
    const {delta,offsets}=shapes[i];
    for(let j=0;j<offsets.length;j++){
      const start=offsets[j];
      position[start]+=amount*delta[3*j];
      position[start+1]+=amount*delta[3*j+1];
      position[start+2]+=amount*delta[3*j+2];
    }
  }
}
