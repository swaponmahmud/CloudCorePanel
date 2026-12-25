(function () {
  'use strict';

  const sections = {
    websites: {
      icon: 'globe', title: 'Websites', singular: 'website', field: 'Domain name', example: 'example.com',
      intro: 'Manage domains, DNS zones and private site folders.',
      hint: 'Adding a website creates a private workspace folder and an empty DNS zone. Publishing requires a separate deployment.'
    },
    dns: {
      icon: 'network', title: 'DNS zones', singular: 'website', field: 'Domain name', example: 'example.com',
      intro: 'Prepare records locally and export zone files for your DNS provider.',
      hint: 'DNS Manager creates a private website draft and a local DNS zone. To deploy with Auto SSL, add the site from Websites or queue it later in SSL Certificates.'
    },
    databases: {
      icon: 'database', title: 'Databases', singular: 'database', field: 'Database name', example: 'customer_portal',
      intro: 'Create SQLite databases, design tables and download private backups.',
      hint: 'Each database is a separate SQLite file in private storage. Browser downloads support files up to 8 MB.'
    },
    emails: {
      icon: 'mail', title: 'Email accounts', singular: 'mailbox', field: 'Mailbox name', example: 'support',
      intro: 'Keep a directory of mailboxes by domain.',
      hint: 'Register an address here, then open Mail Server to activate it on the configured host.'
    },
    ftp: {
      icon: 'folder', title: 'FTP accounts', singular: 'FTP account', field: 'Account name', example: 'uploads',
      intro: 'Organize file transfer accounts by website.',
      hint: 'Register the account here. Open FTPS Server to manage encrypted file transfer access.'
    },
    users: {
      icon: 'users', title: 'System users', singular: 'user', field: 'Username', example: 'webteam',
      intro: 'Maintain a list of users for your hosting environment.',
      hint: 'Inventory only. Operating system and panel logins are managed separately.'
    },
    resellers: {
      icon: 'users', title: 'Resellers', singular: 'reseller', field: 'Reseller ID', example: 'partner01',
      intro: 'Track your hosting partners in one directory.',
      hint: 'Register a partner here. Use Reseller Access for logins and website limits. Archiving suspends the login until you restore it and select Resume.'
    }
  };
  const download = (name, bytes, type) => {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([bytes], {type}));
    a.download = name;
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 30000);
  };

  window.renderHosting = async function renderHosting(root, section) {
    const {api, toast, icon, escape: esc, confirm} = window.Panel;
    const cfg = {...sections[section]};
    const websites = section === 'websites';
    const databases = section === 'databases';
    const dns = section === 'dns';
    const domainAccount = section === 'emails' || section === 'ftp';
    const call = (op, data) => api('hosting.' + op, data);
    const host = document.createElement('section');
    host.className = 'cch';
    root.replaceChildren(host);

    const $ = sel => host.querySelector(sel);
    const btn = (action, label, glyph, classes = '', id = '') =>
      `<button type="button" data-h-action="${action}" data-id="${id}" class="ch-btn ${classes}" title="${esc(label)}" aria-label="${esc(label)}">${glyph ? icon(glyph,16) : ''}<span>${esc(label)}</span></button>`;
    const round = (action, label, glyph, id) => btn(action, label, glyph, 'ch-icon', id);
    const badge = (text, style = '') => `<span class="ch-badge ${style}">${esc(text)}</span>`;
    const symbol = glyph => `<span class="ch-symbol">${icon(glyph,22)}</span>`;
    const note = text => `<div class="ch-note">${icon('info',16)}<span>${esc(text)}</span></div>`;
    const empty = (glyph, title, detail, actions) =>
      `<div class="ch-empty">${symbol(glyph)}<h3>${esc(title)}</h3><p>${esc(detail)}</p>${actions || ''}</div>`;
    const heading = (glyph, title, subtitle, actions) =>
      `<header class="ch-top"><div class="ch-heading">${symbol(glyph)}<div><h2>${esc(title)}</h2><p>${esc(subtitle)}</p></div></div><div class="ch-tools">${actions}</div></header>`;
    const field = (label, name, placeholder, value = '', attrs = '') =>
      `<label class="ch-field"><span>${esc(label)}</span><input name="${name}" placeholder="${esc(placeholder)}" value="${esc(String(value))}" ${attrs}></label>`;
    const activeChip = (selected, action, name) => `<button type="button" class="ch-chip" data-h-action="${action}" aria-pressed="${selected}">${esc(name)}</button>`;
    let state = {items: [], sites: [], canManage: false};
    let page = 1, archived = false, query = '', busy = false;
    let detail = null, records = [];
    const pageSize = 12;
    const addButton = () => domainAccount && !state.sites.length
      ? btn('websites', 'Add website', 'plus', 'ch-primary')
      : btn('new', 'Add ' + cfg.singular, 'plus', 'ch-primary');

    function formDialog(title, caption, content, submitLabel, save, setup) {
      const dlg = document.createElement('dialog');
      dlg.className = 'ch-modal';
      dlg.setAttribute('aria-label', title);
      dlg.innerHTML = `
        <form autocomplete="off">
          <div class="ch-dialog-head"><h3>${esc(title)}</h3>${round('cancel','Close','x')}</div>
          <p>${esc(caption)}</p>
          <div class="ch-fields">${content}</div>
          <p class="ch-error" role="alert" hidden></p>
          <footer><button type="button" class="ch-btn" data-h-action="cancel">Cancel</button>
          <button type="submit" class="ch-btn ch-primary">${esc(submitLabel)}</button></footer>
        </form>`;
      const form = dlg.querySelector('form');
      const submit = form.querySelector('[type=submit]');
      const error = form.querySelector('.ch-error');
      dlg.addEventListener('click', e => {
        e.stopPropagation();
        if (e.target.closest('[data-h-action=cancel]') && !submit.disabled) dlg.close();
      });
      dlg.addEventListener('close', () => dlg.remove(), {once: true});
      dlg.addEventListener('cancel', e => { if (submit.disabled) e.preventDefault(); });
      form.addEventListener('submit', async e => {
        e.preventDefault();
        if (submit.disabled) return;
        error.hidden = true;
        submit.disabled = true;
        try {
          const after = await save(Object.fromEntries(new FormData(form)), form);
          dlg.close();
          if (host.isConnected && after) {
            try { await after(); } catch (err) { toast(err.message, 'error'); }
          }
        } catch (err) {
          error.textContent = err.message;
          error.hidden = false;
          submit.disabled = false;
        }
      });
      host.append(dlg);
      if (setup) setup(form);
      dlg.showModal();
      form.querySelector('input')?.focus();
    }

    function itemForm(item) {
      const creating = !item;
      const siteSelect = domainAccount
        ? `<label class="ch-field"><span>Website</span><select name="siteId" required>${state.sites.map(site=>`<option value="${site.id}">@${esc(site.name)}</option>`).join('')}</select></label>`
        : '';
      const inputs = (creating ? field(cfg.field, 'name', cfg.example, '', 'required maxlength="180" autocapitalize="none" spellcheck="false"') + siteSelect : '') +
        field('Description (optional)', 'label', 'Owner, project or purpose', item?.label || '', 'maxlength="180"');
      formDialog(creating ? 'Add ' + cfg.singular : 'Edit description', creating ? cfg.hint : item.name,
        inputs, creating ? 'Add ' + cfg.singular : 'Save changes', async data => {
          const result = creating
            ? await call('create', dns ? {...data, section:'websites', autoSSL:false} : {section, ...data})
            : await call('edit', {id: item.id, label: data.label});
          return async () => {
            if (creating) { query = ''; archived = false; page = 1; }
            toast(creating ? 'Added ' + result.name : 'Description updated');
            await loadList(creating && dns ? result.id : undefined);
          };
        });
    }

    function itemRow(item) {
      const id = item.id;
      const isArchived = !!Number(item.archived);
      const tools = [];
      let status, subline = item.label;
      if (dns) {
        subline = `${item.records} ${Number(item.records) === 1 ? 'record' : 'records'}`;
        status = badge('Local zone');
        if (!isArchived) tools.push(btn('dns', 'Edit zone', 'pencil','',id), round('export','Export BIND zone','download',id));
      } else {
        status = Number(item.parent_archived) ? badge('Website archived','ch-quiet') : badge('Inventory');
      }
      if (isArchived) {
        status = badge('Archived','ch-quiet');
        tools.push(btn('restore','Restore','rotate-ccw','',id));
      } else if (!dns) {
        tools.push(round('edit','Edit description','pencil',id), round('archive','Archive','archive',id));
      }
      const richName = `<strong>${esc(item.name)}</strong>${subline ? `<small>${esc(subline)}</small>` : ''}`;
      return `<tr>
        <td><div class="ch-resource"><span class="ch-mini">${icon(cfg.icon,17)}</span><div>${richName}
          ${item.label && subline !== item.label ? `<small>${esc(item.label)}</small>` : ''}</div></div></td>
        <td>${status}</td><td class="ch-date">${esc(item.created.split(' ')[0])}</td>
        <td><div class="ch-actions">${tools.join('')}</div></td></tr>`;
    }

    function drawRows() {
      const q = query.toLowerCase().trim();
      const matches = state.items.filter(item => !!Number(item.archived) === archived &&
        (item.name + ' ' + item.label).toLowerCase().includes(q));
      const pages = Math.ceil(matches.length / pageSize);
      page = Math.max(1, Math.min(page, pages));
      const start = (page - 1) * pageSize;
      if (!matches.length) {
        const title = q ? 'No matching entries' : archived ? 'No archived entries' : 'No ' + cfg.title.toLowerCase() + ' yet';
        const info = q ? 'Try another name or description.' : archived ? 'Archived entries stay available for restoration.' :
          domainAccount && !state.sites.length ? 'Add a website before registering an account.' : cfg.hint;
        $('.ch-content').innerHTML = empty(q ? 'search' : archived ? 'archive' : cfg.icon, title, info, q
          ? btn('clear','Clear search','x') : archived ? btn('active','Show current items','rotate-ccw') : '');
        return;
      }
      $('.ch-content').innerHTML = `
        <div class="ch-scroll"><table><thead><tr><th>${dns ? 'Zone' : cfg.field}</th><th>Status</th><th class="ch-date">Created</th><th>Actions</th></tr></thead>
        <tbody>${matches.slice(start, start + pageSize).map(itemRow).join('')}</tbody></table></div>
        <footer class="ch-foot"><span>${start + 1}–${Math.min(start + pageSize,matches.length)} of ${matches.length}</span>
        ${pages > 1 ? `<div class="ch-tools">${page > 1 ? round('prev','Previous page','chevron-left') : ''}Page ${page} of ${pages}${page < pages ? round('next','Next page','chevron-right') : ''}</div>` : ''}</footer>`;
    }

    function showList() {
      detail = null;
      const ctx = {state,archived,handle,loadList,call,formDialog,download};
      if (websites) return window.renderSitesManager(host,ctx);
      if (databases) return window.renderDBManager(host,ctx);
      const active = state.items.filter(item=>!Number(item.archived)).length;
      const hint = cfg.hint;
      host.innerHTML = `
        ${heading(cfg.icon, cfg.title, cfg.intro, addButton())}
        <div class="ch-filter"><div class="ch-chips">${activeChip(!archived,'active','Current ('+active+')')}${activeChip(archived,'archived','Archived ('+(state.items.length - active)+')')}</div>
        <div class="ch-tools"><label class="ch-find">${icon('search',16)}<input type="search" value="${esc(query)}" aria-label="Search ${cfg.title.toLowerCase()}" placeholder="Search by name"></label>${round('refresh','Refresh','refresh-cw')}</div></div>
        <div class="ch-content"></div>
        ${state.items.length ? note(hint) : ''}`;
      $('.ch-find input').addEventListener('input', e => {query = e.target.value; page = 1; drawRows();});
      drawRows();
    }

    async function loadList(openId) {
      try {
        state = websites ? await api('sites.list') : databases ? await api('db.list') : await call('list', {section});
        if (!host.isConnected) return;
        const item = state.items.find(x => Number(x.id) === Number(openId) && !Number(x.archived));
        if (item && dns) await showZone(item);
        else showList();
      } catch (e) {
        host.innerHTML = empty('info','Unable to load ' + cfg.title.toLowerCase(), e.message, btn('refresh','Retry','refresh-cw'));
      }
    }

    async function showZone(item, zone) {
      zone = zone || await call('records', {id:item.id});
      if (!host.isConnected) return;
      detail = item;
      records = zone.records;
      const actions = btn('list','All zones','chevron-left') + btn('export','Export BIND','download','',item.id) + btn('add-rr','Add record','plus','ch-primary');
      const table = records.length
        ? `<div class="ch-scroll"><table><thead><tr><th>Name</th><th>Type</th><th>Value</th><th>TTL (s)</th><th>Actions</th></tr></thead><tbody>
          ${records.map(r=>`<tr><td>${esc(r.owner)}</td><td>${badge(r.type)}</td><td class="ch-value">${r.type==='MX' ? Number(r.priority)+' ' : ''}${esc(r.value)}</td>
            <td>${Number(r.ttl)}</td><td><div class="ch-actions">${round('edit-rr','Edit record','pencil',r.id)}${round('remove-rr','Delete record','trash-2',r.id)}</div></td></tr>`).join('')}
          </tbody></table></div>`
        : empty('network','This zone is empty','Add an NS record at @ for your primary nameserver, then add the required website and mail records.');
      host.innerHTML = heading('network',item.name, `Local DNS zone · ${records.length} records${zone.serial ? ' · Serial ' + zone.serial : ''}`,actions) + table +
        note('These records stay local. Review the exported SOA and nameservers before publishing the zone with your DNS provider.');
    }

    function recordForm(record) {
      const types = {A:'192.0.2.1', AAAA:'2001:db8::1', CNAME:'target.example.com', MX:'mail.example.com', NS:'ns1.example.com', TXT:'v=spf1 -all'};
      const body = `<div class="ch-pair">${field('Name','owner','www', record?.owner ?? '@','required maxlength="253"')}
        <label class="ch-field"><span>Type</span><select name="type">${Object.keys(types).map(t=>`<option ${record?.type===t?'selected':''}>${t}</option>`).join('')}</select></label></div>
        ${field('Value','value','',record?.value,'maxlength="2048" required spellcheck="false"')}
        <div class="ch-pair">${field('TTL (seconds)','ttl','3600',record?.ttl ?? 3600,'type="number" min="0" max="2147483647" required')}
        ${field('MX priority','priority','10',record?.priority ?? 10,'type="number" min="0" max="65535" required')}</div>`;
      formDialog(record ? 'Edit DNS record' : 'Add DNS record',`Use @ for ${detail.name}, or enter a relative name such as www.`,body,'Save record',
        async data => {
          const site = detail;
          const zone = await call('saveRecord',{id:site.id, ...data, ...(record && {recordId:record.id})});
          return () => { toast('Record saved locally'); return showZone(site,zone); };
        }, form => {
          const {type,priority,value} = form.elements;
          const sync = () => {
            priority.disabled = type.value !== 'MX';
            priority.parentElement.hidden = priority.disabled;
            value.placeholder = types[type.value];
          };
          type.onchange = sync;
          sync();
        });
    }

    async function showTables(item, result) {
      result = result || await call('database', {id:item.id});
      if (!host.isConnected) return;
      detail = item;
      const server = item.engine === 'mysql';
      const actions = btn('list','All databases','chevron-left') + (server ? '' : btn('download','Download','download','',item.id)) + btn('add-table','Create table','plus','ch-primary');
      const table = result.tables.length
        ? `<div class="ch-scroll"><table><thead><tr><th>Table</th><th>Columns</th></tr></thead><tbody>${result.tables.map(t=>
          `<tr><td><strong>${esc(t.name)}</strong></td><td><div class="ch-tools">${t.columns.map(c=>badge(c.name+' · '+c.type+(Number(c.pk) ? ' · PK' : ''),Number(c.pk)?'':'ch-quiet')).join('')}</div></td></tr>`).join('')}</tbody></table></div>`
        : empty('table','No tables yet','Create the first table with an integer primary key and your own columns.');
      host.innerHTML = heading('database',item.name,(server?'MySQL / MariaDB':'SQLite')+' · '+result.tables.length+' tables',actions) + table + note(server?'Keep the internal ownership marker intact. Panel ZIP backups exclude the data on this server.':sections.databases.hint);
    }

    function tableForm() {
      const body = field('Table name','table','products','','required maxlength="63"') +
        `<div class="ch-col-tools"><strong>Columns</strong>${btn('column','Add column','plus')}</div><div class="ch-columns"></div>`;
      formDialog('Create table','An integer primary key named id will be added automatically.',body,'Create table',
        async (data, form) => {
          const db = detail;
          const columns = [...form.querySelectorAll('.ch-column')].map(row => ({
            name:row.querySelector('input').value, type:row.querySelector('select').value
          }));
          const result = await call('table',{id:db.id,table:data.table,columns});
          return () => { toast('Table created'); return showTables(db,result); };
        }, form => {
          const cols = form.querySelector('.ch-columns');
          const add = form.querySelector('[data-h-action=column]');
          const sync = () => {
            add.disabled = cols.children.length >= 20;
            cols.querySelectorAll('button').forEach(b => { b.disabled = cols.children.length === 1; });
          };
          const addRow = () => {
            const row = document.createElement('div');
            row.className = 'ch-column';
            row.innerHTML = `<input required maxlength="63" placeholder="Column name" aria-label="Column name"><select aria-label="Column type">
              ${['TEXT','INTEGER','REAL','NUMERIC','BLOB'].map(t=>`<option>${t}</option>`).join('')}</select>${round('remove-col','Remove column','x')}`;
            row.querySelector('button').onclick = () => { row.remove(); sync(); };
            cols.append(row);
            sync();
            row.querySelector('input').focus();
          };
          add.onclick = () => addRow();
          addRow();
        });
    }

    // Rebuild a restricted HTML subset from a detached, inert template.
    // Never attach user markup, links, scripts or handlers to the panel.
    function safePreview(html) {
      const template = document.createElement('template');
      template.innerHTML = html;
      const tags = new Set(('main article section nav header footer aside address figure figcaption h1 h2 h3 h4 h5 h6 ' +
        'p div span pre code kbd blockquote br hr img b em strong i u s sub sup small mark del ins a abbr q time cite ' +
        'ol ul li dl dt dd table thead tbody tfoot tr th td caption button label details summary style').split(' '));
      const attrs = new Set(['id','class','style','lang','dir','title','alt','width','height','colspan','rowspan','hidden','open']);
      const walk = (node, depth) => {
        if (node.nodeType === Node.TEXT_NODE) return esc(node.textContent);
        if (depth > 80 || node.nodeType !== Node.ELEMENT_NODE ||
          node.namespaceURI !== 'http://www.w3.org/1999/xhtml' || !tags.has(node.localName)) return '';
        const name = node.localName;
        if (name === 'style') return '<style>' + node.textContent.replace(/</g,'\\3c ') + '</style>';
        let out = '<' + name;
        for (const attr of node.attributes) {
          if (attrs.has(attr.name) || (name === 'img' && attr.name === 'src' &&
              /^data:image\/(?:png|jpeg|gif|webp);base64,[a-z0-9+/]+=*$/i.test(attr.value))) {
            out += ' ' + attr.name + '="' + esc(attr.value) + '"';
          }
        }
        out += '>';
        if (['br','hr','img'].includes(name)) return out;
        return out + Array.from(node.childNodes,child => walk(child, depth + 1)).join('') + '</' + name + '>';
      };
      const policy = "default-src 'none'; base-uri 'none'; form-action 'none'; frame-src 'none'; script-src 'none'; style-src 'unsafe-inline'; img-src data:; connect-src 'none'; object-src 'none'";
      return `<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="${policy}"><meta name="referrer" content="no-referrer"></head><body>` +
        Array.from(template.content.childNodes,n => walk(n, 0)).join('') + '</body></html>';
    }

    const starter = domain => `<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>${domain}</title>
  <style>
    body { margin:0; min-height:100vh; display:grid; place-items:center; background:#f2f7ff; color:#10254d; font-family:system-ui,sans-serif; }
    main { margin:24px; text-align:center; }
    strong { color:#1463d4; font-size:13px; letter-spacing:.08em; text-transform:uppercase; }
    h1 { margin:12px 0; font-size:clamp(28px,5vw,64px); letter-spacing:-.04em; overflow-wrap:anywhere; }
    p { margin:0; color:#4a6184; }
  </style>
</head>
<body>
  <main>
    <strong>Coming soon</strong>
    <h1>${domain}</h1>
    <p>Our website is under construction.</p>
  </main>
</body>
</html>
`;

    let revisions = {}, current = 'draft', sourceMode = false, previewError = '', canCreateDraft = false;
    async function showPreview(item) {
      detail = item;
      revisions = {};
      previewError = '';
      sourceMode = false;
      canCreateDraft = false;
      current = 'draft';
      const folder = 'sites/' + item.name;
      try {
        const listing = await api('files.list', {path:folder});
        if (listing.items.some(x => x.name === 'index.html')) {
          revisions.draft = await api('files.read', {path:folder + '/index.html'});
        } else canCreateDraft = true;
      } catch (e) {
        previewError = 'Draft unavailable. ' + e.message;
      }
      if (state.canManage && item.nginx === 'enabled') {
        try {
          Object.assign(revisions, await call('live',{id:item.id}));
        } catch (e) {
          previewError += ' Live page unavailable. ' + e.message;
        }
      }
      if (host.isConnected) drawPreview();
    }

    function drawPreview() {
      const page = revisions[current];
      const draft = current === 'draft';
      const previous = current === 'previous';
      const publish = page && revisions.live && page.version !== revisions.live.version && current !== 'live';
      const actions = btn('list','Websites','chevron-left') + btn('files','Files','folder','',detail.id)
        + round('reload-preview','Reload preview','refresh-cw',detail.id);
      const tabs = activeChip(draft,'view-draft','Draft') +
        (revisions.live ? activeChip(current === 'live','view-live','Published') : '') +
        (revisions.previous ? activeChip(previous,'view-previous','Previous') : '');
      const tools = (page ? btn('mode', sourceMode?'Preview':'View source', sourceMode?'eye':'code') : '')
        + (publish ? btn('publish-page',previous?'Restore previous':'Publish index.html',previous?'rotate-ccw':'cloud','ch-primary') : '');
      const content = !page ? empty('file-code', canCreateDraft ? 'No local index.html' : 'Draft unavailable',
        'Use a self-contained UTF-8 document of up to 512 KB in the private site folder.',
        canCreateDraft ? btn('starter','Create starter page','plus','ch-primary') : btn('files','Open Files','folder','',detail.id)) :
        sourceMode ? '<pre class="ch-source"></pre>' :
        '<iframe class="ch-preview" sandbox="" referrerpolicy="no-referrer" title="Isolated website preview"></iframe>';
      host.innerHTML = heading('globe',detail.name,'index.html · Static site preview',actions)
        + `<div class="ch-filter"><div class="ch-chips">${tabs}</div><div class="ch-tools">${tools}</div></div>`
        + (previewError ? note(previewError.trim()) : '') + content +
        note('Preview blocks scripts, links and network access. Only the complete index.html is published. Other workspace files stay private.');
      if (page) {
        if (sourceMode) $('.ch-source').textContent = page.content;
        else $('.ch-preview').srcdoc = safePreview(page.content);
      }
    }

    async function publishPage() {
      const rollback = current === 'previous';
      const object = revisions[current];
      if (!object || !revisions.live || (!rollback && current !== 'draft')) return;
      const question = rollback ? 'Restore the previous index.html?' : 'Publish index.html?';
      const description = `Replace the public page on ${detail.name} with the ${rollback ? 'previous version' : 'workspace draft'}? ` +
        'All original HTML, including embedded scripts and external references, will go live. A private copy of the current page will be retained for rollback.';
      if (!await confirm(question,description)) return;
      await call(rollback ? 'rollback' : 'publish',
        {id:detail.id, version:object.version, liveVersion:revisions.live.version});
      toast(rollback ? 'Previous page restored' : 'Published index.html');
      await showPreview(detail);
    }

    async function nginxAction(item) {
      const cmd = {local:'create',enabled:'disable',disabled:'enable'}[item.nginx];
      const root = `/var/www/cloud-core-panel/${item.name}/public`;
      const label = {create:'Deploy HTTP website',enable:'Enable website',disable:'Disable website'}[cmd];
      const message = cmd === 'disable'
        ? `Stop serving ${item.name} through Nginx and reload its configuration? Public access will be interrupted.`
        : cmd==='enable'?`Resume ${item.name} using its configured runtime and reload Nginx?`:`Serve ${item.name} over HTTP from ${root} and reload Nginx? The private folder stays separate. Configure DNS and HTTPS independently.`;
      if (!await confirm(label, message)) return;
      try {
        const response=await call('site', {id:item.id,command:cmd});
        toast(response.warning||'Nginx site updated',response.warning?'error':'success');
      } finally { await loadList(); }
    }

    async function handle(action,id) {
      const item = state.items.find(x => Number(x.id) === id);
      const record = records.find(x => Number(x.id) === id);
      switch (action) {
        case 'list':
        case 'refresh': return loadList();
        case 'clear': query = ''; page = 1; return showList();
        case 'active':
        case 'archived': archived = action === 'archived'; query = ''; page = 1; return showList();
        case 'prev': page--; return drawRows();
        case 'next': page++; return drawRows();
        case 'new': return itemForm();
        case 'edit': return itemForm(item);
        case 'websites': location.hash = '#websites'; return;
        case 'preview':
        case 'reload-preview': return showPreview(item);
        case 'starter':
          await api('files.create',{path:'sites/'+detail.name,name:'index.html',kind:'file',content:starter(detail.name)});
          toast('Created a private starter page');
          return showPreview(detail);
        case 'mode': sourceMode = !sourceMode; return drawPreview();
        case 'view-live':
        case 'view-draft':
        case 'view-previous': current = action.slice(5); return drawPreview();
        case 'publish-page': return publishPage();
        case 'files': location.hash = '#files?path=' + encodeURIComponent('sites/' + item.name); return;
        case 'dns':
          if (dns) return showZone(item);
          location.hash = '#dns?site=' + id;
          return;
        case 'nginx': return nginxAction(item);
        case 'archive':
        case 'restore': {
          const archive = action === 'archive';
          const caption = archive ? 'Archive ' + item.name + '?' : 'Restore ' + item.name + '?';
          const message = archive ? 'Hide this item from active lists and counts. Files and configuration are retained.' +
            (websites ? ' Its zone becomes read-only. Linked accounts stay in the directory.' : '') : 'Return this item to the current list.';
          if (!await confirm(caption,message)) return;
          await call(action,{id});
          toast(archive ? 'Item archived' : 'Item restored');
          return loadList();
        }
        case 'export': {
          const zone = await call('export',{id});
          download(zone.name,zone.text,'text/plain;charset=utf-8');
          return;
        }
        case 'add-rr': return recordForm();
        case 'edit-rr': return recordForm(record);
        case 'remove-rr': {
          if (!await confirm('Delete local DNS record?', `Remove the ${record.type} record for ${record.owner} in ${detail.name}?`)) return;
          const zone = await call('deleteRecord',{id:detail.id,recordId:id});
          toast('Record deleted');
          return showZone(detail,zone);
        }
        case 'tables': return showTables(item);
        case 'add-table': return tableForm();
        case 'download': {
          const result = await call('download',{id});
          download(result.name,Uint8Array.from(atob(result.base64), c => c.charCodeAt(0)),'application/vnd.sqlite3');
          return;
        }
      }
    }

    host.addEventListener('click', async e => {
      const target = e.target.closest('[data-h-action]');
      if (!target || busy || target.closest('dialog')) return;
      target.disabled = true;
      busy = true;
      try { await handle(target.dataset.hAction,Number(target.dataset.id)); }
      catch (err) { toast(err.message || 'Operation failed', 'error'); }
      finally { busy = false; target.disabled = false; }
    });
    host.innerHTML = '<div class="ch-empty" role="status">Loading ' + esc(cfg.title.toLowerCase()) + '…</div>';
    const siteId = new URLSearchParams(location.hash.split('?')[1] || '').get('site');
    await loadList(siteId);
  };
})();
