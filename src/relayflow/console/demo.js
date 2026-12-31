"use strict";
// The sandbox keeps all changes in memory. It has no network adapter.
function createSandbox() {
  const events = [], endpoints = [], keys = new Map();
  const types = ["order.paid", "customer.created", "invoice.sent", "payment.failed", "order.shipped"];
  const id = prefix => prefix + "_" + crypto.randomUUID().replaceAll("-", "");
  const now = Date.now();
  const iso = time => new Date(time).toISOString();
  const add = (url, event_types) => endpoints.push({
    endpoint_id: id("ep"), active: true, url, event_types, created_at: iso(now-259200000)
  });
  add("https://orders.example.com/hooks", [types[0], types[4]]);
  add("https://crm.example.com/inbound", [types[1], types[0]]);
  add("https://billing.example.com/webhooks", [types[2], types[3]]);
  add("https://alerts.example.com/relay", [types[3], types[4], types[2]]);

  function insert(type, data, time, index) {
    const event = {event_id:id("evt"), type, data, created_at:iso(time), jobs:[]};
    const matches = endpoints.filter(ep => ep.active && ep.event_types.includes(type));
    for (const ep of matches) {
      const fail = [2, 18, 57, 72].includes(index) && !event.jobs.length;
      const retry = [4, 6, 9].includes(index) && !event.jobs.length;
      const status = fail ? "failed" : retry ? "retrying" : "delivered";
      const attempts = fail ? 5 : retry ? 2 : 1;
      const http_status = fail ? 503 : retry ? 429 : 200;
      const history = Array.from({length:attempts}, (_,i)=>({
        status: http_status === 200 ? "delivered" : "failed", attempt:i+1, replay_count:0,
        http_status, finished_at:iso(time+1000*(i+1))
      }));
      event.jobs.push({endpoint_id:ep.endpoint_id,delivery_id:id("dlv"),status,attempts,
        http_status,history,replay_count:0,reason:fail?"service_unavailable":null});
    }
    event.matched_count = matches.length;
    events.unshift(event);
    return event;
  }
  const volume = [2,3,2,1,2,5,4,3,6,8,5,4,6,3,4,5,9,6,4,3,5,7,5,3];
  let index = volume.reduce((s,n)=>s+n,0);
  volume.forEach((count,hour)=>{
    for(let j=0;j<count;j++){
      index--;
      let time = now - ((24-hour)*60 - (j+.45)*60/count)*60000;
      if(index<3) time=now-[2,7,15][index]*60000;
      insert(types[index%types.length], {reference:"RF-"+(8200-index),currency:"INR",amount:1499},time,index);
    }
  });
  function feed(){
    return events.slice(0,100).map(({jobs,data,...event})=>{
      const deliveries={};
      for(const job of jobs) deliveries[job.status]=(deliveries[job.status]||0)+1;
      return {...event,deliveries};
    });
  }
  function publish(body,key){
    if(keys.has(key)){
      const previous=keys.get(key);
      if(previous.body!==body) throw Error("This key belongs to another payload. Generate a new key.");
      return previous.event;
    }
    const {type,data}=JSON.parse(body);
    const event=insert(type,data,Date.now(),-1);
    keys.set(key,{body,event});
    return event;
  }
  function replay(job){
    job.history.push({status:"delivered",attempt:1,replay_count:++job.replay_count,
      http_status:200,finished_at:iso(Date.now())});
    Object.assign(job,{status:"delivered",http_status:200,attempts:1,reason:null});
  }
  return {feed,events,endpoints,publish,replay,add};
}
