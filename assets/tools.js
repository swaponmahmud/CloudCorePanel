(() => {
const P=window.Panel;
const {$,$$,escape:esc,icon,api,when,modal,toast,onError}=P;
window.renderTools=async function(root,section){
    if(section==='docker'){
        const data=await api('tools.docker');
        root.innerHTML=`<section class="surface pad stack"><div class="block-top"><h2>${icon('container')}Local containers</h2><span class="tag">Read-only</span></div>
          ${data.items.length?`<div class="sheet-wrap"><table class="sheet"><thead><tr><th>Container</th><th>Image</th><th>Status</th><th>Ports</th></tr></thead>
          <tbody>${data.items.map(item=>`<tr><td>${esc(item.Names)}</td><td>${esc(item.Image)}</td><td>${esc(item.Status)}</td><td>${esc(item.Ports)}</td></tr>`).join('')}</tbody></table></div>`:
          `<div class="empty">${icon('container',34)}<b>${esc(data.message||'No containers found.')}</b><p>Use Refresh once an accessible local Docker engine is running.</p></div>`}</section>`;
        return;
    }
    const sites=await api('tools.sites');
    root.innerHTML=`<section class="surface pad stack"><div class="block-top"><h2>${icon('git-branch')}Website revisions</h2><a class="btn" href="#websites">Websites</a></div>
        <p class="quiet">Keep a private Git history of each site's index.html. Commits stay on this computer and do not publish the page.</p>
        ${sites.length?`<div class="row"><label class="site-select">Website <select class="input">${sites.map(s=>`<option value="${s.id}">${esc(s.name)}</option>`).join('')}</select></label>
        <a class="btn" id="site-files">${icon('folder',16)} Files</a><button class="btn primary" id="commit">${icon('git-commit-horizontal')} Commit index.html</button></div><div id="log"></div>`:
        '<div class="empty">Add a website, then create its starter page in Preview.</div>'}</section>`;
    if(!sites.length)return;
    const select=$('select',root),log=$('#log',root),button=$('#commit',root);
    const history=async()=>{
        const id=select.value;
        $('#site-files',root).href='#files?path='+encodeURIComponent('sites/'+sites.find(s=>String(s.id)===id).name);
        log.textContent='Loading history…';
        try{
            const {commits}=await api('tools.history',{id});
            if(id!==select.value)return;
            log.innerHTML=commits.map(c=>`<div class="record"><span class="mini-symbol">${icon('git-commit-horizontal')}</span><div class="record-name"><b>${esc(c.message)}</b><small>${esc(c.sha.slice(0,9))} · ${when(c.ts)}</small></div><button class="btn" data-revision="${esc(c.sha)}">View source</button></div>`).join('')||
                '<div class="empty">No commits yet. Create index.html in the website folder, then save the first revision.</div>';
            $$('[data-revision]',root).forEach(btn=>btn.onclick=async()=>{
                try{
                    const {content}=await api('tools.read',{id,sha:btn.dataset.revision});
                    modal('index.html · '+btn.dataset.revision.slice(0,9),`<pre class="git-source">${esc(content)}</pre>`,{wide:true});
                }catch(e){onError(e)}
            });
        }catch(e){log.textContent=e.message}
    };
    select.onchange=history;
    button.onclick=async()=>{
        const message=await P.prompt('Commit index.html','Commit message');
        if(!message)return;
        select.disabled=button.disabled=true;
        try{await api('tools.commit',{id:select.value,message});toast('Revision committed');await history()}catch(e){onError(e)}
        finally{select.disabled=button.disabled=false}
    };
    await history();
};
})();
