(() => {
'use strict';
const P=window.Panel;
const {boot,icon,escape:esc,$,$$,pages,authRequired,modal}=P;
let current=null;
const actions=[['websites','Website','globe'],['files','File or folder','folder-plus'],['databases','Database','database'],['dns','DNS record','network'],['emails','Email account','mail'],['backups','Backup','archive']];
function create(){
    if(authRequired())return;
    const d=modal('Create a resource',actions.map(([id,label,symbol])=>`<a class="note" href="#${id}">${icon(symbol)}<b>${label}</b>${icon('chevron-right',16)}</a>`).join(''));
    $$('a',d).forEach(a=>a.onclick=()=>d.close());
}
async function route(){
    const id=location.hash.slice(1).split('?')[0]||'dashboard';
    if(!Object.hasOwn(pages,id)){location.replace('#dashboard');return}
    if(!boot.auth && !['dashboard','tunnel'].includes(id)){
        history.replaceState({},'','#dashboard');
        if(!current || current.dataset.page!=='dashboard')route();
        P.setup(); return;
    }
    if(current?.dispose)current.dispose();
    $$('.nav-item').forEach(a=>a.classList.toggle('active',a.hash==='#'+id));
    const live=['dashboard','monitor','traffic'].includes(id);
    const title=pages[id][1];
    const shortcut=pages[({emails:'mailserver',ftp:'ftpserver',dns:'tunnel',resellers:'partners',websites:'deploy',deploy:'websites',logstats:'websites'})[id]];
    document.title=title+' · '+boot.brand+' Panel';
    const main=$('#main');
    main.innerHTML=`<div class="page-head"><h1>${title}</h1><div class="row">
        ${live?`<button id="live" class="${P.paused?'paused':''}" aria-label="Toggle live updates"><i class="live-dot"></i>${P.paused?'Paused':'Live'}</button>`:''}
        ${id==='dashboard'?`<button class="btn primary" id="create">${icon('plus',17)}Create ${icon('chevron-down',14)}</button>`:
        shortcut?`<a class="btn primary" href="#${shortcut[0]}">${icon(shortcut[2],16)} ${shortcut[1]}</a>`:
        `<a class="btn" href="#dashboard">${icon('layout-dashboard',15)} Dashboard</a>`}
    </div></div><div id="page"><div class="loading">${icon('loader-circle',23)}Loading…</div></div>`;
    const page=current=$('#page');page.dataset.page=id;
    window.scrollTo(0,0);
    if(live)$('#live').onclick=e=>{
        P.paused=!P.paused;e.currentTarget.classList.toggle('paused',P.paused);
        e.currentTarget.innerHTML='<i class="live-dot"></i>'+(P.paused?'Paused':'Live');
    };
    if(id==='dashboard')$('#create').onclick=create;
    try{
        if(live) await window.renderDashboard(page,id);
        else if(id==='deploy') await window.renderDeployments(page);
        else if(id==='apps') await window.renderStore(page);
        else if(id==='logstats') await window.renderLogStats(page);
        else if(id==='partners') await window.renderPartners(page);
        else if(id==='mailserver') await window.renderMail(page);
        else if(id==='ftpserver') await window.renderFTP(page);
        else if(id==='ssl') await window.renderSSL(page);
        else if(id==='tunnel') await window.renderCloudflare(page);
        else if(['websites','databases','emails','ftp','users','resellers','dns'].includes(id)) await window.renderHosting(page,id);
        else if(id==='files') await window.renderFiles(page,new URLSearchParams(location.hash.split('?')[1]).get('path')||'');
        else if(id==='backups') await window.renderBackups(page);
        else if(['git','docker'].includes(id))await window.renderTools(page,id);
        else await window.renderSystem(page,id);
    }catch(e){
        page.innerHTML=`<div class="surface empty">${icon('circle-alert',28)}<span>${esc(e.message)}</span><button class="btn retry">Try again</button></div>`;
        $('.retry',page).onclick=route;
    }
}
P.route=route;
if(!boot.auth && (!boot.first || !boot.local)){P.signIn();return}
if(boot.role==='reseller'){window.renderPartnerPortal();return}
P.shell();
window.addEventListener('hashchange',route);
route();
})();
