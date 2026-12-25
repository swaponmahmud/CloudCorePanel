(() => {
'use strict';
const P=window.Panel;
const {api,boot,modal,icon,escape:esc,$,$$,onError,toast}=P;
const field=(label,name,attrs='')=>`<label>${label}<input required class="input" name="${name}" ${attrs}></label>`;
const secret=(label,name='password',current=false)=>field(label,name,`type="password" minlength="12" maxlength="72" autocomplete="${current?'current':'new'}-password"`);
const button=(id,name,glyph,primary=false)=>`<button type="button" data-cmd="${id}" class="btn ${primary?'primary':''}">${icon(glyph,15)}${name}</button>`;
function form(title,fields,submit,send,wide=false){
    const d=modal(title,`<form class="stack">${fields}<div class="inline-error" role="alert" hidden></div>
      <div class="form-actions"><button type="button" class="btn">Cancel</button><button type="submit" class="btn primary">${submit}</button></div></form>`,{wide});
    $('.form-actions button[type=button]',d).onclick=()=>d.close();
    $('form',d).onsubmit=async e=>{
        e.preventDefault();
        const f=e.currentTarget,err=$('.inline-error',d),b=$('button[type=submit]',d);
        b.disabled=true;err.hidden=true;
        try{
            const data=Object.fromEntries(new FormData(f));
            if(data.repeat && data.repeat!==(data.newPassword||data.password)) throw Error('Passwords do not match.');
            delete data.repeat;
            await send(data);
            d.close();
        }catch(error){err.textContent=error.message;err.hidden=false;b.disabled=false;}
    };
    return d;
}
const table=(labels,rows)=>`<div class="sheet-wrap"><table class="sheet"><thead><tr>${labels.map(t=>`<th>${t}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div>`;
const editor=(text,ro=false)=>`<label>index.html<textarea class="input rp-code" name="draft" ${ro?'readonly':'required'} spellcheck="false">${esc(text)}</textarea></label>`;
const tag=(label,green=false)=>`<span class="tag ${green?'green':''}">${esc(label)}</span>`;
window.renderPartners=async function(root){
    const {items,sites}=await api('reseller.list');
    const refresh=()=>root.isConnected && window.renderPartners(root);
    const rows=items.map(r=>{
        const owned=sites.filter(s=>s.owner===r.id);
        return `<tr data-id="${r.id}"><td><b>${esc(r.name)}</b><br><small>${esc(r.label)}</small></td>
         <td>${esc(r.username||'—')}</td><td>${!r.username?tag('Unassigned'):r.active?tag('Active',true):tag('Suspended')}</td>
         <td>${r.username?`${owned.length} / ${r.quota}`:'—'}</td>
         <td><div class="row">${!r.username?button('provision','Grant access','user-plus',true):
            button('quota','Limit','settings-2')+button('reset','Reset password','key-round')+
            (r.active?button('suspend','Suspend','pause'):button('resume','Resume','play'))}</div></td></tr>`;
    });
    const drafts=sites.map(s=>`<tr data-id="${s.site}"><td><b>${esc(s.name)}</b></td>
         <td>${esc(items.find(i=>i.id===s.owner)?.name||'Archived reseller')}</td>
         <td>${s.revision?`Revision ${s.revision}`:'No draft'}</td><td>${s.revision?button('review','Review HTML','file-code'):''}</td></tr>`);
    root.innerHTML=`<div class="stack rp-wrap"><section class="surface"><div class="rp-head">
        <div><h2>Panel logins</h2><p class="quiet">Give partners access to their own websites and DNS drafts. You control publishing.</p></div>
        <a class="btn primary" href="#resellers">${icon('briefcase-business',16)} Manage resellers</a></div>
        ${rows.length ? table(['Reseller','Login','Status','Websites','Access'],rows):
          '<p class="rp-empty">Add a reseller first, then grant access here.</p>'}</section>
        <section class="surface"><div class="rp-head"><div><h2>Partner websites</h2><p class="quiet">Review each submitted draft before copying it to your workspace.</p></div><a class="btn" href="#websites">Websites</a></div>
        ${drafts.length?table(['Domain','Reseller','HTML','Action'],drafts):'<p class="rp-empty">No websites submitted yet.</p>'}</section></div>`;
    root.onclick=async e=>{
        const b=e.target.closest('[data-cmd]');if(!b)return;
        const id=Number(b.closest('tr').dataset.id),op=b.dataset.cmd;
        const r=items.find(i=>i.id===id);
        const apply=async data=>{await api('reseller.'+op,{id,...data});toast('Reseller access updated');await refresh()};
        try{
            if(op==='review'){
                const d=await api('reseller.review',{id});
                const review=form('Review '+d.name,`<p class="quiet">Revision ${d.revision}. Import creates a workspace index.html only if one does not exist. Copy the source to merge changes in File Manager.</p>`+editor(d.draft,true)+button('copy','Copy source','copy'),'Import draft',async()=>{
                    await api('reseller.import',{id,revision:d.revision});toast('Draft copied to the website workspace');
                },true);
                $('[data-cmd=copy]',review).onclick=async event=>{
                    const copy=event.currentTarget;
                    try{await navigator.clipboard.writeText(d.draft);copy.textContent='Copied'}
                    catch{const area=$('textarea',review);area.focus();area.select();copy.textContent='Press Ctrl+C to copy'}
                };
            }else if(op==='suspend'||op==='resume'){
                if(await P.confirm((op==='suspend'?'Suspend ':'Resume ')+r.username+'?',op==='suspend'?'This ends panel access. Published websites stay online.':'The partner can sign in again.'))await apply({});
            }else{
                const titles={provision:'Grant access',reset:'Reset password',quota:'Set website limit'};
                const login=/^[a-z0-9][a-z0-9_.-]{2,31}$/.test(r.name)?r.name:'';
                const fields=(op==='provision'?field('Login name','username',`autocomplete="off" minlength="3" maxlength="32" placeholder="partner01" value="${esc(login)}"`):'')+
                    (op!=='reset'?field('Website limit','quota',`type="number" min="1" max="500" value="${r.quota||5}"`):'')+
                    (op!=='quota'?secret('New password')+secret('Confirm password','repeat')+'<p class="quiet">Use 12–72 bytes. Send credentials privately. A reset ends previous sessions.</p>':'');
                form(titles[op]+' · '+r.name,fields,titles[op],apply);
            }
        }catch(err){onError(err)}
    };
};
async function zone(site){
    const id=site.id;
    const records=await api('partner.records',{id});
    const d=modal('DNS drafts · '+site.name,'<div class="stack rp-zone"></div>',{wide:true});
    const root=$('.rp-zone',d);
    function paint({records}){
        root.innerHTML=`<p class="quiet">${records.length} of 100 records. The administrator can review this zone. Add an NS record at @ to enable BIND export.</p>
        <div class="row">${button('add','Add record','plus',true)}${button('export','Export zone','download')}</div>${records.length?
        table(['Name','Type','Value','TTL','Actions'],records.map(r=>`<tr data-row="${r.id}"><td>${esc(r.owner)}</td><td>${esc(r.type)}</td>
            <td class="rp-value">${r.type==='MX'?r.priority+' ':''}${esc(r.value)}</td><td>${r.ttl}</td><td><div class="row">${button('edit','Edit','pencil')}${button('remove','Delete','trash-2')}</div></td></tr>`)):
            '<p class="rp-empty">No records for this domain.</p>'}`;
        root.onclick=async e=>{
            const b=e.target.closest('[data-cmd]');if(!b)return;
            const op=b.dataset.cmd,r=records.find(x=>x.id===Number(b.closest('tr')?.dataset.row));
            try{
                if(op==='export'){
                    const file=await api('partner.export',{id});
                    const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([file.text],{type:'text/plain'}));
                    a.download=file.name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000);
                }else if(op==='remove'){
                    if(await P.confirm('Delete DNS draft?',r.owner+' · '+r.type+' · '+r.value)){
                        paint(await api('partner.deleteRecord',{id,recordId:r.id}));await home();
                    }
                }else{
                    const f=form(r?'Edit record':'Add record',field('Relative name','owner',`value="${esc(r?.owner||'@')}"`)+
                      `<label>Type<select class="input" name="type">${['A','AAAA','CNAME','MX','NS','TXT'].map(t=>`<option ${r?.type===t?'selected':''}>${t}</option>`).join('')}</select></label>`+
                      field('Value','value',`value="${esc(r?.value)}"`)+field('TTL in seconds','ttl',`type="number" min="0" value="${r?.ttl??3600}"`)+
                      field('MX priority','priority',`type="number" min="0" max="65535" value="${r?.priority??10}"`),'Save draft',async data=>{
                        paint(await api('partner.saveRecord',{id,recordId:r?.id,...data}));await home();
                      });
                    const select=$('select',f);
                    select.onchange=()=>{$('[name=priority]',f).parentNode.hidden=select.value!=='MX'};select.onchange();
                }
            }catch(err){onError(err)}
        };
    }
    paint(records);
}
async function home(){
    const {sites,quota}=await api('partner.home'),root=$('#partner-main');
    root.innerHTML=`<div class="rp-head rp-title"><div><h1>My websites</h1><p class="quiet">Prepare HTML and DNS drafts for administrator review.</p></div>
        ${button('create','Add website','plus',true)}</div>
      <section class="surface rp-wrap"><div class="rp-head"><div><h2>Website allowance</h2>
        <p class="quiet">${sites.length} of ${quota} used</p></div><progress value="${sites.length}" max="${quota}"></progress></div>
        ${sites.length?table(['Domain','HTML draft','DNS records','Actions'],sites.map(s=>`<tr data-site="${s.id}">
            <td><b>${esc(s.name)}</b></td><td>${s.revision?tag('Revision '+s.revision,true):tag('Empty')}</td><td>${s.records}</td>
            <td><div class="row">${button('html','Edit HTML','file-code')}${button('zone','DNS','network')}</div></td></tr>`)):
            '<p class="rp-empty">Add your first domain to start a website draft.</p>'}</section>`;
    $('[data-cmd=create]',root).disabled=sites.length>=quota;
    root.onclick=async e=>{
        const b=e.target.closest('[data-cmd]');if(!b)return;
        const site=sites.find(s=>s.id===Number(b.closest('tr')?.dataset.site));
        try{
            if(b.dataset.cmd==='create'){
                form('Add website',field('Domain','name','placeholder="example.com" maxlength="180"'),'Add website',async data=>{
                    await api('partner.create',data);await home();
                });
            }else if(b.dataset.cmd==='html'){
                const d=await api('partner.draft',{id:site.id});
                form('Draft · '+site.name,editor(d.draft||`<!doctype html>\n<meta charset="utf-8">\n<title>${site.name}</title>\n<h1>${site.name}</h1>`)+
                    '<p class="quiet">Up to 128 KB. Saving a new revision submits it for review.</p>','Save revision',async data=>{
                    await api('partner.save',{id:site.id,revision:d.revision,...data});await home();toast('Revision saved');
                },true);
            }else await zone(site);
        }catch(err){onError(err)}
    };
}
window.renderPartnerPortal=()=>{
    history.replaceState({},'',location.pathname);
    document.title=boot.brand+' · Reseller';
    document.documentElement.dataset.theme=localStorage.getItem('ccp.theme')==='dark'?'dark':'light';
    $('#app').innerHTML=`<div class="rp-portal"><header class="rp-head surface">
        <div class="row"><img src="assets/mark.svg" width="36" alt=""><div><h2>${esc(boot.brand)}</h2><small>Reseller · ${esc(boot.username)}</small></div></div>
        <div class="row">${button('password','Password','key-round')}${button('logout','Sign out','log-out')}</div>
        </header><main id="partner-main"></main></div>`;
    $('[data-cmd=logout]').onclick=()=>api('logout').then(()=>location.reload()).catch(onError);
    $('[data-cmd=password]').onclick=()=>form('Change password',secret('Current password','password',true)+secret('New password','newPassword')+secret('Confirm password','repeat'),'Change password',async data=>{
        await api('partner.password',data);location.reload();
    });
    home().catch(onError);
};
})();
