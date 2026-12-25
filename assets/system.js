(() => {
'use strict';
const P=window.Panel;
const {boot,icon,escape:esc,api,when,bytes,uptime,$,$$,toast,modal,onError}=P;
const heading=(glyph,text)=>`<div class="block-top"><h2>${icon(glyph)}${esc(text)}</h2></div>`;
function info(title,glyph,pairs,footer=''){
    return `<section class="surface pad">${heading(glyph,title)}<dl class="info-list">${pairs.map(([a,b])=>`<div><dt>${esc(a)}</dt><dd>${esc(b)}</dd></div>`).join('')}</dl>${footer}</section>`;
}
function sheet(root,labels,items,fn,description=''){
    root.innerHTML=`<div class="surface"><div class="sheet-tools row">
      <input class="input" type="search" placeholder="Search entries" aria-label="Search entries">
      <span class="quiet"></span></div>
      <div class="sheet-wrap"><table class="sheet"><thead><tr>${labels.map(t=>`<th>${esc(t)}</th>`).join('')}</tr></thead>
      <tbody></tbody></table></div>${description?`<p class="quiet pad">${esc(description)}</p>`:''}</div>`;
    const search=$('input',root);
    search.oninput=()=>{
        const term=search.value.trim().toLowerCase();
        const rows=items.filter(item=>Object.values(item).join(' ').toLowerCase().includes(term));
        $('.sheet-tools span',root).textContent=`${rows.length} ${rows.length===1?'entry':'entries'}`;
        $('tbody',root).innerHTML=rows.map(r=>'<tr>'+fn(r).map(cell=>'<td>'+cell+'</td>').join('')+'</tr>').join('')||
            `<tr><td colspan="${labels.length}"><div class="empty">No entries found.</div></td></tr>`;
    };
    search.oninput();
}
function terminal(root){
    const commands=['hostname','uptime','uname','date','php -v','free','df','ps','services','network','metrics','ls','clear','help'];
    root.innerHTML=`<div class="stack"><section class="surface pad stack">${heading('square-terminal','Diagnostic console')}
        <p class="quiet">Read-only commands run against this host. Select a shortcut or enter help to see available diagnostics.</p>
        <div class="row">${commands.slice(0,12).map(c=>`<button class="btn" data-cmd="${c}">${c}</button>`).join('')}</div></section>
        <section class="terminal"><pre>${esc(boot.brand)} Panel · ${esc(boot.host)}\n</pre>
        <form class="row"><span>${esc(boot.username)} $</span><input aria-label="Diagnostic command" autocomplete="off" spellcheck="false"></form></section></div>`;
    const input=$('input',root),out=$('pre',root),form=$('form',root);
    const history=[];let idx=0;
    async function run(cmd){
        if(!cmd||input.disabled)return;
        history.push(cmd);idx=history.length;
        input.value='';input.disabled=true;
        out.textContent+=boot.username+' $ '+cmd+'\n';
        try{
            if(cmd==='clear')out.textContent='';
            else if(cmd==='help')out.textContent+=commands.join('  ·  ')+'\n';
            else out.textContent+=(await api('terminal',{command:cmd})).output+'\n';
        }catch(e){out.textContent+=e.message+'\n'}
        input.disabled=false;input.focus();input.scrollIntoView({block:'nearest'});
    }
    form.onsubmit=e=>{e.preventDefault();run(input.value.trim())};
    input.onkeydown=e=>{if(['ArrowUp','ArrowDown'].includes(e.key)){e.preventDefault();idx=Math.max(0,Math.min(history.length,idx+(e.key==='ArrowUp'?-1:1)));input.value=history[idx]||''}};
    $$('[data-cmd]',root).forEach(b=>b.onclick=()=>run(b.dataset.cmd));
    input.focus();
}
function preferences(root,d){
    root.innerHTML=`<div class="stack"><div class="split">
    <form class="surface pad stack" id="brand-form">${heading('settings','Panel preferences')}
        <label>Brand name<input class="input" value="${esc(boot.brand)}" name="brand" maxlength="26" required></label>
        <label>Server clock<select class="input" name="tz">${d.timezones.map(t=>`<option ${t===boot.tz?'selected':''}>${esc(t)}</option>`).join('')}</select></label>
        <label><input type="checkbox" name="banner" ${localStorage.getItem('ccp.hideTunnel')?'':'checked'}> Show tunnel setup on dashboard</label>
        <div><button class="btn primary">Save preferences</button></div>
    </form>
    <form class="surface pad stack" id="pass-form">${heading('lock-keyhole','Change password')}
        <label>Current password<input class="input" type="password" name="password" autocomplete="current-password" required></label>
        <label>New password <span class="quiet">(6–16 characters)</span><input class="input" type="password" ${P.adminPasswordAttrs} name="newPassword" autocomplete="new-password" required></label>
        <label>Confirm new password<input class="input" type="password" ${P.adminPasswordAttrs} name="repeat" autocomplete="new-password" required></label>
        <div><button class="btn">Change password</button></div>
    </form></div>
    <section class="surface pad stack">
       ${heading('shield-check','Two-factor authentication')}
       <p class="quiet">${boot.otp?'Enabled for this administrator.':'Use a six-digit code from an authenticator app when signing in.'}</p>
       <div><button class="btn" id="otp">${boot.otp?'Disable':'Enable'} 2FA</button></div>
    </section>
    ${info('Installation','server',[['Panel version',boot.version],['Private storage',d.storage],['Server actions',boot.manage?'Managed Ubuntu agent':'Host monitoring only'],['Session','Expires after 60 minutes of inactivity']],
        boot.temp?'<div class="inline-error">This session uses temporary data. Launch Start-Panel.cmd for permanent local storage.</div>':'')}
    </div>`;
    for(const id of ['brand-form','pass-form']){
        const form=$('#'+id,root);
        form.onsubmit=async e=>{
            e.preventDefault();
            const data=Object.fromEntries(new FormData(form));
            try{
                if(id==='pass-form'){
                    if(data.repeat!==data.newPassword)throw Error('New passwords do not match.');
                    await api('password',data);
                }else{
                    await api('config',data);
                    if(data.banner)localStorage.removeItem('ccp.hideTunnel');else localStorage.setItem('ccp.hideTunnel','1');
                }
                location.reload();
            }catch(e){onError(e)}
        };
    }
    $('#otp',root).onclick=()=>{
        const code='<label>Authenticator code<input required class="input" name="code" pattern="[0-9]{6}" inputmode="numeric" autocomplete="one-time-code"></label>';
        const dlg=modal('Two-factor authentication',`<form class="stack"><label>Current password<input type="password" name="password" class="input" autocomplete="current-password" required></label>
            ${boot.otp?code:''}<div class="inline-error" hidden></div><button class="btn primary">${boot.otp?'Disable 2FA':'Set up authenticator'}</button></form>`);
        const form=$('form',dlg);
        let stage=boot.otp?'disable':'start';
        form.onsubmit=async e=>{
            e.preventDefault();
            try{
                const response=await api('otp.'+stage,Object.fromEntries(new FormData(form)));
                if(stage==='start'){
                    form.innerHTML=`<p>Enter the key below in your authenticator app as a time-based key. Keep the key private.</p><div class="secret">${esc(response.secret)}</div>${code}<div class="inline-error" hidden></div><button class="btn primary">Verify and enable</button>`;
                    stage='enable';
                }else location.reload();
            }catch(e){const err=$('.inline-error',form);err.hidden=false;err.textContent=e.message}
        };
    };
}
window.renderSystem=async function(root,id){
    if(id==='terminal')return terminal(root);
    if(['settings','info'].includes(id)){
        const d=await api('info'),m=d.metrics;
        if(id==='settings')return preferences(root,d);
        const env=info('Runtime','blocks',[['PHP version',d.php],['SQLite version',d.sqlite],['PHP memory limit',d.memory],['Upload limit',d.upload],['Extensions',d.extensions.length]]);
        root.innerHTML=`<div class="duo">
            ${info('Host','server',[['Hostname',m.hostname],['Operating system',m.os],['Kernel',m.kernel],['Uptime',uptime(m.uptimeSeconds)],['Last boot',when(m.ts-m.uptimeSeconds)]])}
            ${info('Hardware','cpu',[['Processor',m.cpuModel],['Logical CPUs',m.cores],['Physical memory',bytes(m.memoryTotal)],['System volume',bytes(m.diskTotal)],['Free disk space',bytes(m.diskTotal-m.diskUsed)]])}
            ${env}
            ${info('Monitoring','activity',[['CPU',m.cpuPercent+'%'],['System load',m.load.length?m.load.map(x=>x.toFixed(2)).join(' / '):'Not reported by Windows'],['Memory used',bytes(m.memoryUsed)],['Data received',bytes(m.rxBytes)],['Data sent',bytes(m.txBytes)]],'<div class="row"><a class="btn" href="#network">Network</a><a class="btn" href="#storage">Storage</a><a class="btn" href="#processes">Processes</a></div>')}
        </div>`;
        return;
    }
    const items=await api(id);
    switch(id){
    case 'events':
        sheet(root,['Time','Action','Details'],items,r=>[when(r.ts),esc(r.event),esc(r.detail)],'Showing up to 500 recent events.');break;
    case 'processes':
        sheet(root,['Process','PID','Memory',boot.os==='Windows'?'Threads':'CPU'],items,r=>[esc(r.name),esc(r.pid),bytes(r.memoryBytes),esc(r.threads??(r.cpuPercent==null?'—':r.cpuPercent+'%'))],'Memory values may be unavailable for protected system processes.');break;
    case 'network':
        sheet(root,['Interface','State','Received','Sent'],items,r=>[esc(r.name),`<span class="tag ${r.state==='up'?'green':''}">${esc(r.state)}</span>`,bytes(r.rxBytes),bytes(r.txBytes)]);break;
    case 'storage':
        sheet(root,['Volume','Mount','Format','Used','Free','Total','Usage'],items,r=>[esc(r.device),esc(r.mount),esc(r.filesystem),bytes(r.used),bytes(r.free),bytes(r.total),r.total?Math.round(100*r.used/r.total)+'%':'—']);break;
    case 'services':
        sheet(root,['Service','State','Type','Action'],items,r=>[esc(r.name),`<span class="tag ${r.status==='active'?'green':''}">${esc(r.status)}</span>`,esc(r.kind||'Service'),
            boot.manage&&r.restartable?`<button class="btn" data-restart="${esc(r.name)}">Restart</button>`:'Read-only'],'Restart controls are limited to approved services on managed Ubuntu hosts.');
        root.onclick=async e=>{
            const btn=e.target.closest('[data-restart]');
            if(!btn)return;
            const name=btn.dataset.restart;
            if(!await P.confirm('Restart '+name+'?','Active requests may be interrupted.'))return;
            btn.disabled=true;
            try{await api('service.restart',{name});toast('Service restarted');await P.route()}catch(e){onError(e);btn.disabled=false}
        };break;
    }
};
})();
