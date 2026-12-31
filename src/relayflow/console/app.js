"use strict";
(() => {
const $ = selector => document.querySelector(selector);
const panel = $("#panel");
const offline = document.documentElement.hasAttribute("data-offline") || location.protocol==="file:";
if (!window.isSecureContext || !crypto.randomUUID) {
  $("#page").textContent = "Open the demo in a current browser or use HTTPS or localhost for your console.";
  return;
}
const sandbox = createSandbox();
const esc = value => String(value).replace(/[&<>"']/g,c=>({
  "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"
}[c]));
const icons = {
  grid:"M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  event:"M3 12h4l3-9 4 18 3-9h4",
  link:"M10 14a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-2 2 M14 10a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l2-2",
  fail:"M12 8v5m0 3v.2 M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0",
  check:"M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0 M8 12l3 3 5-6",
  clock:"M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0 M12 7v5l4 2",
  next:"M9 6l6 6-6 6", down:"M6 9l6 6 6-6", plus:"M12 5v14M5 12h14",
  x:"M6 6l12 12M18 6 6 18", menu:"M3 6h18M3 12h18M3 18h18",
  moon:"M21 13A9 9 0 0 1 11 3a9.1 9.1 0 1 0 10 10z",
  sun:"M17 12a5 5 0 1 1-10 0 5 5 0 0 1 10 0M12 1v2m0 18v2M1 12h2m18 0h2M4 4l1.5 1.5m13 13L20 20M4 20l1.5-1.5m13-13L20 4",
  reset:"M20 10a8 8 0 0 0-14-4L3 9m0-6v6h6M4 14a8 8 0 0 0 14 4l3-3m0 6v-6h-6",
  book:"M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14",
  box:"M12 2 3 7v10l9 5 9-5V7z M3 7l9 5 9-5M12 12v10",
  key:"M14 13a6 6 0 1 0-3-3l-8 8v3h4v-3h3v-2z M17 7h.1",
  arrow:"M4 12h16m-6-6 6 6-6 6",
  copy:"M9 9h12v12H9zM5 15H3V3h12v2",
  bolt:"M14 2 4 14h7l-1 8 10-12h-7z",
  layers:"M2 7l10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5"
};
const icon=(name,size=18)=>`<svg aria-hidden="true" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="${icons[name]}"/></svg>`;
const mark=`<svg width="34" height="34" viewBox="0 0 36 36" aria-hidden="true">
<rect width="36" height="36" rx="11" fill="#6843ed"/>
<path d="M8 13h5q4 0 6 5t6 5h3M8 23h5q4 0 6-5t6-5h3" fill="none" stroke="white" stroke-width="3" stroke-linecap="round"/>
<circle cx="9" cy="13" r="3" fill="white"/><circle cx="27" cy="23" r="3" fill="white"/></svg>`;
const labels={overview:"Overview",events:"Events",failed:"Failed deliveries",endpoints:"Endpoints"};
const sample={name:"Acme Studio"};
let key="", user=sample, items=sandbox.feed(), endpoints=sandbox.endpoints;
let view="overview", range=24, anchor=Date.now(), query="", filter="", loading=false;
let timer, selected, jobs=[], generation=0, submitting=false;
const date=t=>new Date(t).toLocaleString(undefined,{dateStyle:"medium",timeStyle:"short"});
const short=id=>id.slice(0,12)+"…"+id.slice(-4);
const age=t=>{
  const m=Math.max(0,Math.floor((Date.now()-Date.parse(t))/60000));
  return m<1?"Just now":m<60?m+"m ago":m<1440?Math.floor(m/60)+"h ago":date(t);
};
const badge=s=>`<span class="badge ${esc(s)}">${esc(s[0].toUpperCase()+s.slice(1))}</span>`;
function notify(message){
  clearTimeout(timer);
  $("#toast").textContent=message;
  timer=setTimeout(()=>$("#toast").textContent="",4200);
}
function show(title,body){
  if(!panel.open) panel.showModal();
  panel.innerHTML=`<div class="head between"><h2 id="heading">${esc(title)}</h2>
    <button class="square" data-act="close" aria-label="Close">${icon("x")}</button></div>
    <div class="inner">${body}<div role="alert" class="error"></div></div>`;
  panel.scrollTop=0;
  panel.querySelector("input,button:not(.square)")?.focus();
}
function close(){
  if(!submitting){panel.close();panel.replaceChildren();generation++}
}
panel.addEventListener("cancel",e=>{e.preventDefault();close()});
function report(error){
  if(panel.open) panel.querySelector(".error").textContent=error.message;
  else notify(error.message);
}
async function api(path,opts={},token=key){
  if(!token || offline || !window.isSecureContext) throw Error("Use the local console or HTTPS to connect.");
  const res=await fetch("/v1/"+path,{cache:"no-store",credentials:"omit",redirect:"error",
    signal:AbortSignal.timeout(15000),...opts,
    headers:{"Authorization":"Bearer "+token,"Content-Type":"application/json",...opts.headers}});
  if(res.status===204)return;
  const data=await res.json();
  if(!res.ok){
    const detail=typeof data.detail==="string"?data.detail:"Check the submitted fields.";
    throw Error(res.status===429?`Try again in ${res.headers.get("Retry-After")} seconds.`:detail);
  }
  return data;
}
async function allPages(path,token){
  let cursor="", list=[];
  do{
    const page=await api(path+"?limit=100"+(cursor?"&cursor="+encodeURIComponent(cursor):""),{},token);
    list.push(...page.items);
    cursor=page.next_cursor;
  }while(cursor);
  return list;
}
async function sync(token=key){
  if(loading)throw Error("A refresh is in progress.");
  loading=true;
  try{
    const [profile,feed,destinations]=token?await Promise.all([
      api("tenants/me",{},token),api("events?limit=100",{},token),allPages("endpoints",token)
    ]):[sample,sandbox.feed(),sandbox.endpoints];
    if(token!==key){view="overview";query=filter="";range=24;selected=null;jobs=[]}
    key=token;user=profile;items=feed;endpoints=destinations;anchor=Date.now();
    render();
  }finally{loading=false}
}
function state(event){
  const d=event.deliveries;
  if(!event.matched_count)return "unmatched";
  if(d.failed)return "failed";
  if(d.retrying)return "retrying";
  if(d.sending)return "sending";
  if(d.pending||event.matched_count>total(d))return "pending";
  return d.skipped?"skipped":"delivered";
}
const total=d=>Object.values(d).reduce((a,b)=>a+b,0);
function nav(id,symbol,count=0){
  return `<button data-view="${id}" class="navitem ${view===id?"active":""}" ${view===id?'aria-current="page"':""}>
  ${icon(symbol)}${labels[id]}${count?`<span class="count">${count}</span>`:""}</button>`;
}
function shell(){
  const failures=items.reduce((n,x)=>n+(x.deliveries.failed||0),0);
  $("#sidebar").innerHTML=`<div class="brand">${mark}RelayFlow</div>
    <button class="workspace" data-act="workspace"><span class="glyph">${icon("layers")}</span>
    <span><span class="cut">${esc(user.name)}</span><small>${key?"Connected tenant":"Demo workspace"}</small></span>${icon("down",15)}</button>
    <div class="caption">Monitor</div>
    ${nav("overview","grid")}${nav("events","event")}${nav("failed","fail",failures)}
    <div class="caption">Configure</div>${nav("endpoints","link")}
    <footer><button class="navitem" data-act="guide">${icon("book")}Quick guide</button>
    <button class="line" data-act="workspace">${icon(key?"box":"key",16)}${key?"Workspace settings":offline?"Use real data":"Connect API"}</button></footer>`;
  $("#top").innerHTML=`<div class="row">
    <button class="mobile square" data-act="menu" aria-label="Open menu">${icon("menu")}</button>
    <span class="muted row wide">Console ${icon("next",14)}</span><b>${labels[view]}</b></div>
    <div class="row"><span class="badge ${key?"live":""}">${key?"Connected":"Demo mode"}</span>
    <span class="divider"></span><button aria-label="Toggle theme" class="square" data-act="theme">${icon(document.documentElement.classList.contains("dark")?"sun":"moon")}</button>
    <button class="avatar" aria-label="Workspace" data-act="workspace">${esc(user.name.split(/\s+/).map(a=>a[0]).join("").slice(0,2).toUpperCase())}</button></div>`;
}
function render(){
  shell();
  const desc={overview:"Webhook activity across your latest 100 events.",events:"Search the latest 100 events or look up an event by ID.",
    failed:"Events with failed jobs in the latest 100 events. Open one to review attempts.",
    endpoints:"Active HTTPS destinations and the events they subscribe to."};
  const ep=view==="endpoints";
  $("#page").innerHTML=`<div class="between title"><div><h1>${labels[view]}</h1><p>${desc[view]}</p></div>
    <div class="actions"><button class="square line" aria-label="Refresh data" title="Refresh data" data-act="refresh">${icon("reset",16)}</button>
    ${view==="overview"?`<select id="range" aria-label="Time range">${[1,6,24].map(n=>`<option value="${n}" ${range===n?"selected":""}>Last ${n} hour${n===1?"":"s"}</option>`).join("")}</select>`:""}
    <button class="primary" data-act="${ep?"add":"publish"}">${icon("plus",17)}${ep?"Add endpoint":"Publish event"}</button></div></div>
    ${view==="overview"?overview():ep?endpointTable():eventList()}`;
  draw();
}
function spark(arr,color,i){
  const max=Math.max(1,...arr);
  const points=arr.map((v,k)=>[k*100/(arr.length-1),33-v*29/max]);
  const path=curve(points);
  return `<svg class="spark" aria-hidden="true" viewBox="0 0 100 36" preserveAspectRatio="none">
    ${gradient("g"+i,color)}
    <path d="${path} L100 36 H0 Z" fill="url(#g${i})"/>
    <path d="${path}" fill="none" stroke="${color}" stroke-width="2" vector-effect="non-scaling-stroke"/></svg>`;
}
function gradient(id,color){
  return `<defs><linearGradient id="${id}" x1="0" x2="0" y1="0" y2="1">
    <stop stop-color="${color}" stop-opacity=".24"/><stop offset="1" stop-color="${color}" stop-opacity=".01"/>
    </linearGradient></defs>`;
}
function curve(points){
  return points.reduce((p,[x,y],i)=>{
    if(!i)return "M"+x+" "+y;
    const [a,b]=points[i-1],c=(a+x)/2;
    return p+` C${c} ${b},${c} ${y},${x} ${y}`;
  },"");
}
let buckets=[];
function overview(){
  const duration=range*3600000, start=anchor-duration;
  const current=items.filter(e=>Date.parse(e.created_at)>=start);
  buckets=Array.from({length:24},()=>[0,0,0,0,0]);
  for(const e of current){
    const b=buckets[Math.min(23,Math.floor((Date.parse(e.created_at)-start)*24/duration))];
    const d=e.deliveries;
    b[0]++; b[1]+=d.delivered||0; b[2]+=(d.pending||0)+(d.sending||0)+(d.retrying||0);
    b[3]+=d.failed||0; b[4]+=d.skipped||0;
  }
  const sums=buckets[0].map((_,i)=>buckets.reduce((n,b)=>n+b[i],0));
  const count=total(sums)-sums[0];
  const colors=["#7553f5","#14ba8a","#f4ae39","#f4617c","#9ca6c0"];
  const cards=["Total events","Delivered","In progress","Failed"].map((name,i)=>`
    <div class="card metric"><div class="row"><span class="glyph ${["","success","warn","danger"][i]}">${icon(["event","check","clock","fail"][i])}</span>${name}</div>
    <div class="between"><strong>${sums[i].toLocaleString()}</strong>${spark(buckets.map(b=>b[i]),colors[i],i)}</div></div>`).join("");
  let offset=0;
  const arcs=sums.slice(1).map((n,i)=>{
    if(!n)return "";
    const size=100*n/count;
    const gap=size===100?0:Math.min(.65,size*.2);
    const arc=`<circle cx="60" cy="60" r="51" fill="none" stroke="${colors[i+1]}" stroke-width="12" pathLength="100" stroke-dasharray="${size-gap} ${100-size+gap}" stroke-dashoffset="-${offset}" transform="rotate(-90 60 60)"/>`;
    offset+=size;return arc;
  }).join("");
  return `<div class="grid">${cards}</div><div class="charts">
    <section class="card"><div class="head between"><div><h2>Event volume</h2><small>Accepted events by time</small></div>
    <span class="badge">${sums[0]} events</span></div><div class="chart" id="volume"></div></section>
    <section class="card breakdown"><div class="head"><h2>Delivery status</h2></div>
    <div class="ringbox"><svg viewBox="0 0 120 120" aria-hidden="true">
    <circle cx="60" cy="60" r="51" fill="none" stroke="var(--line)" stroke-width="12"/>${arcs}</svg>
    <div class="ringlabel"><b>${count?(sums[1]*100/count).toFixed(1)+"%":"—"}</b><small>Delivered</small></div></div>
    <div class="keys">${["Delivered","In progress","Failed","Skipped"].map((s,i)=>`<div class="between">
    <span class="legend ${["","waiting","failed","skipped"][i]}">${s}</span><b>${sums[i+1]}</b></div>`).join("")}</div></section>
    </div><section class="card tablebox"><div class="head between"><h2>Recent events</h2>
    <button class="plain" data-view="events">View all</button></div>${table(current.slice(0,6))}</section>`;
}
function draw(){
  const box=$("#volume");
  if(!box)return;
  const w=box.clientWidth,h=box.clientHeight-28,dx=(w-46)/24;
  const ceiling=4*Math.ceil(Math.max(4,...buckets.map(b=>b[0]))/4);
  const time=k=>new Date(anchor-(24-k)*range*150000).toTimeString().slice(0,5);
  const points=buckets.map((b,k)=>[26+dx*(k+.5),h-(h-12)*b[0]/ceiling]);
  const path=curve(points);
  const steps=w<440?4:6;
  box.innerHTML=`<svg role="img" aria-label="Accepted events, from ${time(0)} to ${time(24)} in local time">
    ${gradient("area","#7553f5")}
    ${[0,1,2,3,4].map(i=>{const y=h-(h-12)*i/4;return `<text x="0" y="${y+4}">${ceiling*i/4}</text>
      <path d="M26 ${y}H${w-16}" stroke="var(--line)" stroke-dasharray="4 4"/>`}).join("")}
    ${Array.from({length:steps+1},(_,i)=>`<text text-anchor="middle" x="${26+dx*i*24/steps}" y="${h+22}">${time(i*24/steps)}</text>`).join("")}
    <path d="${path} V${h}H${points[0][0]}Z" fill="url(#area)"/>
    <path d="${path}" fill="none" stroke="var(--purple)" stroke-width="2.6"/>
    ${points.map(([x,y],i)=>`<g><circle cx="${x}" cy="${y}" r="${i===23?4:0}" stroke="var(--paper)" stroke-width="2" fill="var(--purple)"/>
      <rect x="${x-dx/2}" width="${dx}" height="${h}" fill="transparent"><title>${time(i)} – ${time(i+1)} · ${buckets[i][0]} events</title></rect></g>`).join("")}</svg>`;
}
window.addEventListener("resize",draw);

function table(rows){
  if(!rows.length)return `<div class="empty"><h3>${view==="failed"?"No failed deliveries in this selection":"No events in this selection"}</h3>
    <p>${items.length?"Try another filter or time range.":"Publish an event to see its receipt here."}</p></div>`;
  return `<table><thead><tr><th>Event type</th><th class="wide">Event ID</th>
    <th>Delivery</th><th class="desk">Matched</th><th>Received</th><th></th></tr></thead><tbody>
    ${rows.map(e=>`<tr data-event="${esc(e.event_id)}"><td><div class="row">
      <span class="glyph wide">${icon("bolt",15)}</span><button>${esc(e.type)}</button></div></td>
      <td class="wide"><code>${esc(short(e.event_id))}</code></td><td>${badge(state(e))}</td>
      <td class="desk">${e.matched_count} endpoint${e.matched_count===1?"":"s"}</td>
      <td title="${date(e.created_at)}">${age(e.created_at)}</td><td>${icon("next",15)}</td></tr>`).join("")}
    </tbody></table>`;
}
function matches(){
  return items.filter(e=>(view!=="failed"||e.deliveries.failed)&&
    (!filter||state(e)===filter)&&(e.type+" "+e.event_id).includes(query.toLowerCase().trim()));
}
function eventList(){
  return `<section class="card tablebox"><div class="tools row">
    <input id="search" aria-label="Search events" placeholder="Search event type or ID" value="${esc(query)}">
    ${view==="failed"?"":`<select id="filter" aria-label="Filter delivery status">
    <option value="">All statuses</option>${["delivered","pending","sending","retrying","failed","skipped","unmatched"].map(s=>`<option value="${s}" ${s===filter?"selected":""}>${s[0].toUpperCase()+s.slice(1)}</option>`).join("")}</select>
    <button class="line" data-act="lookup">Find by ID</button>`}</div>
    <div id="results">${table(matches())}</div></section>`;
}
function endpointTable(){
  return `<section class="card tablebox"><div class="head"><h2>Active endpoints (${endpoints.length})</h2></div>
    ${endpoints.length?`<table><thead><tr><th>Destination</th><th class="wide">Event types</th><th>Status</th><th></th></tr></thead>
    <tbody>${endpoints.map((e,i)=>`<tr data-event="ep:${i}"><td><button>${esc(e.url)}</button></td>
    <td class="wide">${esc(e.event_types.join(", "))}</td><td>${badge("active")}</td><td>${icon("next",15)}</td></tr>`).join("")}</tbody></table>`:
    '<div class="empty"><h3>No endpoints yet</h3><p>Add a public HTTPS destination to receive matching events.</p></div>'}</section>`;
}
function endpointInfo(ep){
  show("Endpoint details",`${badge("active")}<h3>Destination</h3><p>${esc(ep.url)}</p>
    <h3>Endpoint ID</h3><code>${esc(ep.endpoint_id)}</code><h3>Subscriptions</h3>
    <pre>${esc(ep.event_types.join("\n"))}</pre><p>Created ${date(ep.created_at)}</p>`);
}
function form(name,fields,submit){
  return `<form id="${name}" autocomplete="off">${fields}
    <div class="actions"><button type="button" class="line" data-act="close">Cancel</button>
    <button type="submit" class="primary">${submit}</button></div></form>`;
}
function workspace(){
  if(key)return show("Connected workspace",`<h3>${esc(user.name)}</h3><p>Tenant ID</p>
    <code>${esc(user.tenant_id)}</code><h3>Key ID</h3><code>${esc(user.key_id)}</code>
    <div class="info">Your key stays in this tab’s memory. Reloading the page disconnects you.</div>
    <button class="line" data-act="disconnect">Disconnect and return to demo</button>`);
  if(offline)return show("Demo workspace",`<p>This standalone preview uses sample data and cannot contact an API. Reload to reset the demo.</p>
    <h3>Connect your own tenant</h3><p>Install both patches from the RelayFlow UI kit, start the API and open this address on that computer.</p>
    <pre>http://127.0.0.1:8020/console</pre>`);
  show("Connect API",form("connect",`<p>Use a tenant key issued by this RelayFlow server. The console keeps it in memory until you reload or disconnect.</p>
    <label for="token">Tenant API key</label><input type="password" id="token" autocomplete="off" placeholder="rf_…" required>
    <div class="info">Server · ${esc(location.origin)}<br>Only enter a key on a server you trust.</div>`,"Connect"));
}
function publish(){
  show("Publish event",form("publishForm",`<p>${key?"Matching endpoints can receive this payload when workers run.":"Demo mode simulates delivery. No network requests are sent."}</p>
    <label for="type">Event type</label><input id="type" value="order.paid" maxlength="80" required>
    <div class="between"><label for="idem">Idempotency key</label><button class="plain" type="button" data-act="newkey">Generate key</button></div>
    <input id="idem" value="${crypto.randomUUID()}" maxlength="128" pattern="[A-Za-z0-9._:\\-]+" required>
    <label for="data">Data · JSON object</label>
    <textarea id="data" rows="6" spellcheck="false" required>{
  "order_id": "1042",
  "amount": 1499,
  "currency": "INR"
}</textarea><small>Use the same key and payload to retry a request safely.</small>`,"Publish event"));
}
function addEndpoint(){
  show("Add endpoint",form("addForm",`<p>${key?"Configure the signing master key on the server before registering a destination.":"Demo subscriptions only affect new sample events."}</p>
    <label for="url">Public HTTPS URL</label><input type="url" id="url" placeholder="https://example.com/webhooks" required>
    <label for="types">Event types · comma separated</label><input id="types" value="order.paid, order.shipped" required>
    <div class="info">Registration does not send a webhook. Matching events published later can trigger deliveries.</div>`,"Add endpoint"));
}
function guide(){
  show("Quick guide",`<h3>1. Choose a workspace</h3><p>Demo mode uses fictional records. ${offline?"Use the installed console for real data.":"Connect with a tenant API key for real data."}</p>
    <h3>2. Publish an event</h3><p>Try order.paid. An accepted event is saved. An unmatched event had no active subscriptions and will have no deliveries.</p>
    <h3>3. Inspect deliveries</h3><p>Open any event to see its data and jobs. Failed jobs can be replayed after you check the receiver. Use Refresh for new outcomes.</p>
    <h3>Reading the dashboard</h3><p>The time range filters the latest 100 events by acceptance time in your local timezone. Delivery figures count scheduled jobs for those events. In progress includes pending, sending and retrying jobs. The percentage uses all scheduled jobs, including skipped ones.</p>
    <div class="info">One event can have several jobs. The table highlights failures first, then unfinished jobs and skipped destinations. A pending event can still be waiting for scheduling.</div>
    ${offline?"":'<a class="line" href="/docs" target="_blank" rel="noopener noreferrer">Open Swagger UI</a>'}`);
}
async function detail(id){
  const ticket=++generation;
  const [event,deliveries]=key?await Promise.all([api("events/"+id),allPages("events/"+id+"/deliveries",key)]):
    [sandbox.events.find(x=>x.event_id===id),null];
  if(generation!==ticket)return;
  if(!event)throw Error("Event not found in this workspace.");
  selected=event;jobs=deliveries||event.jobs;
  show("Event details",`<div class="between"><b>${esc(event.type)}</b>${badge("accepted")}</div>
    <div class="row"><code>${esc(id)}</code><button class="square" data-act="copy" aria-label="Copy event ID">${icon("copy",15)}</button></div>
    <p>${date(event.created_at)} · ${event.matched_count} matched</p>
    <h3>Event data</h3><pre>${esc(JSON.stringify(event.data,null,2))}</pre>
    <div class="between"><h3>Delivery jobs (${jobs.length})</h3>
    <button class="plain" data-act="reload">${icon("reset",14)} Refresh</button></div>
    ${!event.matched_count?'<p>No subscriptions matched when this event was accepted.</p>':
      jobs.length<event.matched_count?'<p>Waiting for scheduling. Check that the publisher and consumer are running.</p>':""}
    ${jobs.map((j,i)=>`<div class="job"><div class="between"><b>${esc(endpoints.find(ep=>ep.endpoint_id===j.endpoint_id)?.url||j.endpoint_id)}</b>
      ${badge(j.status)}</div><p>${j.attempts} attempt${j.attempts===1?"":"s"} · ${j.replay_count} replay${j.replay_count===1?"":"s"} ${j.http_status?"· HTTP "+j.http_status:""}
      ${esc(j.reason||"")}${j.next_retry_at?" · Next retry "+date(j.next_retry_at):""}</p>
      <div class="actions"><button class="plain" data-act="history" data-job="${i}">Attempt history</button>
      ${j.status==="failed"?`<button class="line" data-act="replay" data-job="${i}">Replay</button>`:""}</div>
      <div id="attempts${i}"></div></div>`).join("")}`);
}
const jobPath=j=>"events/"+selected.event_id+"/deliveries/"+encodeURIComponent(j.delivery_id);
async function attempts(i){
  const target=$("#attempts"+i),job=jobs[i];
  if(target.childElementCount){target.replaceChildren();return}
  const list=key?(await api(jobPath(job)+"/attempts")).items:job.history;
  target.innerHTML=list.length?list.map(a=>`<div class="info">
    Run ${a.replay_count+1} · Attempt ${a.attempt??"—"} · ${esc(a.status)}
    ${a.http_status?" · HTTP "+a.http_status:""}<br>${date(a.finished_at)} ${esc(a.reason||"")}</div>`).join(""):
    "<p>No completed attempts yet.</p>";
}
function confirmReplay(i){
  const job=jobs[i];
  show("Replay failed delivery?",form("replayForm",`<input type="hidden" id="index" value="${i}">
    <code>${esc(job.delivery_id)}</code>
    <div class="info">${key?"This queues another attempt. Check whether the receiver already processed this delivery before retrying.":"The demo will simulate a successful retry without sending a webhook."}</div>`,"Confirm replay"));
}

const validType=t=>t.length<=80 && /^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$/.test(t);
async function submit(name){
  if(name==="connect"){
    const token=$("#token").value.trim();
    if(!token)throw Error("Enter a tenant key.");
    await sync(token);
    notify("Connected to "+user.name);
    return;
  }
  if(name==="lookupForm"){
    const id=$("#find").value.trim();
    if(!/^evt_[0-9a-f]{32}$/.test(id))throw Error("Enter the full event ID starting with evt_.");
    await detail(id);return;
  }
  if(name==="addForm"){
    const url=new URL($("#url").value);
    if(url.protocol!=="https:"||url.port||url.search||url.hash||url.username||url.password)
      throw Error("Use public HTTPS on port 443 without credentials, query or fragment.");
    const event_types=$("#types").value.split(",").map(s=>s.trim());
    if(event_types.length>32||new Set(event_types).size!==event_types.length||!event_types.every(validType))
      throw Error("Enter up to 32 unique names such as order.paid.");
    if(key){
      const created=await api("endpoints",{method:"POST",body:JSON.stringify({url:url.href,event_types})});
      const {signing_secret,...endpoint}=created;
      endpoints.push(endpoint);
      show("Save the signing secret",`<p>This secret is shown once. Save it securely for your receiver before closing.</p>
        <pre>${esc(signing_secret)}</pre><button class="line" data-act="close">Done</button>`);
    }else{sandbox.add(url.href,event_types);panel.close();panel.replaceChildren();notify("Demo endpoint added")}
    render();return;
  }
  let id, message;
  if(name==="publishForm"){
    const type=$("#type").value.trim(), raw=$("#data").value.trim(), idem=$("#idem").value;
    if(!validType(type))throw Error("Use a dotted lowercase type such as order.paid.");
    let data;
    try{data=JSON.parse(raw)}catch{throw Error("Enter valid JSON with double quotes.")}
    if(!data||Array.isArray(data)||typeof data!=="object")throw Error("Data must be a JSON object.");
    const body=`{"type":${JSON.stringify(type)},"data":${raw}}`;
    if(new TextEncoder().encode(body).length>65536)throw Error("Event exceeds 64 KiB.");
    const receipt=key?await api("events",{method:"POST",body,headers:{"Idempotency-Key":idem}}):sandbox.publish(body,idem);
    id=receipt.event_id;message="Event accepted";
  }else if(name==="replayForm"){
    const job=jobs[Number($("#index").value)];
    if(key)await api(jobPath(job)+"/replay",{method:"POST"});
    else sandbox.replay(job);
    id=selected.event_id;message=key?"Replay queued":"Demo replay delivered";
  }else return;
  show(message,`<code>${esc(id)}</code><p>Loading updated receipt…</p>`);
  try{await sync();await detail(id)}
  catch{show(message,`<code>${esc(id)}</code><p>Refresh failed. Save this event ID and look it up again.</p>`)}
}
panel.addEventListener("submit",async e=>{
  e.preventDefault();
  if(submitting)return;
  submitting=true;
  const submitter=e.submitter;
  if(submitter)submitter.disabled=true;
  try{await submit(e.target.id)}
  catch(error){report(error)}
  finally{
    submitting=false;
    if(submitter)submitter.disabled=false;
    if(e.target.id==="connect"&&key)close();
  }
});
document.addEventListener("click",async e=>{
  if(submitting)return;
  const node=e.target.closest("button,[data-event]");
  if($("#sidebar").classList.contains("open")){
    $("#sidebar").classList.remove("open");
    if(!e.target.closest("aside"))return;
  }
  if(!node)return;
  if(!panel.open)generation++;
  const row=node.closest("[data-event]")?.dataset.event;
  const {view:page,act,job}=node.dataset;
  try{
    if(row){
      if(row.startsWith("ep:"))endpointInfo(endpoints[Number(row.slice(3))]);
      else await detail(row);
    }else if(page){
      generation++;view=page;filter=query="";render();window.scrollTo(0,0);
    }else switch(act){
      case "menu":$("#sidebar").classList.add("open");break;
      case "workspace":workspace();break;
      case "theme":document.documentElement.classList.toggle("dark");shell();break;
      case "disconnect":await sync("");close();notify("Disconnected");break;
      case "guide":guide();break;
      case "refresh":await sync();notify(key?"Data refreshed":"Demo data refreshed");break;
      case "publish":publish();break;
      case "add":addEndpoint();break;
      case "newkey":$("#idem").value=crypto.randomUUID();break;
      case "lookup":show("Find event",form("lookupForm",'<label for="find">Event ID</label><input required id="find" placeholder="evt_…">',"Find event"));break;
      case "close":close();break;
      case "history":await attempts(job);break;
      case "replay":confirmReplay(job);break;
      case "reload":await sync();if(panel.open&&selected)await detail(selected.event_id);break;
      case "copy":await navigator.clipboard.writeText(selected.event_id);node.textContent="✓";break;
    }
  }catch(error){report(error)}
});
document.addEventListener("input",e=>{
  if(e.target.id==="search"){query=e.target.value;$("#results").innerHTML=table(matches())}
});
document.addEventListener("change",e=>{
  if(e.target.id==="range"){range=Number(e.target.value);render()}
  if(e.target.id==="filter"){filter=e.target.value;$("#results").innerHTML=table(matches())}
});
document.addEventListener("keydown",e=>{
  if(e.key==="Escape")$("#sidebar").classList.remove("open");
});
render();
})();
