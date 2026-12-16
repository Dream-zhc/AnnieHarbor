import React,{Suspense,lazy} from 'react';
import {createRoot} from 'react-dom/client';
import "@fontsource-variable/orbitron";
import {Workbench} from './workbench';
import './styles.css';

const ServoMonitorPage=lazy(()=>import('./servo-monitor'));
const view=new URLSearchParams(window.location.search).get('view');

createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    {view==='servo-monitor'
      ?<Suspense fallback={<div role="status" style={{padding:24,color:'#94a3b8'}}>加载舵机与 3D 锚点监控…</div>}>
        <ServoMonitorPage/>
      </Suspense>
      :<Workbench/>}
  </React.StrictMode>
);
