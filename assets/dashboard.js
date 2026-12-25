(() => {
'use strict';
const P=window.Panel;
const {boot,icon,escape:esc,api,fmt,when,bytes,uptime,$,$$,toast}=P;
const colors=['#2563eb','#10b69b','#8760ed','#13a4db'];
const perfTiles=[
    ['cpu','CPU usage','processes','View processes'],
    ['memory-stick','Memory usage','monitor','View memory'],
    ['hard-drive','Disk usage','storage','View storage'],
    ['timer','System uptime','info','Server details']
];
const counts=[
    ['websites','Websites','globe','#3268eb'],['databases','Databases','database','#8955e7'],
    ['emails','Email accounts','mail','#e89315'],['users','System users','users','#0da783'],
    ['resellers','Resellers','briefcase-business','#d05b93']
];
function resources(c) {
    return `<div class="resource-grid">${counts.map(([key,label,symbol,color])=>`
        <a href="#${key}" class="surface resource" style="--accent:${color}">
            <span class="pict">${icon(symbol,20)}</span><span><b>${c[key]??0}</b><small>${label}</small></span>
        </a>`).join('')}
        <a href="#settings" class="surface resource" style="--accent:${boot.otp?'#08a17c':'#50759f'}"><span class="pict">${icon('shield-check',20)}</span>
        <span><b class="word">${boot.otp?'Enabled':'Off'}</b><small>Admin 2FA</small></span></a></div>`;
}
function gauges(){
    return `<div class="gauges">${perfTiles.map(([glyph,label,route,desc],i)=>`<a class="surface gauge" href="#${route}" title="${desc}" style="--accent:${colors[i]}">
        <div class="gauge-title"><span>${icon(glyph,17)}${label}</span>${icon('arrow-up-right',15)}</div>
        <div class="ring">
          <svg viewBox="0 0 112 112"><circle cx="56" cy="56" r="48" fill="none" stroke="var(--track)" stroke-width="9"/>
          <circle class="progress" cx="56" cy="56" r="48" fill="none" stroke="currentColor" stroke-width="9" stroke-linecap="round" pathLength="100" stroke-dasharray="0 100" transform="rotate(-90 56 56)"/></svg>
          <strong>—</strong></div><div class="gauge-cap">Collecting data</div></a>`).join('')}</div>`;
}
function updateGauges(root,m){
    const u=m.uptimeSeconds;
    const metrics=[m.cpuPercent,100*m.memoryUsed/m.memoryTotal,100*m.diskUsed/m.diskTotal,100*(u%86400)/86400];
    const details=[m.cores+' logical CPUs',[bytes(m.memoryUsed),bytes(m.memoryTotal)].join(' / '),[bytes(m.diskUsed),bytes(m.diskTotal)].join(' / '),uptime(u)];
    const lower=[m.cpuModel,bytes(m.memoryTotal-m.memoryUsed)+' available',bytes(m.diskTotal-m.diskUsed)+' free','Since '+when(m.ts-u)];
    $$('.gauge',root).forEach((el,i)=>{
        const val=Math.max(0,Math.min(100,metrics[i]||0));
        $('.progress',el).setAttribute('stroke-dasharray',val+' 100');
        const label=i===3 ? (u>=86400?Math.floor(u/86400)+'<small> d</small>':Math.floor(u/3600)+'<small> h</small>') :
            Math.round(val)+'<small>%</small>';
        $('strong',el).innerHTML=label;
        const cap=$('.gauge-cap',el);
        cap.innerHTML=`<span>${esc(details[i])}</span><small>${esc(lower[i])}</small>`;
        cap.title=lower[i];
        if(i===3)el.title='Ring shows the current 24-hour uptime cycle';
    });
}
const graphKinds={
    net:{title:'Network traffic',icon:'arrow-left-right',names:['Download','Upload'],fields:[1,2],colors:['#256aff','#0db49c']},
    disk:{title:'Disk I/O',icon:'hard-drive',names:['Read','Write'],fields:[3,4],colors:['#8354ea','#f59c37']},
    load:{title:'CPU & memory',icon:'activity',names:['CPU','Memory'],fields:[5,6],colors:['#256aff','#0db49c']}
};
function chart(key){
    const kind=graphKinds[key];
    return `<section class="surface graph" data-key="${key}"><div class="block-top"><h2>${icon(kind.icon,18)}${kind.title}</h2>
        <div class="chart-options">
          ${key==='net'?`${boot.auth?'<select aria-label="Network interface" class="nic"><option value="">All NICs</option></select>':''}
            <select aria-label="Network units" class="units"><option value="bytes">Bytes/s</option><option value="bits">Mbps</option></select>`:''}
          <select aria-label="${kind.title} history" class="range"><option value="60">Last minute</option><option value="300">Last 5 min</option><option value="900">Last 15 min</option></select>
        </div></div>
        <div class="legends"></div><div class="plot"></div><div class="totals"></div></section>`;
}
function nicSeries(samples,name) {
    let previous=null;
    return samples.map(row=>{
        const adapter=(row[7]||[]).find(a=>a[0]===name);
        const dt=previous?row[0]-previous[0]:0;
        const rate=i=>adapter && dt>0 && dt<=20 && adapter[i]>=previous[i] ? (adapter[i]-previous[i])/dt : null;
        const sample=[row[0],rate(1),rate(2)];
        previous=adapter?[row[0],adapter[1],adapter[2]]:null;
        return sample;
    });
}
function refreshNICs(select,adapters) {
    const saved=select.value||localStorage.getItem('ccp.nic')||'';
    const signature=JSON.stringify(adapters.map(a=>[a[0],a[3]]));
    if(select.dataset.signature===signature)return;
    select.dataset.signature=signature;
    const sorted=adapters.slice().sort((a,b)=>Number(b[3]==='up')-Number(a[3]==='up') || b[1]-a[1]);
    select.replaceChildren(new Option('All NICs',''), ...sorted.map(a=>new Option(a[0]+(a[3]==='down'?' (down)':''),a[0])));
    select.value=adapters.some(a=>a[0]===saved)?saved:'';
    select.title=select.value||'Aggregate network usage';
}
function draw(el,samples,m){
    const key=el.dataset.key, g=graphKinds[key], range=+$('.range',el).value;
    const adapter=$('.nic',el)?.value;
    const bits=$('.units',el)?.value==='bits';
    if(adapter){
        const nic=m.adapters?.find(a=>a[0]===adapter);
        m={...m,rxBytes:nic?.[1],txBytes:nic?.[2]};
        samples=nicSeries(samples,adapter);
    }
    const now=m.ts, rows=samples.filter(a=>a[0]>now-range && a[0]<=now);
    const values=rows.flatMap(a=>g.fields.map(f=>a[f])).filter(v=>v!=null);
    const pct=key==='load';
    const pretty=n=>n==null?'—':pct?Number(n).toFixed(1)+'%':bits?Number((n/125000).toFixed(3))+' Mbps':bytes(n)+'/s';
    const out=$('.plot',el),last=rows.at(-1)||[];
    $('.legends',el).innerHTML=g.names.map((name,i)=>`<span style="--accent:${g.colors[i]}"><i></i>${name} <b>${pretty(last[g.fields[i]])}</b></span>`).join('');
    $('.totals',el).innerHTML=key==='net'?`<span>Total received <b>${bytes(m.rxBytes)}</b></span><span>Total sent <b>${bytes(m.txBytes)}</b></span>`:
        key==='disk'?`<span>Total read <b>${bytes(m.diskReadBytes)}</b></span><span>Total written <b>${bytes(m.diskWriteBytes)}</b></span>`:
        `<span>CPU threads <b>${m.cores}</b></span><span>Available RAM <b>${bytes(m.memoryTotal-m.memoryUsed)}</b></span>`;
    const w=Math.max(216,out.clientWidth),h=out.clientHeight||160,L=bits?74:w<360?53:62,R=w-10,T=10,B=h-26;
    const peak=Math.max(1,...values);
    const scale=pct?100:bits?125000:Math.pow(1024,Math.floor(Math.log(peak)/Math.log(1024)));
    const unit=pct?'%':bits?'Mbps':['B/s','KB/s','MB/s','GB/s','TB/s'][Math.round(Math.log(scale)/Math.log(1024))];
    const base=10**Math.floor(Math.log10(peak/scale));
    const highest=pct?100:Math.max(bits?500:0,scale*base*([1,1.2,1.6,2,2.4,3.2,4,5,6,8,10].find(n=>n*base>=peak/scale)||10));
    const start=now-range;
    const x=t=>L+(R-L)*(t-start)/range, y=v=>B-(B-T)*v/highest;
    const opt={hour:'2-digit',minute:'2-digit',hour12:false,...(range===60?{second:'2-digit'}:{})};
    let html=`<svg width="100%" height="100%" viewBox="0 0 ${w} ${h}" role="img" aria-label="${g.title} over ${range} seconds">`;
    for(let j=0;j<=4;j++){
        const ypos=y(highest*j/4);
        html+=`<path d="M${L} ${ypos}H${R}" stroke="var(--grid)" stroke-dasharray="${j?'3 3':'0'}"/><text x="${L-9}" y="${ypos+3}" text-anchor="end">${+(highest/scale*j/4).toFixed(bits?3:2)}${j?' '+unit:''}</text>`;
    }
    const n=w<365?3:5;
    for(let j=0;j<n;j++){
        const t=start+j*range/(n-1);
        html+=`<text x="${x(t)}" y="${h-5}" text-anchor="${j===0?'start':j===n-1?'end':'middle'}">${fmt(t,opt)}</text>`;
    }
    g.fields.forEach((f,i)=>{
        const id=key+'-'+i;
        html+=`<defs><linearGradient id="${id}" x1="0" x2="0" y1="0" y2="1"><stop stop-color="${g.colors[i]}" stop-opacity=".23"/><stop offset="1" stop-color="${g.colors[i]}" stop-opacity=".015"/></linearGradient></defs>`;
        const segments=[];
        let seg=[];
        for(const row of rows) {
            if(row[f]==null || seg.length&&row[0]-seg.at(-1)[0]>20){if(seg.length)segments.push(seg);seg=[];}
            if(row[f]!=null)seg.push(row);
        }
        if(seg.length)segments.push(seg);
        for(const s of segments){
            const path=s.map((r,j)=>`${j?'L':'M'}${x(r[0]).toFixed(2)} ${y(r[f]).toFixed(2)}`).join(' ');
            html+=`<path d="${path} L${x(s.at(-1)[0])} ${B} L${x(s[0][0])} ${B} Z" fill="url(#${id})"/><path d="${path}" stroke-width="2" fill="none" stroke-linejoin="round" stroke-linecap="round" stroke="${g.colors[i]}"/><circle cx="${x(s.at(-1)[0])}" cy="${y(s.at(-1)[f])}" r="3" fill="${g.colors[i]}"/>`;
        }
    });
    out.innerHTML=html+'</svg><div class="chart-tip" hidden></div>'+(values.length?'':'<span class="sample-note">Waiting for counters…</span>');
    out.onpointermove=e=>{
        if(!rows.length)return;
        const dx=e.clientX-out.getBoundingClientRect().left;
        const row=rows.reduce((a,b)=>Math.abs(x(a[0])-dx)<Math.abs(x(b[0])-dx)?a:b);
        const tip=$('.chart-tip',out);tip.hidden=false;
        tip.style.left=Math.min(Math.max(0,dx-75),Math.max(0,w-164))+'px';
        tip.innerHTML=`<b>${fmt(row[0])}</b>`+g.names.map((nm,i)=>`<div>${nm} · ${pretty(row[g.fields[i]])}</div>`).join('');
    };
    out.onpointerleave=()=>$('.chart-tip',out).hidden=true;
}
const rowLink=(page,text)=>`<a class="more" href="#${page}">${text}${icon('chevron-right',14)}</a>`;
function events(rows){
    return rows.length?rows.map(row=>`<div class="record"><span class="mini-symbol">${icon('history',16)}</span><span class="record-name"><b>${esc(row.event)}</b><small>${esc(row.detail)}</small></span><small>${when(row.ts)}</small></div>`).join(''):
        `<div class="empty">${icon('history',26)}<span>${boot.auth?'Your latest changes will appear here.':'Set up an administrator to start managing your server.'}</span>${boot.auth?'':'<button class="btn setup-link">Set up admin</button>'}</div>`;
}
function details(rows){
    return `<div class="duo"><section class="surface activity-box"><div class="block-top"><h2>${icon('history')}Recent activity</h2>${rowLink('events','View all')}</div>${events(rows)}</section>
    <section class="surface activity-box"><div class="block-top"><h2>${icon('server')}System services</h2>${rowLink('services','Manage')}</div>
    <div class="service-status quiet">Checking services…</div></section></div>`;
}
function banner(){
    if(localStorage.getItem('ccp.hideTunnel'))return '';
    return `<section class="tunnel-strip">
        <img src="assets/cloud.svg" alt="" width="139" height="68">
        <div class="tunnel-copy"><h2>Cloudflare Tunnel &amp; domain routing</h2><p>Connect a website to your domain without opening inbound ports.</p></div>
        <a class="btn outline" href="#tunnel">Set up tunnel ${icon('arrow-right',15)}</a><button class="plain" aria-label="Dismiss tunnel banner">${icon('x',16)}</button>
    </section>`;
}
function alerts(m){
    const notes=[];
    if(!boot.auth)notes.push(['Administrator required','Create your account to unlock management.','settings']);
    else if(!boot.otp)notes.push(['Two-factor authentication is off','Protect your administrator account.','settings']);
    if(boot.temp)notes.push(['Temporary data directory','Use Start-Panel.cmd for permanent local data.','settings']);
    if(m.diskUsed/m.diskTotal>.85)notes.push(['Disk space is low',bytes(m.diskTotal-m.diskUsed)+' available on the system volume.','storage']);
    if(m.memoryUsed/m.memoryTotal>.9)notes.push(['High memory usage',bytes(m.memoryTotal-m.memoryUsed)+' available.','processes']);
    P.notices=notes;
    P.updateBell();
}
function isLive(ok){
    const el=$('#online');
    el.innerHTML='<i></i>'+(ok?'Connected':'Offline');el.classList.toggle('offline',!ok);
}
window.renderDashboard=async function(root,type) {
    const home=type==='dashboard',security=type==='traffic';
    const res=await api('dashboard');
    if(!root.isConnected)return;
    root.classList.add('overview');
    const pins=res.pinned?.length?`<section class="surface ccp-pins"><div class="block-top"><h2>${icon('blocks')}Pinned apps</h2>${rowLink('apps','App Store')}</div>
      <div class="row">${res.pinned.map(item=>`<a class="btn" href="#apps?id=${esc(item.id)}">${window.storeBadge(item,24)}${esc(item.name)}</a>`).join('')}</div></section>`:'';
    const certificates=boot.manage?`<a class="surface pad row" id="dashboard-ssl-alert" href="#ssl" hidden>${icon('circle-alert',18)}<b>SSL Certificates</b><span></span>${icon('arrow-right',16)}</a>`:'';
    root.innerHTML=(home?certificates+banner()+resources(res.counts)+pins:'')+ (res.warning?`<div class="surface empty">${icon('circle-alert',25)}${esc(res.warning)}</div>`:
        (!security?gauges():'')+`<div class="duo">${chart('net')}${chart(security?'load':'disk')}</div>`+
        (type==='monitor'?chart('load'):'')+
        (security?`<section class="surface activity-box"><div class="block-top"><h2>${icon('shield-check')}Authentication events</h2>${rowLink('events','All events')}</div><div id="auth-events"></div></section>`:''))+
        (home?details(res.events):'');
    $('.tunnel-strip button',root)?.addEventListener('click',()=>{localStorage.setItem('ccp.hideTunnel','1');$('.tunnel-strip',root).remove()});
    $('.setup-link',root)?.addEventListener('click',P.setup);
    if(home)api('summary').then(list=>{
        const area=$('.service-status',root);if(!area)return;
        area.innerHTML=list.slice(0,6).map(s=>`<div class="record"><span class="mini-symbol">${icon('box',16)}</span><b>${esc(s.name)}</b><span class="tag ${s.status==='active'?'green':''}">${esc(s.status)}</span></div>`).join('')||'No managed services detected.';
    }).catch(e=>$('.service-status',root).textContent=e.message);
    if(security)$('#auth-events',root).innerHTML=events((await api('events')).filter(x=>/login|signed|authentica|password/i.test(x.event)).slice(0,12));
    if(res.warning){ P.updateBell();isLive(false);return; }
    let m=res.metrics, samples=res.history, pending=false;
    const graphs=$$('.graph',root);
    const redraw=()=>graphs.forEach(el=>draw(el,samples,m));
    const iface=$('.nic',root),units=$('.units',root);
    units.value=localStorage.getItem('ccp.units')==='bits'?'bits':'bytes';
    units.onchange=()=>{localStorage.setItem('ccp.units',units.value);redraw()};
    if(iface)iface.onchange=()=>{
        iface.title=iface.value||'Aggregate network usage';
        localStorage.setItem('ccp.nic',iface.value);redraw();
    };
    const paint=()=>{
        if(iface)refreshNICs(iface,m.adapters||[]);
        $('#os').textContent=m.os;
        $('#host').textContent=m.hostname;
        updateGauges(root,m);redraw();alerts(m);isLive(true);
        const live=$('#live');
        if(live)live.title='Last sample '+fmt(m.ts);
    };
    graphs.forEach(el=>$('.range',el).onchange=redraw);
    paint();
    const observer=new ResizeObserver(redraw);
    observer.observe(root);
    async function poll(){
        if(!root.isConnected||pending||document.hidden||P.paused)return;
        pending=true;
        try {
            const data=await api('metrics');
            if (!root.isConnected)return;
            const gap=data.ts-m.ts;
            m=data;
            if(gap>20 || gap<0)samples=await api('history',{seconds:900});
            else if(gap)samples.push([m.ts,m.rxBps,m.txBps,m.readBps,m.writeBps,m.cpuPercent,100*m.memoryUsed/m.memoryTotal,m.adapters||[]]);
            samples=samples.filter(r=>r[0]>=m.ts-900);
            paint();
        }catch(e){if(root.isConnected)isLive(false)}
        finally{pending=false}
    }
    const timer=setInterval(poll,3000);
    document.addEventListener('visibilitychange',poll);
    root.dispose=()=>{clearInterval(timer);observer.disconnect();document.removeEventListener('visibilitychange',poll)};
};
P.events=events;
})();
