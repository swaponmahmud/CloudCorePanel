(() => {
'use strict';
const boot=JSON.parse(document.body.dataset.boot);
document.body.removeAttribute('data-boot');
const esc = text => String(text??'').replace(/[&<>"']/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const icon=(name,size=18)=>`<svg aria-hidden="true" class="ico" viewBox="0 0 24 24" width="${size}" height="${size}" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" fill="none" stroke-width="1.85">${window.CCPIcons[name]||window.CCPIcons.circle}</svg>`;
const $ = (sel,parent=document)=>parent.querySelector(sel);
const $$ = (sel,parent=document)=>Array.from(parent.querySelectorAll(sel));
const fmt=(ts,params={hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false})=>new Date(ts*1000).toLocaleString('en-GB',{timeZone:boot.tz,...params});
const when=ts=>fmt(ts,{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'});
function bytes(n,places=1) {
    if(n==null||!Number.isFinite(+n))return '—';
    const i=Math.min(5,Math.floor(Math.log(Math.max(1,n))/Math.log(1024)));
    return Number((n/1024**i).toFixed(i?places:0))+' '+['B','KB','MB','GB','TB','PB'][i];
}
const uptime=t=>`${Math.floor(t/86400)}d ${Math.floor(t%86400/3600)}h ${Math.floor(t%3600/60)}m`;
const onError=e=>toast(e.message,'error');
async function api(action,data={}) {
    const form=data instanceof FormData;
    const headers={'X-CSRF-Token':boot.csrf};
    if(!form)headers['Content-Type']='application/json';
    const r=await fetch('index.php?api='+encodeURIComponent(action),{headers,method:'POST',credentials:'same-origin',body:form?data:JSON.stringify(data)});
    const json=await r.json().catch(()=>({error:'Cannot read the response. Check the local server.'}));
    if((r.status===401 || r.status===403) && boot.auth) location.reload();
    if(!json.ok)throw Error(json.error||'Request failed.');
    return json.data;
}
function toast(text,type='success'){
    const el=document.createElement('div');
    el.className='toast '+(type==='error'?'bad':'');
    el.innerHTML=icon(type==='error'?'circle-alert':'circle-check',18)+`<span>${esc(text)}</span>`;
    $('#messages').append(el);
    setTimeout(()=>el.remove(),4200);
}
function modal(title,content,options={}){
    const box=document.createElement('dialog');
    box.className='dialog '+(options.wide?'wide':'');
    box.innerHTML=`<div class="dialog-head"><h2>${esc(title)}</h2><button type="button" class="plain close-dialog" aria-label="Close">${icon('x')}</button></div><div class="dialog-body">${content}</div>`;
    $('#overlay').append(box);
    $('.close-dialog',box).onclick=()=>box.close();
    box.addEventListener('close',()=>{options.onClose?.();box.remove()});
    box.addEventListener('click',e=>{if(e.target===box && e.clientX && !e.target.closest('form')){
        const a=box.getBoundingClientRect();if(e.clientX<a.left||e.clientX>a.right||e.clientY<a.top||e.clientY>a.bottom)box.close();
    }});
    box.showModal();
    $('input:not([type=hidden])',box)?.focus();
    return box;
}
function ask(title,label,value=null){
    const isPrompt=value!==null;
    return new Promise(resolve=>{
        const box=modal(title,`<form class="stack"><label>${esc(label)}${isPrompt?`<input class="input" name="val" value="${esc(value)}" required>`:''}</label>
            <div class="form-actions"><button type="button" class="btn cancel">Cancel</button><button type="submit" class="btn primary">${isPrompt?'Save':'Confirm'}</button></div></form>`,
            {onClose:()=>resolve(isPrompt?null:false)});
        $('.cancel',box).onclick=()=>box.close();
        $('form',box).onsubmit=e=>{e.preventDefault();resolve(isPrompt?$('input',box).value:true);box.close()};
        $('input',box)?.select();
    });
}
const navigation=[
    ['Overview',[
        ['dashboard','Dashboard','layout-dashboard'],['info','Server Info','server'],['terminal','Terminal','square-terminal'],
        ['monitor','Resource Monitor','activity'],['traffic','Traffic & Security','shield-check']]],
    ['Web & applications',[
        ['websites','Websites','globe'],['deploy','Deployments','cloud-upload'],['ssl','SSL Certificates','globe-lock'],['files','File Manager','folder-open'],['databases','Databases','database'],
        ['apps','App Store','blocks'],['logstats','Website Statistics','chart-no-axes-column'],
        ['git','Git Manager','git-branch'],['docker','Docker Manager','container'],['backups','Backups','hard-drive-download']]],
    ['Mail & network',[
        ['emails','Email Accounts','mail'],['mailserver','Mail Server','server-cog'],['ftp','FTP Accounts','folder-sync'],['ftpserver','FTPS Server','lock-keyhole'],['dns','DNS Manager','network'],['tunnel','Cloudflare','cloud']]],
    ['Administration',[
        ['users','Users','users'],['resellers','Resellers','briefcase-business'],['partners','Reseller Access','shield-user'],['services','System Services','boxes'],
        ['events','Activity Log','history'],['settings','Settings','settings']]]
];
const pages=Object.fromEntries(navigation.flatMap(x=>x[1]).concat([['processes','Processes','cpu'],['storage','Storage','hard-drive'],['network','Network Interfaces','ethernet-port']]).map(x=>[x[0],x]));
const brand=()=>`<a class="brand" href="#dashboard"><img src="assets/mark.svg" width="37" height="39" alt=""><span><b>${esc(boot.brand)}</b><small>CONTROL PANEL</small></span></a>`;
const navItem=([id,label,glyph])=>`<a href="#${id}" class="nav-item" data-route="${id}">${icon(glyph,17)}<span>${label}</span></a>`;
// Reject overlong pastes without silently truncating the password or splitting emoji.
const adminPasswordAttrs='minlength="6" pattern="[\\s\\S]{6,16}" title="Use 6–16 characters" placeholder="6–16 characters"';
function accountForm(setup){
    return `<form class="stack account-form">
        <p class="quiet">${setup?'Create a local administrator to manage websites, files and server settings.':'Sign in with your administrator or reseller account.'}</p>
        <label>Username<input class="input" name="username" required minlength="3" maxlength="32" autocomplete="username" placeholder="admin"></label>
        <label>Password${setup?' <span class="quiet">(6–16 characters)</span>':''}<input class="input" type="password" name="password" autocomplete="${setup?'new':'current'}-password" required ${setup?adminPasswordAttrs:'placeholder="Enter password"'}></label>
        ${setup?`<label>Confirm password<input class="input" type="password" name="repeat" autocomplete="new-password" ${adminPasswordAttrs} required></label>`:'<label>Authenticator code <span class="quiet">(if enabled)</span><input class="input" name="code" inputmode="numeric" autocomplete="one-time-code" maxlength="6"></label>'}
        <div class="inline-error" role="alert" hidden></div><button class="btn primary tall">${icon(setup?'user-plus':'log-in')} ${setup?'Create administrator':'Sign in'}</button>
    </form>`;
}
function bindAccount(parent,setup){
    const form=$('.account-form',parent);
    form.onsubmit=async e=>{
        e.preventDefault();
        const data=Object.fromEntries(new FormData(form)),err=$('.inline-error',form);
        err.hidden=true;
        $('button',form).disabled=true;
        try{
            if(setup && data.password!==data.repeat)throw Error('The passwords do not match.');
            delete data.repeat;
            await api(setup?'setup':'login',data);
            location.reload();
        }catch(e){ err.hidden=false;err.textContent=e.message; $('button',form).disabled=false; }
    };
}
function setup(){
    if(!boot.local)return toast('Use a loopback connection to set up the administrator.','error');
    const box=modal('Set up administrator',accountForm(true));
    bindAccount(box,true);
}
const authRequired=()=>{ if(boot.auth)return false; setup();return true; };
function signIn(){
    $('#app').innerHTML=`<main class="sign-in"><div class="sign-card">${brand()}<h1>${boot.first?'Local setup required':'Sign in'}</h1>
     ${boot.first?'<p class="quiet">Connect through a local SSH port forward to create the first administrator. See the installation guide.</p>':accountForm(false)}</div></main>`;
    if(!boot.first)bindAccount($('#app'),false);
}
function setTheme(theme){
    document.documentElement.dataset.theme=theme;
    localStorage.setItem('ccp.theme',theme);
    const button=$('#theme');
    if(button)button.innerHTML=icon(theme==='dark'?'sun':'moon',18);
}
function shell(){
    const menus=navigation.map(([section,items])=>`<section class="nav-group"><h3>${section}</h3>${items.map(navItem).join('')}</section>`).join('');
    $('#app').innerHTML=`<div id="shade"></div>
    <aside id="sidebar">
        ${brand()}
        <label class="nav-search">${icon('search',16)}<input aria-label="Search menu" type="search" placeholder="Search menu"><kbd>Ctrl K</kbd></label>
        <nav id="routes">${menus}<p id="no-routes" class="quiet" hidden>No matching menu</p></nav>
        <a class="nav-item fixed-settings" href="#settings">${icon('settings',17)} Settings <small>v${esc(boot.version)}</small></a>
    </aside>
    <div id="layout">
      <header class="bar">
        <button class="plain" id="menu" aria-label="Toggle navigation">${icon('panel-left',19)}</button>
        <div class="server-id"><span class="host-glyph">${icon('server',17)}</span><span><b id="host">${esc(boot.host)}</b><small id="os">${esc(boot.os)}</small></span></div>
        <span class="state-tag" id="online"><i></i>Connected</span>
        <div class="clock">${icon('clock-3',16)} <time></time> <span>${esc(boot.tz)}</span></div>
        <div class="bar-right">
            <button class="plain" id="refresh" aria-label="Refresh page data" title="Refresh">${icon('refresh-cw',17)}</button>
            <button class="plain" id="theme" aria-label="Switch theme" title="Switch theme"></button>
            <button class="plain" id="notice" aria-label="Notifications" title="Notifications">${icon('bell',18)}<i hidden></i></button>
            <div class="v-rule"></div>
            <button class="profile" id="profile"><span class="avatar">${boot.auth?esc(boot.username.slice(0,2).toUpperCase()):icon('user-round',17)}</span>
            <span class="name">${boot.auth?esc(boot.username):'Set up admin'}<small>${boot.auth?'Administrator':'Local preview'}</small></span>${icon('chevron-down',15)}</button>
        </div>
      </header>
      <main id="main"></main>
    </div>`;
    $('#routes [data-route=settings]').remove();
    const serverOffset=boot.time*1000-Date.now();
    const clock=()=>$('.clock time').textContent=fmt((Date.now()+serverOffset)/1000);
    setInterval(clock,1000);clock();
    setTheme(localStorage.getItem('ccp.theme')==='dark'?'dark':'light');
    $('#theme').onclick=()=>setTheme(document.documentElement.dataset.theme==='dark'?'light':'dark');
    $('#menu').onclick=()=>document.body.classList.toggle(innerWidth<=980?'show-sidebar':'compact');
    $('#shade').onclick=()=>document.body.classList.remove('show-sidebar');
    const search=$('.nav-search input');
    search.oninput=()=>{
        let total=0;
        $$('.nav-group').forEach(group=>{
            let count=0;
            $$('.nav-item',group).forEach(link=>{link.hidden=!link.textContent.toLowerCase().includes(search.value.toLowerCase().trim()); if(!link.hidden)count++});
            total+=count;group.hidden=!count;
        });
        $('#no-routes').hidden=!!total;
    };
    search.onkeydown=e=>{
        if(e.key==='Enter')$('#routes .nav-item:not([hidden])')?.click();
        if(e.key==='Escape'){search.value='';search.oninput();search.blur()}
    };
    document.addEventListener('keydown',e=>{
        if(e.key==='Escape')document.body.classList.remove('show-sidebar');
        if((e.ctrlKey||e.metaKey) && e.key.toLowerCase()==='k' && !$('dialog[open]')){
            e.preventDefault();document.body.classList.remove('compact');if(innerWidth<=980)document.body.classList.add('show-sidebar'); search.focus();
        }
    });
    $('#refresh').onclick=()=>window.Panel.route();
    const panel=window.Panel;
    panel.sslNotices=[];
    panel.updateBell=()=>{
        $('#notice i').hidden=!panel.notices?.length&&!panel.sslNotices.length;
        const banner=$('#dashboard-ssl-alert');
        if(!banner)return;
        banner.hidden=!panel.sslNotices.length;
        $('span',banner).textContent=panel.sslNotices[0]?.[1]||'';
    };
    if(boot.manage){
        let checking=false;
        const refreshCertificates=async()=>{
            if(checking||document.hidden)return;
            checking=true;
            try{
                const {alerts}=await api('ssl.alerts');
                panel.sslNotices=alerts.slice(0,6).map(message=>['SSL Certificates',message,'ssl']);
                if(alerts.length>6)panel.sslNotices.push(['SSL Certificates',String(alerts.length-6)+' more warnings. View all certificates.','ssl']);
                panel.updateBell();
            }catch(e){ /* Keep the last known certificate alerts while offline. */ }
            finally{checking=false}
        };
        refreshCertificates();
        setInterval(refreshCertificates,300000);
        document.addEventListener('visibilitychange',refreshCertificates);
    }
    $('#notice').onclick=()=>{
        const notes=[...panel.sslNotices,...(panel.notices||[])];
        const b=modal('Notifications',notes.length?notes.map(([title,desc,page])=>`<a class="note" href="#${page}">${icon('circle-alert',19)}<div><strong>${esc(title)}</strong><small>${esc(desc)}</small></div>${icon('chevron-right',16)}</a>`).join(''):'<p class="quiet">No current alerts.</p>');
        $$('a',b).forEach(a=>a.onclick=()=>b.close());
    };
    $('#profile').onclick=()=>{
        if(authRequired())return;
        const box=modal(boot.username,`<div class="stack"><a class="btn" href="#settings">${icon('settings')}Account settings</a><button class="btn" id="signout">${icon('log-out')}Sign out</button></div>`);
        $('a',box).onclick=()=>box.close();
        $('#signout',box).onclick=async()=>{try{await api('logout');location.reload()}catch(e){onError(e)}};
    };
    document.addEventListener('click',e=>{
        const a=e.target.closest('a[href^="#"]');
        if(!a)return;
        document.body.classList.remove('show-sidebar');
        if(a.hash===location.hash){e.preventDefault();window.Panel.route()}
    });
}
window.Panel={boot,csrf:boot.csrf,adminPasswordAttrs,escape:esc,icon,api,toast,modal,confirm:(a,b)=>ask(a,b),prompt:(a,b,v='')=>ask(a,b,v),$, $$,fmt,when,uptime,bytes,pages,shell,signIn,setup,authRequired,onError};
})();
