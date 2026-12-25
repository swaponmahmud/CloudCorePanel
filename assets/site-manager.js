(() => {
'use strict';
const projects={php:'PHP Project',node:'Node.js Project',proxy:'Proxy Project',go:'Go Project',python:'Python Project',all:'All Projects'};
const columns={name:'Site name',nginx:'Status',backups:'Backup / Restore',quick:'Quick action',expires:'Expiration',ssl:'SSL',requests:'Requests',waf:'WAF',actions:'Operate'};
const key='ccp.siteColumns.v1';
window.renderSitesManager=function(host,{state,archived,handle,call,loadList,download}){
    const {api,icon,escape:esc,$,$$,modal,confirm,toast,when,bytes,onError}=window.Panel;
    const active=state.items.filter(s=>!Number(s.archived));
    const auto=(state.canManage||state.offline)&&state.autoSSL?.enabled?state.autoSSL:null;
    const group=archived?state.items.filter(s=>Number(s.archived)):active;
    const cfg=host._ccSites??={project:'php',q:'',category:'',page:1,size:10,sort:'',dir:1};
    if(cfg.category&&!state.categories.includes(cfg.category))cfg.category='';
    const selected=new Set(),certs=new Map(),metrics=new Map();
    let hidden=[],rows=[],matched=[],pages=1,loading=false,metricsOn=true,sslReady=false;
    try{hidden=JSON.parse(localStorage.getItem(key)||'[]').filter(k=>k in columns&&!['actions','name'].includes(k))}catch{}
    const opt=(value,title,current)=>`<option value="${esc(value)}" ${value===current?'selected':''}>${esc(title)}</option>`;
    const projectsMenu=project=>Object.entries(projects).filter(([k])=>k!=='all').map(([k,v])=>opt(k,v,project)).join('');
    const runtimes=runtime=>state.runtimes.map(v=>opt(v,v==='Static'?v:'PHP '+v,runtime)).join('');
    const categoryList=()=>`<datalist id="sm-categories">${state.categories.map(c=>opt(c,c)).join('')}</datalist>`;
    const button=(doIt,label,glyph='',cls='sm-link',title='')=>`<button type="button" class="${cls}" data-site-do="${doIt}" ${title?`title="${esc(title)}" aria-label="${esc(title)}"`:''}>${glyph?icon(glyph,15):''}${label}</button>`;
    const small=(action,title,glyph)=>button(action,'',glyph,'sm-icon',title);
    const link=(href,label,glyph='')=>`<a href="#${href}" class="sm-link">${glyph?icon(glyph,15):''}${label}</a>`;
    const runtimeLabel=s=>s.project==='php'?(s.runtime==='Static'?'Static':'PHP '+s.runtime):projects[s.project].replace(' Project','');
    const status=s=>archived?'Archived':s.nginx==='local'?'Private':!state.canManage?'Unverified':s.nginx==='enabled'?'Enabled':'Disabled';
    const timeLeft=s=>s.expires?Date.parse(s.expires+'T23:59:59')-Date.now():Infinity;
    const sslLink=s=>{
        const cert=certs.get(+s.id);
        const days=cert?.expires?Math.ceil((cert.expires*1000-Date.now())/86400000):null;
        const job=cert?.job;
        if(days===null&&job&&job.state!=='issued'){
            const label=({queued:'Queued',running:'Issuing',retry:'Retry pending',paused:'Paused'})[job.state]||'Check SSL';
            return `<a class="sm-link ${job.state==='retry'?'sm-warn':''}" href="#ssl?site=${s.id}" title="${esc(job.message||'View Auto SSL status')}">${icon('clock-3',13)}${label}</a>`;
        }
        const label=days===null?(sslReady&&cert?.managed?'Set up':'—'):days<=0?'Expired':days+' days';
        return `<a class="sm-link ${days===null?'sm-faint':days<15?'sm-warn':'sm-good'}" href="#ssl?site=${s.id}" title="${days===null?'Open SSL certificates':esc(new Date(cert.expires*1000).toLocaleString())}">${icon(days===null?'shield':'lock',13)}${label}</a>`;
    };
    const sparkline=s=>{
        const data=metrics.get(+s.id);
        if(!data)return `<a href="#logstats" class="sm-faint" title="No access log connected. Open Website Statistics.">—</a>`;
        const max=Math.max(...data.hours,1);
        return `<a href="#logstats" class="sm-graph" title="Last 24 hours${data.partial?' (log sample)':''}">${data.count.toLocaleString()}${data.partial?'+':''}<svg aria-hidden="true" width="52" height="17" viewBox="0 0 50 17"><polyline fill="none" stroke="currentColor" stroke-width="1.4" points="${data.hours.map((v,i)=>`${i*2+2},${16-v*14/max}`).join(' ')}"/></svg></a>`;
    };
    const tabBar=()=>Object.entries(projects).map(([k,title])=>`<button type="button" data-project="${k}" aria-pressed="${cfg.project===k}">${title}<span>${group.filter(s=>k==='all'||s.project===k).length}</span></button>`).join('');
    const page=document.createElement('div');
    page.className='cm-page sm-page';
    page.innerHTML=`<nav class="cm-tabs" aria-label="Project type">${tabBar()}</nav>
        <section class="cm-box">
            <div class="sm-toolbar">
                ${archived?button('switch','Current sites','arrow-left','btn primary'):button('add','Add site','plus','btn primary')}
                ${button('defaults','Advanced Setup','settings-2','btn')}
                ${button('stats','Statistics','chart-no-axes-column','btn')}
                <a class="sm-agent" href="#services" title="Open System Services"><i class="${state.canManage?'online':''}"></i>${state.canManage?'Nginx manager':state.offline?'Agent offline':'Private mode'}</a>
                <div class="sm-filters">
                    <select aria-label="Site category" data-category>${opt('','All categories',cfg.category)}${state.categories.map(c=>opt(c,c,cfg.category)).join('')}</select>
                    <label class="sm-search">${icon('search',16)}<input type="search" value="${esc(cfg.q)}" aria-label="Domain or remarks" placeholder="Domain or remarks"></label>
                    ${small('refresh','Refresh sites','refresh-cw')}${small('columns','Choose columns','settings')}
                </div>
            </div>
            <div class="sm-scroll"></div><div class="sm-footer"></div>
        </section>
        <div class="sm-context">${icon('info',15)}<span>${archived?'Archived records keep their files and backups.':state.canManage?'Manage PHP, WordPress and application services under Deployments.':'Sites stay private. Connect the Linux agent for Nginx deployment.'} The listed PHP target and expiration are planning fields.</span></div>`;
    host.replaceChildren(page);
    const scroll=$('.sm-scroll',page),footer=$('.sm-footer',page);
    function cells(s){
        const label=status(s),canSwitch=state.canManage&&!archived;
        const site=`<span class="sm-logo ${s.project}">${esc(({php:'P',node:'JS',go:'Go',proxy:'↗',python:'Py'})[s.project])}</span>
            <span class="sm-name">${archived?esc(s.name):button('preview',esc(s.name)+' '+icon('arrow-up-right',12),'','sm-link','Preview '+s.name)}
            <small title="${esc(s.label||s.category)}">${esc(s.label||s.category)}</small></span>`;
        const tag=`<span class="sm-status ${label==='Enabled'?'sm-good':''}">${icon(({Enabled:'play',Disabled:'pause',Archived:'archive',Private:'lock'})[label]||'circle-alert',13)}${label}</span>`;
        return {
            name:`<div class="sm-site">${site}</div>`,
            nginx:canSwitch?button('nginx',tag,'','sm-link',({enabled:'Disable',disabled:'Enable',local:'Deploy'})[s.nginx]+' Nginx site'):tag,
            backups:`<div class="sm-backups">${button('backups',s.backups+' backup'+(s.backups===1?'':'s'),'cloud')}${archived?'':button('backup','Click to backup','','sm-link sm-faint')}</div>`,
            quick:archived?'—':`<div class="sm-tools">${small('files','Open website folder','folder-open')}${small('copy','Copy domain','copy')}${small('dns','Manage DNS records','network')}${`<a href="#deploy?site=${s.id}" class="sm-link sm-runtime" title="Manage deployment · target ${esc(runtimeLabel(s))}">${esc(runtimeLabel(s))}</a>`}</div>`,
            expires:`<span class="${timeLeft(s)<0?'sm-warn':''}">${esc(s.expires||'Perpetual')}</span>`,
            ssl:archived?'—':sslLink(s),requests:archived?'—':sparkline(s),
            waf:archived?'—':link('deploy?site='+s.id+'&tab=security','Manage'),
            actions:`<div class="sm-tools">${archived?button('restore','Restore'):button('edit','Conf')}${button('logs','Log')}${small('more','More actions for '+s.name,'ellipsis')}</div>`
        };
    }
    function sortValue(s){
        if(cfg.sort==='ssl')return certs.get(+s.id)?.expires||0;
        if(cfg.sort==='expires')return s.expires||'9999-12-31';
        if(cfg.sort==='nginx')return status(s);
        return s[cfg.sort];
    }
    function draw(){
        const q=cfg.q.trim().toLowerCase();
        matched=group.filter(s=>(cfg.project==='all'||cfg.project===s.project)&&(!cfg.category||cfg.category===s.category)&&
            (!q||[s.name,s.label,s.category].some(t=>t?.toLowerCase().includes(q))));
        if(cfg.sort)matched.sort((a,b)=>cfg.dir*String(sortValue(a)).localeCompare(String(sortValue(b)),undefined,{numeric:true}));
        pages=Math.max(1,Math.ceil(matched.length/cfg.size));
        cfg.page=Math.max(1,Math.min(pages,cfg.page||1));
        rows=matched.slice((cfg.page-1)*cfg.size,cfg.page*cfg.size);
        const visible=Object.keys(columns).filter(k=>!hidden.includes(k));
        const sortHeader=k=>{
            const sortable=['name','expires','backups','nginx','ssl'].includes(k);
            const direction=cfg.sort===k?(cfg.dir===1?'ascending':'descending'):'none';
            return `<th ${sortable?`aria-sort="${direction}"`:''}>${sortable?button('sort-'+k,columns[k]+icon(cfg.sort!==k?'chevrons-up-down':cfg.dir===1?'arrow-up':'arrow-down',13),'','sm-sort'):columns[k]}</th>`;
        };
        const filtered=q||cfg.category||cfg.project!=='all'&&group.length>0;
        const empty=`<div class="sm-empty">${icon(archived?'archive':'globe',31)}<strong>${filtered?'No matching sites':archived?'No archived sites':'Add your first website'}</strong>
            <span>${filtered?'Change the project type, category or search.':archived?'Archived websites will appear here.':auto?'Auto SSL is on. Check the domain DNS before adding your site.':'Create a private site folder and DNS zone for your domain.'}</span>
            ${filtered?button('reset','Show all projects','','btn'):!archived?button('add','Add site','plus','btn primary'):''}</div>`;
        scroll.innerHTML=`<table aria-label="Website projects"><thead><tr><th><input type="checkbox" data-all aria-label="Select page" ${rows.length?'':'disabled'}></th>${visible.map(sortHeader).join('')}</tr></thead>
            <tbody>${rows.map(s=>{const values=cells(s);return `<tr data-sid="${s.id}"><td><input type="checkbox" data-check="${s.id}" aria-label="Select ${esc(s.name)}" ${selected.has(+s.id)?'checked':''}></td>${visible.map(k=>`<td data-field="${k}">${values[k]}</td>`).join('')}</tr>`}).join('')}</tbody></table>${rows.length?'':empty}`;
        const start=Math.max(1,Math.min(pages-4,cfg.page-2));
        footer.innerHTML=`<div class="sm-tools">
            <select aria-label="Batch action" data-bulk><option value="">Please choose</option>${archived?opt('restore','Restore'):opt('backup','Back up drafts')+opt('category','Set category')+opt('archive','Archive')}</select>
            ${button('execute','Execute','','btn')}${button('switch',archived?'Current sites':'Archived ('+(state.items.length-active.length)+')',archived?'globe':'archive')}</div>
            <div class="sm-pager">${small('prev','Previous page','chevron-left')}
            ${Array.from({length:Math.min(5,pages)},(_,i)=>button('page-'+(start+i),start+i,'','sm-index '+(cfg.page===start+i?'current':''))).join('')}
            ${small('next','Next page','chevron-right')}<select data-size aria-label="Sites per page">${[10,20,50].map(v=>opt(v,v+' / page',cfg.size)).join('')}</select>
            <label>Go to <input type="number" aria-label="Go to page" min="1" max="${pages}" data-goto value="${cfg.page}"></label>
            <span>Total ${matched.length}</span></div>`;
        $('[data-site-do="prev"]',footer).disabled=cfg.page===1;
        $('[data-site-do="next"]',footer).disabled=cfg.page===pages;
        updateSelected();
        if(!archived&&!hidden.includes('requests'))loadMetrics();
    }
    function updateSelected(){
        const all=$('[data-all]',scroll),count=rows.filter(s=>selected.has(+s.id)).length;
        all.checked=!!count&&count===rows.length;
        all.indeterminate=count>0&&count<rows.length;
        const execute=$('[data-site-do="execute"]',footer);
        execute.textContent='Execute'+(selected.size?' ('+selected.size+')':'');
        execute.disabled=!selected.size||!$('[data-bulk]',footer).value||loading;
    }
    async function loadMetrics(){
        const ids=rows.map(s=>+s.id).filter(id=>!metrics.has(id));
        if(!ids.length||!metricsOn)return;
        ids.forEach(id=>metrics.set(id,null));
        try{
            const result=await api('sites.metrics',{ids});
            metricsOn=result.available;
            for(const m of result.items){
                metrics.set(+m.id,m);
                const cell=$(`[data-sid="${m.id}"] [data-field=requests]`,scroll);
                if(cell)cell.innerHTML=sparkline(m);
            }
        }catch{metricsOn=false}
    }

    function formBox(title,html,submit,save,wide=true){
        const box=modal(title,`<form class="stack sm-form">${html}<div class="inline-error" role="alert" hidden></div>
            <div class="form-actions"><button type="button" class="btn sm-cancel">Cancel</button><button class="btn primary" type="submit">${submit}</button></div></form>`,{wide});
        const form=$('form',box),error=$('.inline-error',form),ok=$('[type=submit]',form);
        const cancel=$('.sm-cancel',form),close=$('.close-dialog',box);
        cancel.onclick=()=>box.close();
        box.addEventListener('cancel',e=>{if(ok.disabled)e.preventDefault()});
        form.onsubmit=async e=>{
            e.preventDefault();
            if(ok.disabled)return;
            cancel.disabled=close.disabled=ok.disabled=true;
            error.hidden=true;
            try{
                const after=await save(Object.fromEntries(new FormData(form)),form);
                box.close();
                if(after)await after();
            }catch(e){
                if(!box.open)return onError(e);
                error.textContent=e.message;error.hidden=false;cancel.disabled=close.disabled=ok.disabled=false;
            }
        };
        return box;
    }
    function columnPicker(){
        formBox('Choose columns',`<div class="sm-pairs">${Object.entries(columns).filter(([k])=>!['name','actions'].includes(k)).map(([k,v])=>
            `<label class="sm-check"><input type="checkbox" name="${k}" ${hidden.includes(k)?'':'checked'}>${v}</label>`).join('')}</div>`,'Apply',(_,form)=>{
            hidden=$$('input:not(:checked)',form).map(el=>el.name);
            try{localStorage.setItem(key,JSON.stringify(hidden))}catch{}
            draw();
        },false);
    }
    function defaults(){
        const d=state.defaults;
        formBox('Advanced Setup',`<div class="sm-pairs">
            <label>Default PHP target<select class="input" name="runtime">${runtimes(d.runtime)}</select></label>
            <label>Site category<input class="input" list="sm-categories" name="category" value="${esc(d.category)}" maxlength="80"></label>${categoryList()}</div>
            <label class="sm-check"><input type="checkbox" name="starter" ${d.starter?'checked':''}>Create index.html by default</label>
            <label>Default page<textarea class="input sm-code" rows="9" name="template" maxlength="65536" spellcheck="false">${esc(d.template)}</textarea></label>
            <p class="sm-note">Use {{domain}} for the new hostname. These defaults apply to new drafts only. The PHP target does not switch the server runtime.</p>
            <div class="row">${link('ssl','HTTPS protection','shield')}${link('dns','DNS zones','network')}${link('services','System services','server')}</div>`,'Save defaults',async d=>{
                await api('sites.defaults',{...d,starter:!!d.starter});
                toast('Site defaults saved');
                return ()=>loadList();
            });
    }
    function report(title,lines){
        const box=modal(title,`<div class="stack sm-form"><ul class="sm-report">${lines.map(x=>`<li>${esc(x)}</li>`).join('')}</ul><div class="form-actions"><button class="btn primary">Done</button></div></div>`);
        $('.btn',box).onclick=()=>box.close();
    }
    function siteForm(site=null,mode='single'){
        const editing=!!site,git=mode==='git',batch=mode==='batch',restore=mode==='restore',deploy=mode==='deploy';
        const d=site||{...state.defaults,project:cfg.project==='all'?'php':cfg.project,category:cfg.category||state.defaults.category};
        const modes={single:'Create site',deploy:'Deploy to Nginx',git:'Create for Git',batch:'Batch create',restore:'Restore backup'};
        const tabs=editing?'':`<div class="cm-tabs sm-modal-tabs">${Object.entries(modes).map(([k,v])=>`<button type="button" data-mode="${k}" aria-pressed="${mode===k}">${v}</button>`).join('')}</div>`;
        const switchMode=box=>$$('[data-mode]',box).forEach(b=>b.onclick=()=>{if(b.dataset.mode!==mode){box.close();siteForm(null,b.dataset.mode)}});
        if(restore||deploy){
            const options=active.filter(s=>restore?s.backups:s.nginx==='local'||s.nginx==='disabled');
            const ready=options.length&&(restore||state.canManage);
            const help=restore?'Choose a site to review its saved drafts. Restores replace only the original private folder.':
                !state.canManage?'Connect the Linux management agent first to deploy a static website.':'Select a private or disabled site. You will review the HTTP change before Nginx is reloaded. Publish your private page separately from Preview.';
            const box=formBox('Add site',tabs+`<p class="sm-note">${help}</p>${ready?`<label>Site name<select name="id" class="input">${options.map(s=>opt(s.id,s.name)).join('')}</select></label>`:
                `<div class="sm-note">${restore?'No active sites have backups yet.':state.canManage?'Create a site first.':link('services','System services','boxes')}</div>`}`,restore?'View backups':'Review deployment',({id})=>()=>restore?backups(options.find(s=>+s.id===+id)):handle('nginx',+id));
            $('[type=submit]',box).disabled=!ready;
            switchMode(box);return;
        }
        const additional=!editing&&!batch;
        const sslOptions=editing?'':auto?`<div class="ccp-ssl-options">
            <label class="sm-check"><input type="checkbox" name="autoSSL" checked>Auto SSL with Let's Encrypt</label>
            <div data-ssl-on>
                <p class="sm-note">${state.offline?'The agent is offline. Requests will wait until it reconnects. ':''}After DNS points here, the panel creates a public Nginx placeholder and requests SSL. Your files stay private until you publish them.</p>
                <div class="row">
                    <label class="sm-check" data-www><input type="checkbox" name="www" ${auto.www?'checked':''}>Include www when available</label>
                    <label class="sm-check"><input type="checkbox" name="force" ${auto.force?'checked':''}>Force HTTPS</label>
                </div>
            </div>
            <p class="sm-note" data-ssl-off hidden>Keep ${batch?'these sites':'this site'} private. You can set up SSL later.</p>
        </div>`:`<div class="sm-note ccp-ssl-options">
            <label class="sm-check"><input type="checkbox" disabled>Auto SSL with Let's Encrypt</label>
            <span>${state.canManage||state.offline?'Auto SSL is off. New sites stay private until deployed.':'Auto SSL requires the managed Ubuntu agent. New sites stay private on this host.'}</span>
            ${link('ssl',state.canManage||state.offline?'Set up Auto SSL':'SSL setup guide','shield-check')}</div>`;
        const html=tabs+`<div class="sm-pairs">
            ${editing?`<label>Site name<input class="input" readonly value="${esc(site.name)}"></label>`:
                `<label class="sm-span">Domain name${batch?'s':''}<textarea class="input" name="domains" required rows="${batch?5:2}" placeholder="${batch?'example.com&#10;shop.example.com':'example.com'}" spellcheck="false" autocapitalize="off"></textarea></label>`}
            <label class="${editing?'':'sm-span'}">Website path · private<input class="input" readonly data-path value="${esc(site?.path||'sites/<domain>')}"></label>
            <label>Description<input class="input" name="label" maxlength="180" placeholder="Remarks" value="${esc(d.label)}"></label>
            <label>Site category<input class="input" name="category" list="sm-categories" maxlength="80" value="${esc(d.category)}"></label>${categoryList()}
            <label>Project type<select class="input" name="project">${projectsMenu(d.project)}</select></label>
            <label data-php>PHP version · target<select class="input" name="runtime">${runtimes(d.runtime)}</select></label>
            <label>Expiration · optional<input class="input" type="date" name="expires" value="${esc(d.expires)}"></label>
            ${additional?`<label>FTP<select class="input" name="ftp">${opt('','Do not create')}${opt('add','Register FTP account')}</select></label>
                <label data-ftp hidden>FTP username<input class="input" name="ftpname" placeholder="uploads" maxlength="64" pattern="[a-z0-9][a-z0-9_]{0,63}"></label>
                <label>Database<select class="input" name="engine">${opt('','Do not create')}${opt('sqlite','SQLite')}${state.mysql?opt('mysql','MySQL · ccp_ prefix'):''}</select></label>
                <label data-db hidden>Database name<input class="input" name="dbname" maxlength="58" pattern="[a-z][a-z0-9_]{0,57}" placeholder="customer_portal"></label>`:''}
            </div>
            ${!editing?`<label class="sm-check"><input type="checkbox" name="starter" ${d.starter||git?'checked':''} ${git?'disabled':''}>Create index.html</label>`:''}
            ${sslOptions}
            <p class="sm-note">${batch?'Enter up to 50 domains, one per line. Each gets a separate private folder. ':git?'The Git agent will commit the starter page to a private repository. ':''}Choose the live runtime under Deployments after saving. Expiration is informational.${additional?' Activate FTP separately in FTPS Server.':''}</p>`;
        const box=formBox(editing?'Configure '+site.name:'Add site',html,editing?'Save changes':batch?'Create sites':'Confirm',async data=>{
            const {label,category,project,runtime,expires}=data;
            const fields={label,category,project,runtime,expires};
            if(editing){
                await api('sites.edit',{id:site.id,...fields});
                if(cfg.project!=='all')cfg.project=project;
                if(cfg.category)cfg.category=category;
                toast('Site settings saved');
                return ()=>loadList();
            }
            const domains=data.domains.trim().split(/\r?\n/).map(t=>t.trim()).filter(Boolean);
            if(!batch&&domains.length>1)throw Error('Use Batch create for multiple domains.');
            const autoSSL=!!data.autoSSL;
            const result=await api('sites.create',{...fields,domains,starter:git||!!data.starter,
                autoSSL,www:autoSSL&&!!data.www,force:autoSSL&&!!data.force});
            const errors=[...result.errors],first=result.items[0];
            const extra=async (title,action,payload)=>{
                try{
                    const r=await api(action,payload);
                    if(r.warning)errors.push(title+' · '+r.warning);
                }catch(e){errors.push(title+' · '+e.message)}
            };
            if(git&&!errors.length)await extra('Git','tools.commit',{id:first.id,message:'Initial website'});
            if(data.ftp)await extra('FTP','hosting.create',{section:'ftp',siteId:first.id,name:data.ftpname,label:first.name});
            if(data.engine)await extra('Database','db.create',{engine:data.engine,name:data.dbname,label:first.name});
            Object.assign(cfg,{project,category:'',q:'',page:1,sort:''});
            return async()=>{
                await loadList();
                const summary=(result.items.length===1?'Created '+first.name:'Created '+result.items.length+' websites')+
                    (result.autoQueued?' · Auto SSL queued'+(batch?' for '+result.autoQueued:''):'');
                if(errors.length)report(summary+' · Review remaining steps',errors);
                else toast(summary);
            };
        });
        switchMode(box);
        const form=$('form',box),inputs=form.elements;
        const sync=()=>{
            $('[data-php]',box).hidden=inputs.project.value!=='php';
            if(!editing&&auto){
                const on=inputs.autoSSL.checked;
                const alias=inputs.domains.value.trim().split(/\s+/).some(name=>!/^www\./i.test(name));
                $('[data-ssl-on]',box).hidden=!on;
                $('[data-ssl-off]',box).hidden=on;
                $('[data-www]',box).hidden=!alias;
                inputs.www.disabled=!on||!alias;
                inputs.force.disabled=!on;
            }
            if(additional)for(const [key,on] of [['ftp',!!inputs.ftp.value],['db',!!inputs.engine.value]]){
                const label=$(`[data-${key}]`,form);label.hidden=!on;
                const input=$('input',label);input.required=on;input.disabled=!on;
            }
            if(!editing)$('[data-path]',box).value='sites/'+(inputs.domains.value.trim().split(/\s+/)[0].toLowerCase()||'<domain>')+(batch?' · one per domain':'');
        };
        form.oninput=sync;sync();
        if(!editing)inputs.domains.focus();
    }
    async function backups(s){
        const id=+s.id;
        const {items,available}=await api('sites.backups',{id});
        const box=modal('Backup / Restore · '+s.name,`<div class="stack sm-form">
            <p class="sm-note">${available?'Backups include the private folder only, up to 16 MiB and 1,000 entries. Live files, databases and DNS are separate.':'Enable the PHP ZIP extension to back up or restore drafts.'}</p>
            ${!archived&&available?`<div>${button('backup','Create backup','cloud-upload','btn primary')}</div>`:''}
            ${items.map(b=>`<div class="sm-log" data-bid="${b.id}"><div><strong>${esc(when(b.created))} · #${b.id}${b.automatic?' · Automatic':''}</strong><small>${bytes(b.bytes)} · ${b.files} file${b.files===1?'':'s'}</small></div>
                <div class="row">${button('download','Download')}${!archived&&available?button('restore','Restore'):''}${small('deleteBackup','Delete backup','trash-2')}</div></div>`).join('')||'<p>No backups yet.</p>'}
            </div>`,{wide:true});
        let pending=false;
        box.onclick=async e=>{
            const btn=e.target.closest('[data-site-do]');
            if(!btn||pending)return;
            const action=btn.dataset.siteDo,backupId=Number(btn.closest('[data-bid]')?.dataset.bid);
            pending=true;btn.disabled=true;
            try{
                if(action==='download'){
                    const file=await api('sites.download',{id,backupId});
                    download(file.name,Uint8Array.from(atob(file.base64),c=>c.charCodeAt(0)),'application/zip');
                    return;
                }
                if(action!=='backup'&&!await confirm(action==='restore'?'Restore backup #'+backupId+'?':'Delete backup #'+backupId+'?',action==='restore'?
                    'Replace the private draft for '+s.name+' with this backup. The current draft will be backed up first.':'Permanently remove this archive for '+s.name+'?'))return;
                await api('sites.'+action,action==='backup'?{id}:{id,backupId,confirm:true});
                toast(({backup:'Draft backed up',restore:'Private draft restored',deleteBackup:'Backup removed'})[action]);
                const reopen=box.open&&host.isConnected;
                box.close();
                await loadList();
                if(reopen)await backups(s);
            }catch(e){onError(e)}finally{pending=false;btn.disabled=false}
        };
    }

    function stats(){
        const counts={};
        for(const s of active){const name=runtimeLabel(s);counts[name]=(counts[name]||0)+1}
        modal('Website statistics',`<div class="stack sm-form"><div class="sm-pairs">
            ${[['Current sites',active.length],['Private drafts',active.filter(s=>s.nginx==='local').length],
                ['Draft backups',active.reduce((n,s)=>n+s.backups,0)],['Past expiration',active.filter(s=>timeLeft(s)<0).length]]
                .map(([k,n])=>`<div class="sm-stat"><strong>${n}</strong>${k}</div>`).join('')}</div>
            ${Object.entries(counts).map(([k,n])=>`<div class="sm-log">${esc(k)}<b>${n}</b></div>`).join('')}
            <p class="sm-note">Requests show the last 24 hours from connected access logs. A plus sign marks a sample. A dash means no data.</p>
            ${link('logstats','Analyze a server access log','chart-no-axes-column')}</div>`);
    }
    async function batchAction(){
        const op=$('[data-bulk]',footer).value,ids=[...selected];
        if(!op||!ids.length)return;
        let category='';
        if(op==='category'){
            category=(await window.Panel.prompt('Set category for '+ids.length+' sites','Site category','Default'))?.trim();
            if(!category)return;
        }else if(!await confirm(({backup:'Back up',archive:'Archive',restore:'Restore'})[op]+' '+ids.length+' sites?',
            ({archive:'Hide these records from current lists and retain their files. Linked accounts remain registered.',backup:'Save a separate backup for each selected private folder.',restore:'Return selected archived sites to the current list.'})[op]))return;
        const errors=[];
        for(const id of ids){
            try{
                if(op==='category')await api('sites.edit',{id,category});
                else if(op==='backup')await api('sites.backup',{id});
                else await call(op,{id});
            }catch(e){errors.push(group.find(s=>+s.id===id).name+' · '+e.message)}
        }
        if(category)cfg.category='';
        await loadList();
        const summary=(ids.length-errors.length)+' of '+ids.length+' sites updated';
        if(errors.length)report(summary,errors);else toast(summary);
    }
    async function perform(action,id){
        const site=group.find(s=>+s.id===id);
        if(action.startsWith('sort-')){
            const k=action.slice(5);
            cfg.dir=cfg.sort===k?-cfg.dir:1;cfg.sort=k;cfg.page=1;draw();return;
        }
        if(action.startsWith('page-')){cfg.page=Number(action.slice(5));draw();return}
        switch(action){
            case 'refresh':return loadList();
            case 'reset':Object.assign(cfg,{project:'all',q:'',category:'',page:1});return handle(archived?'archived':'active');
            case 'switch':Object.assign(cfg,{q:'',category:'',page:1,project:'all'});return handle(archived?'active':'archived');
            case 'next':cfg.page++;return draw();
            case 'prev':cfg.page--;return draw();
            case 'add':return siteForm();
            case 'edit':return siteForm(site);
            case 'columns':return columnPicker();
            case 'defaults':return defaults();
            case 'stats':return stats();
            case 'execute':return batchAction();
            case 'copy':
                try{await navigator.clipboard.writeText(site.name);toast('Domain copied')}
                catch{await window.Panel.prompt('Copy domain','Select and copy the hostname',site.name)}
                return;
            case 'backup':await api('sites.backup',{id});toast('Draft backed up');return loadList();
            case 'backups':return backups(site);
            case 'logs':{
                const {items}=await api('sites.logs',{id});
                return modal('Activity · '+site.name,`<div class="stack sm-form">${link('logstats','Analyze access logs','chart-no-axes-column')}
                    ${items.map(x=>`<div class="sm-log"><div><strong>${esc(x.event)}</strong><small>${esc(x.detail)}</small></div><time>${esc(when(x.ts))}</time></div>`).join('')||'<p>No recorded activity.</p>'}</div>`,{wide:true});
            }
            case 'more':{
                const dlg=modal(site.name,`<div class="stack sm-form"><p class="sm-note">${esc(site.path)} · ${esc(site.category)}</p>
                    ${!archived?link('deploy?site='+id,'Manage deployment','cloud-upload')+button('preview','Preview / publish HTML','eye','btn')+button('dns','DNS records ('+site.records+')','network','btn')+
                        button('files','File Manager','folder-open','btn')+
                        (state.canManage?button('nginx',({enabled:'Disable',disabled:'Enable',local:'Deploy'})[site.nginx]+' Nginx site','server','btn'):''):''}
                    ${button('backups','Backups','cloud','btn')}
                    ${archived?button('restore','Restore site','archive-restore','btn'):button('archive','Archive site','archive','btn')}</div>`);
                dlg.onclick=e=>{const item=e.target.closest('[data-site-do]');if(item){dlg.close();run(item,id)}};
                return;
            }
            default:return handle(action,id);
        }
    }
    async function run(btn,id){
        if(loading)return;
        loading=true;btn.disabled=true;
        try{await perform(btn.dataset.siteDo,id)}
        catch(e){onError(e)}
        finally{loading=false;btn.disabled=false;if(page.isConnected)updateSelected()}
    }
    const reset=()=>{cfg.page=1;selected.clear();draw()};
    $('.sm-search input',page).oninput=e=>{cfg.q=e.target.value;reset()};
    page.onclick=e=>{
        const tab=e.target.closest('[data-project]');
        if(tab){
            cfg.project=tab.dataset.project;
            $$('[data-project]',page).forEach(t=>t.setAttribute('aria-pressed',String(t===tab)));
            reset();return;
        }
        const button=e.target.closest('[data-site-do]');
        if(button)run(button,Number(button.closest('[data-sid]')?.dataset.sid));
    };
    page.onchange=e=>{
        const el=e.target;
        if(el.matches('[data-category]')){cfg.category=el.value;return reset()}
        if(el.matches('[data-size]')){cfg.size=+el.value;return reset()}
        if(el.matches('[data-goto]')){cfg.page=Math.floor(+el.value);return draw()}
        if(el.matches('[data-all]'))for(const check of $$('[data-check]',scroll)){
            check.checked=el.checked;
            if(el.checked)selected.add(+check.dataset.check);else selected.delete(+check.dataset.check);
        }
        if(el.matches('[data-check]')){
            if(el.checked)selected.add(+el.dataset.check);else selected.delete(+el.dataset.check);
        }
        updateSelected();
    };
    page.onkeydown=e=>{if(e.key==='Enter'&&e.target.matches('[data-goto]'))e.target.blur()};
    draw();
    if(!archived&&state.canManage&&active.length)api('ssl.status').then(result=>{
        if(!page.isConnected)return;
        sslReady=result.ready;
        result.sites.forEach(s=>certs.set(+s.id,s));
        if(cfg.sort==='ssl')return draw();
        for(const cell of $$('[data-field=ssl]',scroll))cell.innerHTML=sslLink(rows.find(s=>+s.id===+cell.closest('[data-sid]').dataset.sid));
    }).catch(()=>{});
};
document.addEventListener('click',e=>{
    const link=e.target.closest('.sm-form a[href^="#"]');
    if(link)link.closest('dialog')?.close();
});
})();
