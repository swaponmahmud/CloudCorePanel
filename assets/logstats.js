(() => {
'use strict';
const {icon,escape:esc,$,bytes}=window.Panel;
const number=n=>n.toLocaleString('en-US');
const share=(count,total)=>Math.round(1000*count/total)/10;
const codes=['Informational','Success','Redirect','Client error','Server error'];
const entry=/^\S+\s+\S+\s+\S+\s+\[\d{1,2}\/[A-Za-z]{3}\/\d{4}:\d\d:\d\d:\d\d [+-]\d{4}\]\s+"(?:[A-Z_-]+ (\S+) HTTP\/\d+(?:\.\d+)?|-)"\s+([1-5]\d\d)\s+(\d+|-)(?:\s|$)/;

function demo(){
    return [['/',200,8910,72],['/docs',200,7345,44],['/logo.svg',304,0,32],['/products',200,9608,29],
        ['/pricing',200,9732,19],['/docs',301,75,15],['/blog',200,9873,12],['/favicon.ico',404,322,9],
        ['/api/orders',503,752,4],['/account',403,112,3]].map(([path,status,size,n])=>
        `example.test - - [10/Jan/2026:13:55:36 +0000] "GET ${path} HTTP/1.1" ${status} ${size}\n`.repeat(n)).join('');
}
function safePath(target=''){
    const path=target.split(/[?#]/,1)[0];
    if(!path.startsWith('/')||path.startsWith('//'))return '[other requests]';
    if(/(?:\d{1,3}\.){3}\d{1,3}|:|%3a|%2e|%3f|\\|[\x00-\x1f\u202a-\u202e\u2066-\u2069]/i.test(path))return '[hidden path]';
    return path;
}
async function analyze(text,groups,active){
    const paths=new Map(),classes=groups.map(g=>({...g,count:0}));
    let total=0,size=0,client=0,server=0,skipped=0,unknown=0,nextYield=262144;
    for(let start=0;start<text.length;){
        if(start>=nextYield){
            await new Promise(resolve=>setTimeout(resolve,0));
            if(!active())return;
            nextYield=start+262144;
        }
        let end=text.indexOf('\n',start);
        if(end<0)end=text.length;
        const line=text.slice(start,end).trim();
        start=end+1;
        if(!line)continue;
        const match=line.length<=65536&&entry.exec(line);
        if(!match){skipped++;continue}
        const [,target,status,length]=match,code=+status,sent=length==='-'?0:+length;
        const group=classes.find(g=>code>=g.min&&code<=g.max);
        if(!group||!Number.isSafeInteger(size+sent)){skipped++;continue}
        total++;
        size+=sent;
        if(length==='-')unknown++;
        if(code>=500)server++;
        else if(code>=400)client++;
        group.count++;
        const path=safePath(target);
        paths.set(path,(paths.get(path)||0)+1);
    }
    const top=Array.from(paths).sort((a,b)=>b[1]-a[1]).slice(0,10);
    return {total,size,client,server,classes,top,skipped,unknown};
}
function report(data){
    const {total,size,client,server,classes,top,unknown}=data;
    const metric=(title,value,detail,symbol)=>`<div class="surface ls-metric">
        <span>${icon(symbol,16)}${title}</span><strong>${value}</strong><small>${detail}</small></div>`;
    return `<div class="ls-overview">
        ${metric('Requests',number(total),'Valid log entries','activity')}
        ${metric('Response bytes',bytes(size),number(size)+' bytes reported','arrow-up-from-line')}
        ${metric('Client errors',number(client),'4xx · '+share(client,total)+'%','circle-alert')}
        ${metric('Server errors',number(server),'5xx · '+share(server,total)+'%','server-crash')}
    </div>
    <div class="ls-analysis">
        <section class="surface ls-classes">
            <div class="block-top"><h2>${icon('chart-no-axes-column')}Response codes</h2></div>
            ${classes.map(g=>{
                const i=Math.floor(g.min/100)-1,pct=share(g.count,total);
                return `<div class="ls-group ls-c${i}"><div><b>${esc(g.label)}</b> ${esc(codes[i])}
                    <strong>${number(g.count)}</strong><span>${pct}%</span></div>
                    <div class="ls-track"><i style="width:${pct}%"></i></div></div>`;
            }).join('')}
        </section>
        <section class="surface ls-paths">
            <div class="block-top"><h2>${icon('globe')}Top paths</h2><small>By request count</small></div>
            <table><thead><tr><th>Path</th><th>Requests</th><th>Share</th></tr></thead>
            <tbody>${top.map(([path,count])=>`<tr><td><code dir="ltr">${esc(path)}</code></td>
                <td>${number(count)}</td><td>${share(count,total)}%</td></tr>`).join('')}</tbody></table>
        </section>
    </div>
    ${unknown?`<p class="quiet">Response size was missing for ${number(unknown)} ${unknown===1?'request':'requests'}. The total includes only reported bytes.</p>`:''}`;
}
window.renderLogStats=function(root){
    const groups=[1,2,3,4,5].map(n=>({min:n*100,max:n*100+99,label:n+'xx'}));
    if(!root.isConnected)return;
    root.classList.add('stack','ls-page');
    const max=20;
    root.innerHTML=`<section class="surface ls-intro">
        <div><h2>Analyze an access log</h2>
        <p>Use an Apache or Nginx access log in common or combined format.</p></div>
        <div class="ls-private">${icon('shield-check',16)}Local analysis only</div>
        <div class="ls-drop" data-drop>
            ${icon('file-text',31)}<div><h3>Drop a log file here</h3>
            <p>Plain text · Up to ${max} MiB</p></div>
            <div class="row"><button class="btn primary" data-choose>${icon('folder-open',16)}Choose file</button>
            <button class="btn" data-demo>${icon('eye',16)}View sample</button></div>
            <input type="file" hidden data-file>
        </div>
        <p>Files stay in your browser. Reports omit client addresses and query strings.</p>
    </section>
    <div class="row ls-result" data-result hidden><span role="status"></span><button class="btn" data-clear>${icon('x',14)}Clear</button></div>
    <div class="stack" data-report></div>`;
    const file=$('[data-file]',root),drop=$('[data-drop]',root),output=$('[data-report]',root);
    const result=$('[data-result]',root),status=$('[role=status]',root);
    let generation=0;
    const reset=()=>{
        generation++;
        result.hidden=true;
        file.value='';
        output.innerHTML='';
        status.textContent='';
    };
    root.dispose=reset;
    async function run(files,sample=false){
        const picked=files?.[0],count=files?.length;
        reset();
        const id=generation,active=()=>id===generation&&root.isConnected;
        result.hidden=false;
        if(!sample&&(count!==1||!picked)){status.textContent='Choose one plain text access log.';return}
        if(!sample&&picked.size>max*1048576){status.textContent=`This file exceeds ${max} MiB. Choose a smaller log.`;return}
        status.textContent='Reading log in this browser…';
        try{
            const text=sample?demo():await picked.text();
            if(!active())return;
            const data=await analyze(text,groups,active);
            if(!active())return;
            if(!data.total){
                status.textContent=data.skipped?'No valid requests found. Check the log format and extract compressed files first.':'The file is empty.';
                return;
            }
            status.innerHTML=`<b>${sample?'Sample data':'Local file'}</b> · ${number(data.total)} valid ${data.total===1?'request':'requests'}`+
                (data.skipped?` · ${number(data.skipped)} malformed or unsupported ${data.skipped===1?'line':'lines'} skipped`:'');
            output.innerHTML=report(data);
        }catch{
            if(active())status.textContent='Unable to read this file. Choose a plain text access log and try again.';
        }
    }
    $('[data-choose]',root).onclick=()=>file.click();
    $('[data-demo]',root).onclick=()=>run(null,true);
    $('[data-clear]',root).onclick=reset;
    file.onchange=()=>run(file.files);
    drop.ondragover=e=>{e.preventDefault();drop.classList.add('ls-hover')};
    drop.ondragleave=()=>drop.classList.remove('ls-hover');
    drop.ondrop=e=>{
        e.preventDefault();
        drop.classList.remove('ls-hover');
        run(e.dataTransfer.files);
    };
};
})();
