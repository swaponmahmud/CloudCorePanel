(() => {
'use strict';
const P=window.Panel;
const {api,icon,escape:esc,$,$$,toast,modal}=P;
const verbs={install:'Install',update:'Update',remove:'Uninstall',refresh:'Update app list'};
const visual={
    Web:['#2364d6','globe'], PHP:['#6767af','file-code'], Databases:['#087e9a','database'],
    Security:['#177c67','shield-check'], Tools:['#56657d','wrench'], Backup:['#396dc1','database-backup'],
    Network:['#167eac','network']
};
const marks={
    nginx:['#07864b','N'], apache:['#bc3362','A'], mariadb:['#15647d','M'],
    redis:['#cb4141','layers'], phpmyadmin:['#20639c','database-zap'], 'pure-ftpd':['#157eab','folder-sync'],
    ffmpeg:['#078348','FF'], postgresql:['#386591','PG'], 's3-storage':['#ad5219','S3'],
    nodejs:['#44803e','JS'], 'google-drive':['#2176ca','cloud-upload'], 'python-manager':['#3d71a4','Py'],
    memcached:['#17817e','memory-stick'], 'log-analyzer':['#3862c3','chart-no-axes-column'],
    fail2ban:['#ad4531','shield-alert'], java:['#b35923','J'], migration:['#396dc1','folder-sync'],
    'ftp-storage':['#02788d','folder-input'], rabbitmq:['#c35904','RQ'],
    ddns:['#4c6fba','globe-lock'], benchmark:['#5b61b0','gauge'], 'linux-tools':['#4b6176','square-terminal'],
    'nginx-firewall':['#07864b','shield'], 'server-benchmark':['#5c4fcc','cpu']
};
const fallback=['#3064d2','package'];
function badge(item,size=38){
    const [color,mark]=Object.hasOwn(marks,item.id)?marks[item.id]:
        /^php-?\d/i.test(item.id)?['#6566a8','php']:visual[item.category]||fallback;
    const symbol=mark==='php'?'<em>php</em>':mark.length<3?esc(mark):icon(mark,Math.round(size*.55));
    return `<span class="ccs-mark" aria-hidden="true" style="--ccs-bg:${color};--ccs-size:${Number(size)}px">${symbol}</span>`;
}
window.storeBadge=badge;
const star=filled=>`<svg class="ico" aria-hidden="true" width="17" height="17" viewBox="0 0 24 24" fill="${filled?'currentColor':'none'}" stroke="currentColor" stroke-linejoin="round" stroke-width="1.8"><path d="m12 2.6 2.9 6 6.6.9-4.8 4.6 1.1 6.6-5.8-3.1-5.8 3.1 1.1-6.6-4.8-4.6 6.6-.9Z"/></svg>`;
const sourceLink=item=>/^https:\/\//i.test(item.url||'')?
    `<a class="btn" href="${esc(item.url)}" rel="noopener noreferrer" target="_blank">Official source${icon('external-link',14)}</a>`:'';
const platforms=item=>item.platforms.join(' · ');
const allowed=(item,verb)=>item.local&&item.actions.includes(verb);
const versions=item=>item.local&&(item.installed||item.detected);
const plural=n=>n===1?'app':'apps';
const featured=['nginx','apache','mariadb','redis','nodejs','python-manager','google-drive','phpmyadmin','pure-ftpd','ffmpeg'];
function order(item){
    const rank=!item.local?5:item.upgradable?0:item.installed?1:allowed(item,'install')?2:item.detected?3:4;
    const index=featured.indexOf(item.id);
    return rank*100+(index<0?99:index);
}
function status(item,ready){
    if(!item.local)return [platforms(item),'quiet'];
    if(item.installed)return item.upgradable?['Update available','amber']:['Installed','green'];
    if(item.detected)return ['Detected','green'];
    if(allowed(item,'install'))return ['Available','blue'];
    return ready?['Restricted','quiet']:['Catalog only','quiet'];
}
const filters=[
    ['all','All apps',()=>true],
    ['installed','Installed',item=>!!versions(item)],
    ['updates','Updates',item=>item.local&&item.upgradable],
    ['available','Can install',item=>allowed(item,'install')],
    ['pinned','Pinned',item=>item.pinned]
];

window.renderStore=async function(root){
    let snapshot,items=[],job,timer,dialog,disposed=false,locked=false,syncing=false;
    let tab='all',category='',query='',sort='catalog',page=1,limit=10,hiddenJob=null,pollError='',allPlatforms=false;
    const alive=()=>!disposed&&root.isConnected;
    const busy=()=>locked||syncing||job?.state==='running';
    const windows=()=>/^windows/i.test(snapshot.os||P.boot.os);
    const pendingPins=new Set();
    const getItem=id=>items.find(item=>item.id===id);
    const inScope=item=>allPlatforms||item.local;
    const requested=new URLSearchParams(location.hash.split('?')[1]).get('id');
    const dismissLink=()=>{
        if(alive()&&requested&&location.hash.startsWith('#apps?'))history.replaceState(null,'','#apps');
    };
    root.dispose=()=>{
        disposed=true;
        clearTimeout(timer);
        if(dialog?.open)dialog.close();
    };
    function show(title,body,wide=false){
        if(dialog?.open)dialog.close();
        const box=modal(title,body,{wide,onClose:dismissLink});
        dialog=box;
        $$('a[href^="#"]',box).forEach(a=>a.onclick=()=>box.close());
        return box;
    }
    function unavailable(){
        if(windows()){
            const box=show('Windows App Store',`<div class="stack ccs-details">
                <p>${esc(snapshot.warning||'Run Start-Panel.cmd on this computer and verify that Python 3 is available.')}</p>
                <p>Portable apps use the private panel folder. Laragon and system installations stay separate. See <b>APP-STORE.md</b> in the project.</p>
                <div class="form-actions"><a href="#info" class="btn">Server Info ${icon('arrow-right',14)}</a>
                <button class="btn primary" data-ccs-reload>Recheck host</button></div></div>`);
            $('[data-ccs-reload]',box).onclick=()=>{box.close();reload()};
            return;
        }
        const box=show('Set up the Ubuntu App Store',`<div class="stack ccs-details">
            <p>${esc(snapshot.warning||'Package operations require the managed Ubuntu agent on this host.')}</p>
            <ol class="ccs-steps">
                <li>Use a dedicated Ubuntu 22.04 or 24.04 server. Back up its data and check for existing hosting tools before enabling changes.</li>
                <li>Follow <b>APP-STORE.md</b> and <b>STORE-UBUNTU.md</b> in the project. Install <code>python3-apt</code> and the matching root-owned agent files.</li>
                <li>Configure the root-owned <code>/etc/cloud-core-store/enabled</code> file, then enable <code>CCP_MANAGE=1</code> and <code>CCP_STORE=1</code> for the PHP service.</li>
                <li>Restart the PHP service and reload this page on that server. Check the proposed package changes before confirming.</li>
            </ol>
            <div class="form-actions"><a href="#info" class="btn">Server Info ${icon('arrow-right',14)}</a>
            <button class="btn primary" data-ccs-reload>Recheck host</button></div>
        </div>`,true);
        $('[data-ccs-reload]',box).onclick=()=>{box.close();reload()};
    }
    function pinButton(item){
        const label=item.pinned?'Unpin from dashboard':'Pin to dashboard';
        return `<button type="button" class="plain ccs-pin" aria-label="${label} · ${esc(item.name)}" title="${label}" aria-pressed="${!!item.pinned}" data-pin="${esc(item.id)}" ${pendingPins.has(item.id)?'disabled':''}>${star(item.pinned)}</button>`;
    }
    function actions(item,detail=false){
        return ['install','update','remove'].filter(v=>allowed(item,v)).map(v=>{
            const remove=v==='remove',title=verbs[v]+' '+item.name;
            const label=v==='update'&&item.checkUpdate?'Check update':!remove?verbs[v]:detail?verbs[v]:icon('trash-2',15);
            return `<button type="button" class="btn ${remove?'ccs-remove':'primary'}" title="${esc(title)}" aria-label="${esc(title)}" data-verb="${v}" data-id="${esc(item.id)}" ${busy()?'disabled':''}>${label}</button>`;
        }).join('');
    }
    function details(item){
        const [label,tone]=status(item,snapshot.ready);
        const info=[
            ['Category',item.category],['Publisher',item.publisher],['Platforms',platforms(item)],
            ['Package',item.package],['Installed version',item.local&&item.installed],
            ['Detected locally',item.local&&item.detected],['Available version',item.local&&item.candidate],['Install location',item.local&&item.path]
        ].filter(([,value])=>value);
        const note=item.local?(item.blocked||(!snapshot.ready&&snapshot.warning)):'Manage this package from Cloud Core Panel on '+platforms(item)+'.';
        const box=show(item.name,`<div class="stack ccs-details">
            <div class="ccs-identity">${badge(item,50)}<div>
                <span class="ccs-status ccs-${tone}">${esc(label)}</span>
                <p>${esc(item.description)}</p></div>${pinButton(item)}</div>
            <dl class="info-list">${info.map(([key,value])=>`<div><dt>${key}</dt><dd>${esc(value)}</dd></div>`).join('')}</dl>
            ${item.note?`<p>${esc(item.note)}</p>`:''}
            ${note?`<div class="ccs-notice">${icon('info',16)}<span>${esc(note)}</span></div>`:''}
            ${item.local&&item.removeBlocked?`<div class="ccs-notice">${icon('lock',16)}<span>${typeof item.removeBlocked==='string'?esc(item.removeBlocked):'Uninstall is restricted for this package.'}</span></div>`:''}
            <div class="form-actions">${sourceLink(item)}
                ${item.local&&!snapshot.ready?'<button type="button" class="btn primary" data-setup>Setup help</button>':''}
                ${actions(item,true)}</div>
        </div>`,true);
        box.addEventListener('click',clickAction);
    }
    function line(item){
        const [label,tone]=status(item,snapshot.ready);
        const version=versions(item)||(allowed(item,'install')?item.candidate:'');
        const controls=item.local?actions(item):sourceLink(item);
        return `<tr>
            <td class="ccs-app"><button data-info="${esc(item.id)}" class="ccs-identity">
                ${badge(item)}<span><b>${esc(item.name)}</b><small>${esc(item.publisher||item.category)}</small></span>
            </button></td>
            <td class="ccs-description">${esc(item.description)}</td>
            <td class="ccs-state"><span class="ccs-status ccs-${tone}">${esc(label)}</span>
                ${version?`<small title="${esc(version)}">${esc(version)}</small>`:''}</td>
            <td class="ccs-home">${pinButton(item)}</td>
            <td class="ccs-actions"><div>${controls||`<button type="button" class="btn ccs-detail-btn" data-info="${esc(item.id)}">Details${icon('chevron-right',14)}</button>`}</div></td>
        </tr>`;
    }
    function renderTabs(){
        $('[data-tabs]',root).innerHTML=filters.map(([id,label,match])=>{
            const count=items.filter(i=>inScope(i)&&match(i)).length;
            return `<button type="button" data-tab="${id}" aria-pressed="${id===tab}">
                ${id==='pinned'?star(false):''}${label}<span>${count}</span></button>`;
        }).join('');
    }
    function renderList(){
        const match=filters.find(f=>f[0]===tab)[2];
        const words=query.toLowerCase().trim().split(/\s+/).filter(Boolean);
        const matches=items.filter(i=>{
            if(!match(i)||(category&&i.category!==category))return false;
            if(!words.length)return true;
            const text=[i.name,i.category,i.publisher,i.package,i.description,...i.platforms].join(' ').toLowerCase();
            return words.every(word=>text.includes(word));
        });
        const list=matches.filter(inScope);
        if(sort==='name')list.sort((a,b)=>a.name.localeCompare(b.name,'en',{numeric:true}));
        if(sort==='category')list.sort((a,b)=>a.category.localeCompare(b.category)||a.name.localeCompare(b.name,'en',{numeric:true}));
        if(sort==='catalog')list.sort((a,b)=>order(a)-order(b));
        const pages=Math.max(1,Math.ceil(list.length/limit));
        page=Math.min(page,pages);
        const start=(page-1)*limit,rows=list.slice(start,start+limit);
        const content=$('[data-content]',root);
        if(rows.length){
            content.innerHTML=`<table class="ccs-table"><thead><tr>
                <th>Application</th><th>Description</th><th>Status</th><th>Pin</th><th>Actions</th>
                </tr></thead><tbody>${rows.map(line).join('')}</tbody></table>`;
        }else{
            const elsewhere=matches.length>0;
            const reason=elsewhere?`${matches.length} matching ${plural(matches.length)} on another platform.`:
                words.length||category?'Try a different name or category.':
                tab==='pinned'?'Select the star beside an app to pin it to your dashboard.':
                !snapshot.ready?'Review the setup instructions to check package availability.':
                tab==='updates'?'Use Update app list to check for new releases.':'Try a different filter.';
            content.innerHTML=`<div class="empty">${icon('package-open',32)}<b>No matching apps</b><p>${reason}</p>
                ${elsewhere?'<button type="button" class="btn" data-platform="all">Show all platforms</button>':'<button type="button" class="btn" data-reset>Show all apps</button>'}</div>`;
        }
        $('[data-count]',root).textContent=list.length?`${start+1}–${start+rows.length} of ${list.length} ${plural(list.length)}`:'0 apps';
        $('[data-page]',root).textContent=`${page} / ${pages}`;
        $('[data-back]',root).disabled=page<=1;
        $('[data-next]',root).disabled=page>=pages;
    }
    function drawControls(){
        const ready=snapshot.ready;
        const host=windows()?'Windows':'Ubuntu';
        const hint=windows()?'Portable apps use a private folder and leave Laragon unchanged.':
            ready?'Review package changes before applying them to this server.':'Enable the managed agent to install packages on this server.';
        $('[data-mode]',root).innerHTML=`<div class="ccs-host">
            <div class="ccs-host-icon">${icon(windows()?'laptop':'server',18)}</div>
            <div><strong>Free software · ${ready?windows()?'Portable apps':'Ubuntu packages':'Catalog mode'}</strong>
            <p>${esc(snapshot.warning||hint)}</p>
            ${ready?'':`<button type="button" class="ccs-help" data-setup>${windows()?'Setup help':'Ubuntu setup'} ${icon('arrow-right',14)}</button>`}</div></div>
            <div class="ccs-platforms" role="group" aria-label="Platforms">
                <button type="button" data-platform="local" aria-pressed="${!allPlatforms}">${host} <span>${items.filter(item=>item.local).length}</span></button>
                <button type="button" data-platform="all" aria-pressed="${allPlatforms}">All platforms <span>${items.length}</span></button>
            </div>`;
        $('[data-index]',root).innerHTML=`${icon('refresh-cw',15)} ${ready?'Update app list':'Refresh list'}`;
        const categories=[...new Set(items.filter(inScope).map(i=>i.category))];
        if(!categories.includes(category))category='';
        $('[data-categories]',root).innerHTML=['',...categories].map(c=>
            `<button type="button" aria-pressed="${c===category}" data-cat="${esc(c)}">${c?esc(c):'All categories'}</button>`).join('');
        renderTabs();
        renderList();
        renderJob();
    }
    function renderJob(){
        const slot=$('[data-job]',root);
        slot.hidden=!job||job.id===hiddenJob;
        if(!slot.hidden){
            const active=job.state==='running',failed=job.state==='failed';
            const app=getItem(job.app)?.name;
            const title=job.verb==='refresh'?'App list':`${verbs[job.verb]||'Package'} ${app||''}`;
            const subtitle=active?'In progress':failed?'Failed':'Complete';
            const ts=job.finished||job.started;
            slot.className=`ccs-job surface ${active?'ccs-working':failed?'ccs-error':'ccs-done'}`;
            slot.innerHTML=`${icon(active?'loader-circle':failed?'circle-alert':'circle-check',18)}
                <div><b>${esc(title)} · ${subtitle}</b>${ts?`<small>${esc(P.when(ts))}</small>`:''}
                <p>${esc(pollError||job.message||(active?'Working on the server. You can leave this page.':''))}</p></div>
                ${active?'':`<button type="button" data-dismiss class="plain" aria-label="Dismiss job">${icon('x',16)}</button>`}`;
        }
        $$('[data-verb],[data-index]',root).forEach(b=>b.disabled=busy());
    }
    function poll(){
        clearTimeout(timer);
        if(!alive()||job?.state!=='running')return;
        const id=job.id;
        timer=setTimeout(async()=>{
            try{
                const data=await api('store.job',{id});
                if(!alive()||job?.id!==id)return;
                if(!data.job||data.job.id!==id)throw Error('Could not confirm this operation.');
                job=data.job;
                pollError='';
                if(job.state!=='running'){
                    renderJob();
                    await reload();
                    return;
                }
            }catch(error){
                if(!alive())return;
                pollError=error.message+' Retrying the status check.';
            }
            renderJob();
            poll();
        },pollError?7000:2500);
    }
    async function reload(){
        if(!alive()||syncing)return;
        syncing=true;
        renderJob();
        try{
            const data=await api('store.list');
            if(!alive())return;
            snapshot=data;items=data.items;job=data.job;pollError='';
            drawControls();
        }catch(error){P.onError(error)}
        finally{
            syncing=false;
            if(alive()){renderJob();poll()}
        }
    }
    async function pin(id){
        const item=getItem(id);
        if(!item||pendingPins.has(id))return;
        pendingPins.add(id);
        const next=!item.pinned;
        try{
            const result=await api('store.pin',{id,pinned:next});
            if(!alive())return;
            const fresh=getItem(id);
            if(!fresh)return;
            fresh.pinned=result.pinned;
            toast(result.pinned?'Pinned to dashboard':'Removed from dashboard');
        }catch(error){
            if(dialog?.open){
                const p=document.createElement('p');p.className='inline-error';p.textContent=error.message;
                $('.dialog-body',dialog).append(p);
            }else P.onError(error);
        }finally{
            pendingPins.delete(id);
            if(alive()){
                renderTabs();renderList();
                if(dialog?.open&&$('[data-pin]',dialog)&&getItem(id))$('[data-pin]',dialog).outerHTML=pinButton(getItem(id));
            }
        }
    }
    async function review(item,verb){
        const refresh=verb==='refresh',remove=verb==='remove';
        if(busy()||(refresh?!snapshot.ready:!item||!allowed(item,verb)))return;
        const title=refresh?verbs.refresh:verbs[verb]+' '+item.name;
        const box=show(title,`<div class="loading">${icon('loader-circle',22)}Checking package changes…</div>`,!refresh);
        const body=$('.dialog-body',box);
        try{
            const plan=refresh?null:await api('store.plan',{id:item.id,verb});
            if(!alive()||!box.open)return;
            if(!refresh&&(!plan.fingerprint||!Array.isArray(plan.changes)||!plan.changes.length))throw Error('No package changes to apply. Refresh the list and check again.');
            const intro=refresh?(windows()?'Contact the software providers to check available portable versions. Installed apps will stay at their current versions.':'Fetch the latest package index from the repositories configured on this server. Installed packages will stay at their current versions.'):
                windows()?(remove?'Remove this portable app from the private panel folder. Back up any custom files first.':'Install the portable version in the private panel folder. Existing Laragon and system installations stay separate.'):
                remove?'Uninstalling may stop services and interrupt websites. Check your backups and review every removal below.':
                'Review the package changes below. Installation or updates may start or restart services on this server.';
            body.innerHTML=`<div class="stack ccs-details">
                <p><b>${esc(P.boot.host||snapshot.os)}</b></p>
                <p>${intro}</p>
                ${plan?`<div class="ccs-changes"><table class="sheet"><thead><tr><th>Package</th><th>Current</th><th>After</th></tr></thead><tbody>
                    ${plan.changes.map(c=>`<tr><td>${esc(c.package)}</td><td>${esc(c.from||'—')}</td>
                    <td>${esc(c.to||'Removed')}</td></tr>`).join('')}</tbody></table></div>
                    ${Number.isFinite(plan.downloadBytes)&&Number.isFinite(plan.diskBytes)?`<p>Download <b>${esc(P.bytes(plan.downloadBytes))}</b> · Disk space ${plan.diskBytes<0?'freed':'required'} <b>${esc(P.bytes(Math.abs(plan.diskBytes)))}</b></p>`:''}
                    ${(plan.warnings||[]).map(w=>`<p class="ccs-notice">${icon('triangle-alert',16)}<span>${esc(w)}</span></p>`).join('')}`:''}
                <p role="alert" class="inline-error" hidden></p>
                <div class="form-actions"><button type="button" class="btn" data-cancel>Cancel</button>
                    <button type="button" data-apply class="btn ${remove?'ccs-danger':'primary'}">${refresh?'Update app list':'Confirm '+verbs[verb].toLowerCase()}</button>
                </div></div>`;
            $('[data-cancel]',box).onclick=()=>box.close();
            const apply=$('[data-apply]',box);
            apply.onclick=async()=>{
                if(busy()||!alive()||!box.open)return;
                locked=true;
                apply.disabled=true;apply.textContent='Submitting…';
                $('[data-cancel]',box).textContent='Close';
                renderJob();
                try{
                    const data=refresh?await api('store.refresh',{confirm:true}):
                        await api('store.run',{id:item.id,verb,fingerprint:plan.fingerprint,confirm:true});
                    if(!alive())return;
                    job=data.job;hiddenJob=null;pollError='';
                    box.close();
                    if(job?.state==='running')poll();else await reload();
                    $('[data-job]',root).scrollIntoView({block:'nearest'});
                }catch(error){
                    if(box.open){
                        const msg=$('[role=alert]',box);msg.hidden=false;msg.textContent=error.message+' Refresh the app list before trying again.';
                        apply.hidden=true;
                    }else P.onError(error);
                    await reload();
                }finally{locked=false;if(alive())renderJob()}
            };
        }catch(error){
            if(!box.open)return;
            body.innerHTML=`<div class="stack"><p class="inline-error" role="alert">${esc(error.message)}</p>
                <div class="form-actions"><button class="btn">Close</button></div></div>`;
            $('button',body).onclick=()=>box.close();
        }
    }
    function clickAction(e){
        const btn=e.target.closest('button');
        if(!btn)return;
        const d=btn.dataset;
        if(d.pin)return pin(d.pin);
        if('setup' in d)return unavailable();
        if(d.verb)return review(getItem(d.id),d.verb);
        if(d.info)return details(getItem(d.info));
        if('index' in d)return snapshot.ready?review(null,'refresh'):reload();
        if('dismiss' in d){hiddenJob=job.id;renderJob();return}
        if(d.platform){
            allPlatforms=d.platform==='all';
            page=1;
            drawControls();
            return;
        }
        if(d.tab)tab=d.tab;
        else if('cat' in d)category=d.cat;
        else if('reset' in d){
            category='';tab='all';query='';
            $('[data-search]',root).value='';
        }else if('back' in d||'next' in d){
            page+='back' in d?-1:1;
            renderList();
            $('[data-categories]',root).scrollIntoView({block:'start'});
            return;
        }else return;
        $$('[data-tab]',root).forEach(el=>el.setAttribute('aria-pressed',String(el.dataset.tab===tab)));
        $$('[data-cat]',root).forEach(el=>el.setAttribute('aria-pressed',String(el.dataset.cat===category)));
        page=1;renderList();
    }
    snapshot=await api('store.list');
    if(!alive())return;
    items=snapshot.items;job=snapshot.job;
    if(requested&&getItem(requested)?.local===false)allPlatforms=true;
    root.innerHTML=`<div class="ccs-store stack">
        <section class="ccs-mode" data-mode></section>
        <section data-job aria-live="polite" hidden></section>
        <section class="surface ccs-catalog">
            <nav class="ccs-tabs" aria-label="App views" data-tabs></nav>
            <div class="ccs-tools">
                <label class="ccs-search">${icon('search',17)}
                    <input type="search" aria-label="Search apps" data-search placeholder="Search apps, packages or publishers">
                </label>
                <label class="ccs-sort">${icon('arrow-up-down',14)}
                    <select aria-label="Sort apps" data-sort><option value="catalog">Catalog order</option>
                        <option value="name">Name A–Z</option><option value="category">Category</option></select>
                </label>
                <button type="button" class="btn" data-index></button>
            </div>
            <nav class="ccs-categories" aria-label="App categories" data-categories></nav>
            <div data-content></div>
            <footer class="ccs-footer">
                <span aria-live="polite" data-count></span>
                <div class="row">
                    <select data-size aria-label="Apps per page">${[10,20,50,100].map(n=>`<option value="${n}">${n} per page</option>`).join('')}</select>
                    <button type="button" data-back class="plain" aria-label="Previous page">${icon('chevron-left',16)}</button>
                    <span data-page></span><button type="button" data-next class="plain" aria-label="Next page">${icon('chevron-right',16)}</button>
                </div>
            </footer>
        </section>
    </div>`;
    drawControls();
    root.onclick=clickAction;
    $('[data-search]',root).oninput=e=>{query=e.target.value;page=1;renderList()};
    $('[data-sort]',root).onchange=e=>{sort=e.target.value;page=1;renderList()};
    $('[data-size]',root).onchange=e=>{limit=Number(e.target.value);page=1;renderList()};
    if(requested&&getItem(requested))details(getItem(requested));
    poll();
};
})();
