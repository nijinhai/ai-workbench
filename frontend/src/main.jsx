import React,{useState,useEffect,useCallback,useRef} from 'react';
import {createRoot} from 'react-dom/client';
import './style.css';

const API=import.meta.env.VITE_API_URL||(import.meta.env.DEV?'http://127.0.0.1:8000/api/v1':'/api/v1');
let bootstrap=null;
async function request(path,body){
  if(path!=='/session'){
    if(!bootstrap)bootstrap=request('/session').catch(e=>{bootstrap=null;throw e});
    await bootstrap;
  }
  const res=await fetch(API+path,{credentials:'include',...(body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})});
  const data=await res.json();
  if(!res.ok) throw Error(typeof data.detail==='string'?data.detail:data.error||'请求失败');
  return data;
}
const paths={
 overview:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
 tasks:'M5 4h14v17H5z M8 8h8 M8 12h8 M8 16h5',
 audit:'M12 2l9 4v6c0 5-4 8-9 10-5-2-9-5-9-10V6z M8 12l3 3 5-6',
 sources:'M4 6c0-4 16-4 16 0v12c0 4-16 4-16 0z M4 6c0 4 16 4 16 0 M4 12c0 4 16 4 16 0',
 pulse:'M2 12h5l3-8 4 16 3-8h5',
 check:'M5 12l4 4L19 6', refresh:'M20 7v5h-5 M4 17v-5h5 M5 9a8 8 0 0114-3l1 6 M19 15a8 8 0 01-14 3l-1-6',
 arrow:'M9 5l7 7-7 7', box:'M3 7l9-5 9 5v10l-9 5-9-5z M3 7l9 5 9-5 M12 12v10',
 clock:'M12 2a10 10 0 100 20 10 10 0 000-20 M12 6v6l4 3',
 alert:'M12 3L2 21h20z M12 9v5 M12 17v1',
 chart:'M4 20V4 M4 20h17 M8 16v-5 M13 16V7 M18 16V9'
};
function Icon({name,size=20}){return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={paths[name]||paths.box}/></svg>}
const nav=[['overview','数据总览'],['tasks','任务管理'],['audit','巡检与恢复']];
const kinds={missing:'任务缺失',collection_failed:'采集失败',analysis_failed:'分析失败',stalled:'执行未结束',duplicate:'重复执行',evidence:'证据不一致',snapshot:'快照差异',evidence_history:'历史证据异常',execution_history:'历史执行失败',duplicate_active:'活跃并发执行',completed_without_result:'已执行无有效结果',delivery_overdue:'交付逾期'};
const states={completed:'已执行',running:'执行中',queued:'排队中',analysis_failed:'分析失败',collection_failed:'采集失败',missing:'未执行',failed:'执行失败',timed_out:'执行超时'};
const pct=x=>x==null?'—':(100*x).toFixed(2)+'%';
const modeLabel=mode=>({seed_mock:'Seed Mock',mock:'Mock',live:'Live'})[mode]||mode||'—';
const yesNo=value=>value==null?'—':value?'是':'否';
function App(){
 const [page,setPage]=useState('overview'),[opts,setOpts]=useState({assets:[],connectors:[],dates:[]}),[filter,setFilter]=useState({brand:'',asset:'',platform:'',date:''});
 const [overview,setOverview]=useState(null),[tasks,setTasks]=useState([]),[findings,setFindings]=useState([]),[detail,setDetail]=useState(null),[notice,setNotice]=useState(''),[busy,setBusy]=useState(false),[kind,setKind]=useState(''),[search,setSearch]=useState(''),[stage,setStage]=useState('all'),[auditView,setAuditView]=useState('pending'),[auditScope,setAuditScope]=useState(false),[demo,setDemo]=useState({}),[auditStatus,setAuditStatus]=useState({}),[guide,setGuide]=useState(false);
 const query=new URLSearchParams(Object.entries(filter).filter(([,v])=>v)).toString();
 const taskQuery=query+(stage==='all'?'':'&stage='+stage);
 const [auditReports,setAuditReports]=useState([]),[reportId,setReportId]=useState(''),[auditing,setAuditing]=useState(false);
 const auditLock=useRef(false);
 const detailKey=useRef(null);
 const refreshId=useRef(0);
 const refresh=useCallback(async()=>{
   const id=++refreshId.current;
   if(!bootstrap)bootstrap=request('/session').catch(e=>{bootstrap=null;throw e});
   await bootstrap;
   const [o,v,t,f,d,status]=await Promise.all([request('/options'),request('/overview?'+query),request('/tasks?'+taskQuery),request('/findings?'+(auditScope?query+'&':'')+'category='+auditView),request('/session'),request('/audit/status')]);
   const reports=page==='audit'?await request('/audit/reports'):null;
   if(id===refreshId.current){if(reports)setAuditReports(reports);setOpts(o);setOverview(v);setTasks(t);setFindings(f);setDemo(d);setAuditStatus(status);}
 },[query,taskQuery,auditScope,auditView,page]);
 useEffect(()=>{refresh().catch(e=>setNotice('无法连接后端：'+e.message));const timer=setInterval(()=>refresh().catch(()=>{}),10000);return()=>clearInterval(timer)},[refresh]);
 useEffect(()=>{if(!notice)return;const t=setTimeout(()=>setNotice(''),6000);return()=>clearTimeout(t)},[notice]);
 async function action(fn){setBusy(true);try{await fn();await refresh()}catch(e){setNotice(e.message)}finally{setBusy(false)}}
 async function load(){const r=await request('/import',{});setNotice(r.status==='loaded'?'测试数据已导入并保存':'测试数据已存在，未重复导入')}
 async function resetDemo(){if(!window.confirm('恢复当前会话的初始种子数据？新增执行和分析记录将被清除。'))return;await action(async()=>{await request('/session/reset',{});closeTask();setPage('overview');setStage('all');setFilter({brand:'',asset:'',platform:'',date:''});setNotice('已恢复初始数据，自动化已关闭')})}
 async function configure(values){const previous=demo;setDemo(d=>({...d,...values,...(values.mode?{analysis_mode:values.mode}:{})}));await action(async()=>{try{setDemo(await request('/session/config',values))}catch(e){setDemo(previous);throw e}})}
 async function audit(){
   if(auditLock.current)return;
   auditLock.current=true;setAuditing(true);
   try{
     const r=await request('/audit',{});
     setReportId(r.id);setAuditView('pending');setKind('');
   }finally{
     try{setAuditReports(await request('/audit/reports'))}finally{auditLock.current=false;setAuditing(false)}
   }
 }
 async function refreshTask(key){const data=await request('/task?key='+encodeURIComponent(key));if(detailKey.current===key)setDetail(data)}
 async function openTask(key){detailKey.current=key;try{await refreshTask(key)}catch(e){setNotice(e.message)}}
 function closeTask(){detailKey.current=null;setDetail(null)}
 useEffect(()=>{if(!detail)return;const key=detail.task.task_key;const timer=setInterval(()=>refreshTask(key).catch(()=>{}),3000);return()=>clearInterval(timer)},[detail?.task.task_key]);
 async function job(type,key,capture){
   const r=await request('/'+type,{task_key:key,capture_id:capture||null});setNotice('后台任务已提交');
   let j=r;for(let i=0;i<120&&['queued','running'].includes(j.state);i++){await new Promise(a=>setTimeout(a,700));j=await request('/jobs/'+r.id);if(detailKey.current===key)await refreshTask(key)}
   setNotice(j.state==='completed'?'后台任务已完成':('任务状态：'+j.state+(j.error?' · '+j.error:'')));
   if(detailKey.current===key)await refreshTask(key);
 }
 const setF=(k,v)=>setFilter(f=>({...f,[k]:v,...(k==='brand'?{asset:''}:{})}));
 const brands=opts.assets.filter(a=>a.asset_type==='brand');
 const platforms=opts.connectors.map(c=>c.platform);
 const selected=nav.find(n=>n[0]===page)?.[1];
 return <div className="app">
  <aside className="sidebar">
   <div className="brand"><div className="logo"><Icon name="pulse" size={25}/></div><div><strong>观测台</strong><small>AI OBSERVATORY</small></div></div>
   <div className="navlabel">工作空间</div>
   <nav>{nav.map(([id,label])=><button key={id} className={page===id?'active':''} onClick={()=>{setPage(id);setSearch('');setKind('');setStage('all');setAuditScope(false)}}><Icon name={id}/>{label}</button>)}</nav>
   <div className="sidebottom"><div className="sidecard"><span className="dot"/> 本地工作空间<small>SQLite · 离线数据回放</small></div></div>
  </aside>
  <main>
   <header><div className="crumb">工作空间 <span>/</span> <b>{selected}</b></div><div className="demo-controls"><span className="mode"><span className="dot"/> 演示环境</span><select aria-label="分析模式" value={demo.analysis_mode||'mock'} disabled={busy} onChange={e=>configure({mode:e.target.value})}><option value="live">Live</option><option value="mock">Mock</option></select><span className="subtle">Live 剩余 {demo.live_remaining??'—'}</span><button className="btn" disabled={busy} onClick={resetDemo}>恢复初始数据</button><button className="link" onClick={()=>setGuide(v=>!v)}>体验指引</button></div></header>
   <section className="content">{guide&&<div className="panel guide"><div className="panelhead"><h2>推荐体验路径</h2><button className="link" onClick={()=>setGuide(false)}>关闭</button></div><ol><li>查看生产链路并筛选监测资产、平台及业务日期。</li><li>打开待分析或校验失败的任务，使用 Live 发起分析。</li><li>进入巡检，运行独立检查，再选择异常进行单条或批量恢复。</li><li>查看恢复结果与指标变化。需要重复体验时恢复初始数据。</li></ol><button className="btn" disabled={busy} onClick={()=>action(load)}>加载测试数据</button></div>}
    <div className="heading"><div><div className="eyebrow">AI DATA WORKBENCH</div><h1>{selected}</h1><p>{({overview:'观察品牌在 AI 回答中的表现，追踪数据交付质量。',tasks:'查看业务任务、原始回答与分析证据的完整链路。',audit:'核对任务完整性、证据质量与历史报表。',sources:'查看离线采集渠道与工作台的数据接入方式。'})[page]}</p></div>
    <div className="actions">{page==='sources'&&<button className="btn primary" disabled={busy} onClick={()=>action(load)}>加载测试数据</button>}{page==='audit'&&<button className="btn primary" disabled={busy||auditing} onClick={()=>action(audit)}>{auditing?'巡检中…':'运行巡检'}</button>}</div></div>
    {(page==='overview'||page==='tasks')&&<div className="filters">
      <span className="filterlabel">筛选条件</span>
      <select aria-label="品牌" value={filter.brand} onChange={e=>setF('brand',e.target.value)}><option value="">全部品牌</option>{brands.map(a=><option key={a.asset_id} value={a.asset_id}>{a.asset_name}</option>)}</select>
      <select aria-label="资产" value={filter.asset} onChange={e=>setF('asset',e.target.value)}><option value="">全部资产</option>{opts.assets.filter(a=>!filter.brand||a.brand_id===filter.brand).map(a=><option key={a.asset_id} value={a.asset_id}>{a.asset_name}</option>)}</select>
      <select aria-label="平台" value={filter.platform} onChange={e=>setF('platform',e.target.value)}><option value="">全部平台</option>{platforms.map(p=><option key={p}>{p}</option>)}</select>
      <select aria-label="日期" value={filter.date} onChange={e=>setF('date',e.target.value)}><option value="">全部日期</option>{opts.dates.map(d=><option key={d}>{d}</option>)}</select>
      <button className="reset" onClick={()=>setFilter({brand:'',asset:'',platform:'',date:''})}>重置</button>
    </div>}
    {page==='overview'&&<Overview data={overview}
       goAudit={()=>{setAuditScope(true);setAuditView('pending');setKind('');setPage('audit')}}
       goTask={(nextStage='all',extra={})=>{setFilter(f=>({...f,...extra}));setStage(nextStage);setSearch('');setPage('tasks')}}/>}
    {page==='tasks'&&<div className="panel"><div className="panelhead"><h2>业务任务 <em>{tasks.filter(t=>(t.task_key+t.question).toLowerCase().includes(search.toLowerCase())).length}</em></h2><div className="actions"><select aria-label="任务状态" value={stage} onChange={e=>setStage(e.target.value)}>{Object.entries(stageLabels).map(([id,label])=><option value={id} key={id}>{label}</option>)}</select><input placeholder="搜索业务键或提问" value={search} onChange={e=>setSearch(e.target.value)}/></div></div><TaskTable tasks={tasks.filter(t=>(t.task_key+t.question).toLowerCase().includes(search.toLowerCase()))} open={openTask}/></div>}
    {page==='audit'&&<><AuditReport reports={auditReports} selected={reportId} select={setReportId} running={auditing}/><div className="panel audit-overview">
      <div className="panelhead"><h2>巡检状态</h2><small>最近巡检 {auditStatus.last_run_at?formatTime(auditStatus.last_run_at):'尚未运行'} · 全部任务</small></div>
      <div className="audit-overview-row"><div><span>当前待处理任务异常</span><strong>{auditStatus.pending_tasks??'—'}</strong></div><div><span>恢复中任务</span><strong>{auditStatus.recovering_tasks??'—'}</strong></div><div><span>报表差异</span><strong>{auditStatus.report_differences??'—'}</strong></div></div>
      <div className="automation-controls"><label><input type="checkbox" checked={!!demo.auto_audit} disabled={busy} onChange={e=>configure({auto_audit:e.target.checked})}/> 自动巡检</label><label><input type="checkbox" checked={!!demo.auto_compensate} disabled={busy} onChange={e=>configure({auto_compensate:e.target.checked})}/> 自动补偿</label><button className="btn" disabled={busy} onClick={()=>action(async()=>{const r=await request('/audit/compensate',{});setNotice('已提交 '+r.queued.length+' 个恢复任务')})}>批量恢复可处理异常</button></div>
    </div><div className="panel"><div className="panelhead"><h2>异常与恢复记录 <em>{findings.length}</em></h2><div className="actions">{auditScope&&<button className="btn" onClick={()=>setAuditScope(false)}>清除首页筛选</button>}<select value={kind} onChange={e=>setKind(e.target.value)}><option value="">全部异常类型</option>{Object.entries(kinds).map(([k,v])=><option value={k} key={k}>{v}</option>)}</select></div></div>
      <div className="tabs">{[['pending','待处理异常'],['recovery','恢复记录'],['history','历史异常'],['reports','报表核对']].map(([id,label])=><button key={id} className={auditView===id?'selected':''} onClick={()=>{setAuditView(id);setKind('')}}>{label}</button>)}</div>
      {!findings.length&&<div className="empty">当前范围暂无记录</div>}
      <div className="scroll"><table><thead><tr><th>异常类型</th><th>关联对象 / 发现时间</th><th>发现情况</th><th>处理状态 / 恢复结果</th><th>操作</th></tr></thead><tbody>{findings.filter(f=>!kind||f.kind===kind).map((f,i)=><tr key={f.id||i}><td>{kinds[f.kind]||f.kind}</td><td><span className="mono">{f.target_key}</span>{f.discovered_at&&<small>{formatTime(f.discovered_at)}</small>}</td><td>{f.detail}</td><td>{resolutionLabel(f)}{f.recovery_kind&&<small>{f.recovery_kind==='recover'?'补采并分析':'执行分析'}</small>}{f.resolved_at&&<small>{formatTime(f.resolved_at)}</small>}{f.job_error&&<small>{f.job_error}</small>}{f.correction&&<small>原报表 {f.correction.original?.completed??"—"} → 修正 {f.correction.completed}；提及率 {pct(f.correction.original?.mention_rate)} → {pct(f.correction.mention_rate)}</small>}</td><td>{f.target_type==='task'?<><button className="link" onClick={()=>openTask(f.target_key)}>查看任务</button>{auditView==='pending'&&f.can_recover&&f.id&&f.resolution!=='queued'&&<button className="link" disabled={busy} onClick={()=>action(async()=>{const r=await request('/audit/recover',{finding_id:f.id});setNotice(r.queued.length?'已提交恢复任务':'当前无需恢复')})}>{f.recovery_kind==='recover'?'补采':'重新分析'}</button>}</>:<button className="link" disabled={busy||f.resolution==='corrected'} onClick={()=>action(async()=>{await request('/correct-snapshot',{group_key:f.target_key});setNotice('已保存修正快照')})}>{f.resolution==='corrected'?'已修正':'重新计算'}</button>}</td></tr>)}</tbody></table></div>
    </div></>}
    <footer>观测台 · AI 数据采集与分析工作台 <span>离线模拟数据</span></footer>
   </section>
  </main>
  {notice&&<div className="toast">{notice}</div>}
  {detail&&<TaskDetail key={detail.task.task_key} detail={detail} busy={busy} close={closeTask} runJob={(type,capture)=>action(()=>job(type,detail.task.task_key,capture))}/>}

 </div>
}
function AuditReport({reports,selected,select,running}){
 const report=reports.find(r=>r.id===selected)||reports[0];
 return <section className="panel audit-report">
   <div className="panelhead"><h2>巡检执行报告</h2>{reports.length>0&&<select aria-label="历史巡检报告" value={report?.id||''} onChange={e=>select(e.target.value)}>{reports.map(r=><option key={r.id} value={r.id}>{formatTime(r.started_at)} · {r.trigger==='auto'?'自动':'手动'} · {r.status==='completed'?'完成':'失败'}</option>)}</select>}</div>
   {running?<p role="status">正在执行巡检，等待检查结果…</p>:!report?<p className="muted">尚无巡检报告，点击运行巡检开始检查。</p>:<>
    <div className="report-summary" role="status">
      <b className={report.status==='failed'?'report-failed':'report-ok'}>{report.status==='failed'?'巡检执行失败':'巡检完成'}</b>
      <span>{report.status==='failed'?report.error:report.new_count?'新增 '+report.new_count+' 条异常':'巡检完成，未发现新增异常。'}</span>
      {report.status==='completed'&&<span>仍待处理 {report.pending_count} 条 / {report.pending_task_count} 个任务 · 本次确认解决 {report.resolved_count} 条 · 报表差异 {report.report_difference_count} 条</span>}
    </div>
    <p className="muted report-meta">{report.trigger==='auto'?'自动':'手动'} · {formatTime(report.started_at)} 至 {formatTime(report.finished_at)} · {report.duration_ms} ms · {report.scope} · {report.task_count} 个任务 · 发现 {report.finding_count} 条记录 / {report.finding_task_count} 个任务</p>
    <div className="report-stages">{report.stages.map(s=><div key={s.key}><b>{s.label}</b><small>{s.status==='completed'?'检查完成 · '+s.finding_count+' 条': '未完成检查'}</small></div>)}</div>
    <details className="report-details"><summary>报告详情 · {report.id}</summary>{report.findings.length?<ul>{report.findings.map((f,i)=><li key={i}><span className="mono">{f.target_key}</span> · {kinds[f.kind]||f.kind} · {f.detail}{f.is_new?' · 新增':''}</li>)}</ul>:<p>无异常明细</p>}</details>
   </>}
 </section>
}
function TaskTable({tasks,open}){return <div className="scroll"><table><thead><tr><th>监测资产 / 业务键</th><th>平台</th><th>业务日期</th><th>执行状态</th><th>有效结果</th><th></th></tr></thead><tbody>{tasks.map(t=><tr key={t.task_key}><td><b>{t.asset_name}</b><small className="mono">{t.task_key}</small></td><td>{t.platform}</td><td>{t.business_date}</td><td><span className="badge">{states[t.status]||t.status}</span><small>{t.attempts} 次尝试 {t.error||''}</small></td><td><span className={'badge '+(t.effective?'good':'warn')}>{t.effective?'有效':'待修复'}</span></td><td><button className="link" onClick={()=>open(t.task_key)}>详情 ›</button></td></tr>)}</tbody></table>{!tasks.length&&<div className="empty">暂无任务，请加载测试数据或调整筛选条件。</div>}</div>}
function formatTime(value){return value?new Date(value).toLocaleString('zh-CN',{hour12:false}):'—'}
const stageLabels={all:'全部任务',collected:'已采集',uncollected:'未采集',analyzed:'已分析',unanalyzed:'待分析',invalid_result:'已分析但无有效结果',effective:'有效完成',ineffective:'未有效完成'};
function resolutionLabel(f){
 return ({recovered:'已恢复',corrected:'已修正',queued:'恢复中',failed:'恢复失败',pending:'待处理',manual:'需要人工处理',historical:'历史异常 / 无需处理'})[f.resolution]||'未处理';
}
function ProductionChain({data:d,goTask,goAudit}){
 const nodes=[['任务计划',d.expected,'应有任务','all'],['数据采集',d.collected,'已采集任务','collected'],['AI 分析',d.analyzed,'已分析任务','analyzed'],['有效结果',d.completed,'有效完成','effective']];
 const gaps=[['uncollected','未采集'],['unanalyzed','待分析'],['invalid_result','无有效结果']];
 return <section className="panel production"><div className="panelhead"><h2>数据生产链路</h2><span className="subtle">{d.dates.length?d.dates[0]+(d.dates.length>1?' 至 '+d.dates.at(-1):''):'暂无日期'}</span></div>
  <div className="production-scroll"><div className="production-grid">
   {nodes.map(([name,count,label,stage],i)=><React.Fragment key={stage}>
    <button className={'production-node '+(stage==='effective'?'effective-node':'')} onClick={()=>goTask(stage)}><span>{name}</span><strong>{count}</strong><small>{label}</small></button>
    {i<gaps.length&&<div className="production-connector"><div className="flow-arrow" aria-hidden="true">→</div><button className="gap-link" onClick={()=>goTask(gaps[i][0])}><b>{d.gaps[gaps[i][0]]}</b> {gaps[i][1]}</button></div>}
   </React.Fragment>)}
  </div></div>
  <div className="completion"><span>有效完成率</span><strong>{pct(d.completion_rate)}</strong><div className="track" role="progressbar" aria-label="有效完成率" aria-valuenow={d.completion_rate*100} aria-valuemin="0" aria-valuemax="100"><i style={{width:pct(d.completion_rate)}}/></div></div>
  <div className="production-bottom"><div><button className="link incomplete-link" onClick={()=>goTask('ineffective')}>未有效完成 <b>{d.incomplete}</b> 项</button><span className="subtle"> · 当前异常任务 {d.abnormal} 项</span></div><button className="link" onClick={goAudit}>查看异常与巡检 ›</button></div>
 </section>
}
function Overview({data:d,goAudit,goTask}){
 if(!d?.gaps)return <div className="empty">正在加载生产链路…</div>;
 return <>
  <ProductionChain data={d} goTask={goTask} goAudit={goAudit}/>
  <section className="panel performance"><div className="panelhead"><h2>监测表现</h2><span className="subtle">基于 {d.completed} 条有效样本</span></div>
   <div className="performance-body"><div className="performance-metrics">
    <div><span>整体提及率</span><strong>{pct(d.mention_rate)}</strong></div><div><span>整体推荐率</span><strong>{pct(d.recommendation_rate)}</strong></div>
   </div><div className="platform-comparison"><h3>平台指标对比</h3><div className="scroll"><table><thead><tr><th>平台</th><th>提及率</th><th>推荐率</th><th>有效样本</th></tr></thead><tbody>{Object.entries(d.platforms).map(([name,m])=><tr key={name}><td><button className="link" onClick={()=>goTask('all',{platform:name})}>{name}</button></td><td>{pct(m.mention_rate)}</td><td>{pct(m.recommendation_rate)}</td><td>{m.completed}</td></tr>)}</tbody></table></div></div></div>
  </section>
  <section className="panel"><div className="panelhead"><h2>品牌及产品监测明细</h2></div><div className="scroll"><table><thead><tr><th>品牌 / 产品</th><th>有效样本 / 应有任务</th><th>提及率</th><th>推荐率</th><th>完成率</th><th></th></tr></thead><tbody>{d.assets.map(row=><tr key={row.asset_id}><td><b>{row.asset_name}</b><small>{row.asset_type==='brand'?'品牌':row.brand_name+' · 产品'}</small></td><td>{row.completed} / {row.expected}</td><td>{pct(row.mention_rate)}</td><td>{pct(row.recommendation_rate)}</td><td>{pct(row.completion_rate)}</td><td><button className="link" onClick={()=>goTask('all',{asset:row.asset_id})}>查看任务 ›</button></td></tr>)}</tbody></table>{!d.assets.length&&<div className="empty">暂无监测数据</div>}</div></section>
 </>
}
function TaskTrace({detail,focus,active}){
 const t=detail.task, attempts=detail.task_attempts, results=detail.analysis_results;
 const latest=attempts.at(-1);
 const job=t.job;
 const running=job?.state==='running', queued=job?.state==='queued';
 const currentResult=results.find(r=>r.is_effective)||results.at(-1);
 const execution=running?['running','执行中']:queued?['waiting','等待执行']:latest?.state==='completed'?['success','执行完成']:latest?.state==='running'?['running','执行中']:latest?.state==='queued'?['waiting','等待执行']:latest?['failed',states[latest.state]||latest.state]:['empty','暂无执行'];
 const collection=t.collected?['success','采集成功']:running&&job.kind==='recover'?['running','采集中']:detail.collection_records.length?['failed','采集无效']:queued?['waiting','等待采集']:['empty','尚未采集'];
 const analysis=results.length?['success','已生成']:running&&(job.kind==='analyze'||t.collected)?['running','分析中']:latest?.state==='analysis_failed'?['failed','分析失败']:queued?['waiting','等待分析']:['empty','尚未分析'];
 const validation=t.effective?['success','校验通过']:currentResult?['failed','校验失败']:['empty','待校验'];
 const linkedCapture=currentResult?detail.collection_records.find(c=>c.capture_id===currentResult.capture_id):detail.collection_records.filter(c=>c.usable).at(-1);
 const associations=[true,Boolean(latest),Boolean(linkedCapture?.attempt_id&&latest?.attempt_id===linkedCapture.attempt_id),Boolean(linkedCapture&&currentResult&&linkedCapture.capture_id===currentResult.capture_id),Boolean(currentResult),t.effective];
 const nodes=[
  ['task-base','业务任务','success','已建立'],
  ['task-history','执行记录',...execution],
  ['task-capture','原始采集',...collection],
  ['task-analysis','AI 分析',...analysis],
  ['task-validation','证据校验',...validation],
  ['task-result','业务结果',t.effective?'success':'empty',t.effective?'有效完成':'未有效完成']
 ];
 return <div className="task-trace-scroll"><nav className="task-trace" aria-label="单任务生产链路">{nodes.map(([id,name,state,label],i)=><div className={'trace-step '+state} key={id}>
   {i>0&&<span aria-hidden="true" className={'trace-line '+(associations[i]&&nodes[i-1][2]==='success'&&state==='success'?'confirmed':state==='failed'?'failed':'pending')}/>}
   <button onClick={()=>focus(id)} aria-pressed={active===id}><span className="trace-dot">{state==='success'?'✓':state==='failed'?'×':state==='running'?'•':state==='waiting'?'!':''}</span><b>{name}</b><small>{label}{id==='task-history'&&t.attempts>0?' · '+t.attempts+'次':''}</small></button>
  </div>)}</nav></div>
}
function EvidenceText({raw,evidence}){
 if(!evidence||!raw?.includes(evidence))return <p className="answer-text">{raw}</p>;
 const at=raw.indexOf(evidence);
 return <p className="answer-text">{raw.slice(0,at)}<mark>{evidence}</mark>{raw.slice(at+evidence.length)}</p>
}
function TaskDetail({detail,busy,close,runJob}){
 const t=detail.task;
 const [selected,setSelected]=useState(''),[selectedCapture,setSelectedCapture]=useState(''),[active,setActive]=useState('');
 const results=detail.analysis_results,captures=detail.collection_records,attempts=detail.task_attempts;
 const effective=results.find(r=>r.is_effective);
 const latestResult=results.at(-1),latestAttempt=attempts.at(-1);
 const result=selectedCapture?results.filter(r=>r.capture_id===selectedCapture).at(-1):results.find(r=>r.result_id===selected)||effective||latestResult;
 const capture=result?captures.find(c=>c.capture_id===result.capture_id):captures.find(c=>c.capture_id===selectedCapture)||captures.filter(c=>c.usable).at(-1)||captures.at(-1);
 const processing=busy||['queued','running'].includes(t.job?.state);
 const canAnalyze=Boolean(capture?.usable);
 const actionText=!t.collected?'补跑采集':!canAnalyze?'补跑采集':result?'重新分析':'执行分析';
 const priorEffective=t.effective&&((latestResult&&latestResult.result_id!==effective?.result_id)||
   (latestAttempt&&['analysis_failed','collection_failed','failed','timed_out'].includes(latestAttempt.state)&&
   (effective?.attempt_id!==latestAttempt.attempt_id)));
 function focus(id){setActive(id);document.getElementById(id)?.scrollIntoView({block:'nearest',behavior:'smooth'})}
 async function execute(){if(processing)return;setSelected('');setSelectedCapture('');await runJob(canAnalyze?'analyze':'recover',canAnalyze?capture.capture_id:undefined)}
 const fieldError=(code)=>result?.validation.errors.filter(e=>e.code===code)||[];
 const errors=(code)=>fieldError(code).map((e,i)=><div className="field-error" key={i}><b>{e.message}</b>{code==='citation'&&<p>原始来源 {e.source_url||'—'}</p>}</div>);
 return <div className="overlay" onClick={close}><div className="drawer detail-drawer" role="dialog" aria-label="任务详情" onClick={e=>e.stopPropagation()}>
   <div className="drawerhead"><button className="btn" onClick={close}>← 返回列表</button><span className={'badge '+(t.effective?'good':'warn')}>{t.effective?'有效完成':'未有效完成'}</span></div>
   <div className="drawerbody">
    <section id="task-base" className={'trace-target '+(active==='task-base'?'trace-highlight':'')}><div className="detail-title"><h2>{t.asset_name} · {t.platform}</h2></div><div className="detail-meta"><span>业务日期 {t.business_date}</span><span>分析截止 {formatTime(t.analysis_due_at)}</span></div><p><b>监测问题</b> {t.question}</p><details className="technical"><summary>业务唯一键</summary><span className="mono">{t.task_key}</span></details></section>
    <TaskTrace detail={detail} focus={focus} active={active}/>
    {priorEffective&&<p className="version-notice">当前统计仍使用历史有效结果，最近一次分析或执行出现异常。可在下方切换查看历史版本。</p>}
    <div className="result-select"><label htmlFor="analysis-version">分析版本</label><select id="analysis-version" value={selectedCapture?'capture-only':selected||''} onChange={e=>{setSelectedCapture('');setSelected(e.target.value)}}><option value="">默认展示{effective?'当前有效版本':'最近分析版本'}</option>{selectedCapture&&<option value="capture-only" disabled>当前采集的分析</option>}{results.map((r,i)=><option key={r.result_id} value={r.result_id}>{formatTime(r.analyzed_at)} · {modeLabel(r.model_mode)} · 版本 {r.result_version||i+1} · {r.is_effective?'当前有效':r.validation.passed?'历史有效':'校验失败'}</option>)}</select></div>
    <div className="detail-columns">
      <section id="task-capture" className={'trace-target '+(active==='task-capture'?'trace-highlight':'')}><h3>原始采集结果</h3>{captures.length>1&&<select className="capture-select" aria-label="采集版本" value={capture?.capture_id||''} onChange={e=>{setSelected('');setSelectedCapture(e.target.value)}}>{captures.map(c=><option key={c.capture_id} value={c.capture_id}>{formatTime(c.captured_at)} · {c.usable?'采集成功':'采集无效'}</option>)}</select>}
      {capture?<><div className="detail-meta"><span>采集时间 {formatTime(capture.captured_at)}</span><span>状态 {capture.usable?'采集成功':'采集无效'}</span></div><h4>原始监测问题</h4><p>{capture.question||t.question}</p><h4>原始回答全文</h4><EvidenceText raw={capture.raw_answer||''} evidence={result?.evidence_text}/><h4>原始来源 URL</h4><a className="mono source-link" href={/^https?:\/\//i.test(capture.source_url||'')?capture.source_url:undefined} target="_blank" rel="noreferrer">{capture.source_url||'—'}</a><details className="technical"><summary>采集记录 ID</summary><span className="mono">{capture.capture_id}</span></details></>:<p className="muted">暂无采集记录</p>}</section>
      <section id="task-analysis" className={'trace-target '+(active==='task-analysis'?'trace-highlight':'')}><h3>AI 分析结果</h3>{result?<><div className="detail-meta"><span>分析时间 {formatTime(result.analyzed_at)}</span><span>{modeLabel(result.model_mode)} · {result.model_name}</span></div><h4>分析摘要</h4><p>{result.summary}</p>{errors('structure')}<div className="analysis-metrics"><span>品牌提及 <b>{yesNo(result.brand_mentioned)}</b></span><span>品牌推荐 <b>{yesNo(result.recommended)}</b></span></div><h4>提及及推荐证据</h4><blockquote>{result.evidence_text||'—'}</blockquote>{errors('evidence')}<h4>引用来源</h4>{result.citation_urls.map((url,i)=><p key={i} className="mono">{url}</p>)}{!result.citation_urls.length&&<p>—</p>}{errors('citation')}<h4>风险标记</h4><p>{result.risk_flags.join('、')||'无'}</p><details className="technical"><summary>分析记录 ID</summary><span className="mono">{result.result_id}</span>{result.raw_model_response&&<pre className="raw-response">{JSON.stringify(result.raw_model_response,null,2)}</pre>}</details></>:<p className="muted">暂无分析结果</p>}
      <div id="task-validation" className={'validation trace-target '+(active==='task-validation'?'trace-highlight ':'')+(result?.validation.passed?'passed':result?'failed':'')}><h4>证据校验</h4>{result?<><b>{result.validation.passed?'校验通过':'校验失败'}</b>{result.validation.errors.map((e,i)=><p key={i}>{e.message}</p>)}{result.validation.passed&&<p>结构、数据关联、证据原文及引用来源均通过校验。</p>}</>:<span>尚无可校验的分析结果</span>}</div></section>
    </div>
    <section id="task-history" className={'trace-target '+(active==='task-history'?'trace-highlight':'')}><h3>执行历史</h3><div className="scroll"><table><thead><tr><th>执行编号</th><th>执行状态</th><th>开始 / 入队时间</th><th>结束时间</th><th>执行类型</th><th>失败原因</th></tr></thead><tbody>{attempts.map(a=><tr key={a.attempt_id}><td className="mono">{a.attempt_id}</td><td>{states[a.state]||a.state}</td><td>{formatTime(a.queued_at)}</td><td>{formatTime(a.finished_at)}</td><td>{a.source_mode||'—'}{a.analysis_mode&&<small>{modeLabel(a.analysis_mode)} · {a.model_name||'未配置'}</small>}</td><td>{a.error_code||'—'}</td></tr>)}</tbody></table>{!attempts.length&&<p className="muted">暂无执行记录</p>}</div></section>
    <section id="task-result" className={'task-result trace-target '+(active==='task-result'?'trace-highlight':'')}><div><h3>业务结果</h3><p>{t.effective?'当前有效结果计入完成率、提及率和推荐率。':'当前任务尚无有效结果，不计入有效完成及业务指标。'}</p>{result&&!result.is_effective&&t.effective&&<p className="muted">当前查看的是历史版本，业务统计仍使用已标记的有效版本。</p>}{!processing&&t.job?.state==='failed'&&<p className="field-error">最近执行失败：{t.job.error||'请查看执行历史'}</p>}{processing&&<p className="muted">{t.job?.state==='running'?'后台正在执行…':t.job?.state==='queued'?'后台任务排队中…':'正在提交任务…'}</p>}</div><button className="btn primary" disabled={processing||(!canAnalyze&&!detail.can_recover)} onClick={execute}>{processing?'处理中…':actionText}</button></section>
   </div>
 </div></div>
}
createRoot(document.getElementById('root')).render(<App/>);
