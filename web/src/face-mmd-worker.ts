// A PMX expands into hundreds of thousands of objects. Parse off the playback/UI thread
// and transfer only the compact buffers needed for the current avatar.
import {Parser} from 'mmd-parser';
import {packPmx} from './face-mmd-data.ts';

self.onmessage=async({data}:{data:{model:File;enabled:Set<string>}})=>{
  try{
    const bytes=await data.model.arrayBuffer();
    const packed=packPmx(new Parser().parsePmx(bytes,true),data.enabled);
    const {position,normal,uv,skinIndex,skinWeight,indices,shapes}=packed;
    self.postMessage({packed},{transfer:[position,normal,uv,skinIndex,skinWeight,indices,
      ...shapes.flatMap(s=>[s.offsets,s.delta])].map(array=>array.buffer)});
  }catch(error){
    self.postMessage({error:error instanceof Error?error.message:String(error)});
  }
};
