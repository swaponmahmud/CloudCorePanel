(() => {
  'use strict';
  const {api, icon, escape: esc, toast, modal, bytes, when, $, $$} = window.Panel;
  const views = new WeakMap();
  const engines = {mysql:'MySQL', sqlserver:'SQLServer', mongodb:'MongoDB', redis:'Redis', postgresql:'PgSQL', sqlite:'SQLite'};
  const button = (key, label, glyph, classes = 'ch-btn', attrs = '') =>
    `<button type="button" data-db="${key}" class="${classes}" ${attrs}>${glyph ? icon(glyph,16) : ''}${esc(label)}</button>`;
  const small = (key,label,glyph,disabled = false) => button(key,'',glyph,'ch-btn ch-icon',
    `aria-label="${esc(label)}" title="${esc(label)}" ${disabled?'disabled':''}`);
  const link = (key,label,glyph) => button(key,label,glyph,'dbm-link');
  const store = (app,title) => `<a class="btn" href="#apps?id=${app}">${icon('package',16)} ${esc(title)}</a>`;
  const note = '<label class="ch-field">Note (optional)<input name="label" maxlength="180" placeholder="Project or purpose"></label>';
  const nameField = mysql => `<label class="ch-field dbm-name">Database name
    <input name="name" required autocapitalize="none" spellcheck="false" maxlength="${mysql?60:63}" pattern="[a-z][a-z0-9_]*" placeholder="customer_portal">
    <small>Start with a lowercase letter. Use letters, numbers and underscores.${mysql?' The panel adds the prefix ccp_.':''}</small></label>`;
  const permissionField = value => `<label class="ch-field">Local user permissions<select name="permission">
    <option value="read">Read only</option><option value="write" ${value==='write'?'selected':''}>Read and write</option>
    </select></label>`;
  const passwordField = `<div class="ch-field dbm-password"><label for="dbm-secret">New application password</label>
    <div class="dbm-secret"><input id="dbm-secret" name="password" type="password" autocomplete="new-password" required minlength="12" maxlength="64">
    ${small('show','Show password','eye')}${small('generate','Generate password','refresh-cw')}</div>
    <small>Use 12–64 printable ASCII characters without spaces, quotes or backslashes. Save it now. The panel does not keep a copy.</small></div>`;

  function bindPassword(form) {
    const field = form.elements.password, toggle = $('[data-db="show"]',form);
    function reveal(show) {
      field.type = show ? 'text' : 'password';
      toggle.title = show ? 'Hide password' : 'Show password';
      toggle.setAttribute('aria-label', toggle.title);
      toggle.innerHTML = icon(show?'eye-off':'eye',16);
    }
    toggle.onclick = () => reveal(field.type === 'password');
    $('[data-db="generate"]',form).onclick = () => {
      const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-';
      field.value = Array.from(crypto.getRandomValues(new Uint8Array(24)), b=>alphabet[b & 63]).join('');
      reveal(true);
      field.select();
    };
  }

  function info(title, body) {
    const box = modal(title, `<div class="dbm-info">${body}</div>`);
    box.querySelectorAll('a').forEach(a => a.addEventListener('click', () => box.close()));
    return box;
  }

  window.renderDBManager = function(host, ctx) {
    const state = ctx.state;
    const requested = new URLSearchParams(location.hash.split('?')[1]).get('engine');
    const ui = views.get(host) || {
      engine:Object.hasOwn(engines,requested) ? requested :
        state.items.length && state.items.every(x=>x.engine==='sqlite') ? 'sqlite' : 'mysql',
      bin:false, query:'', filter:'', page:1, limit:10, sort:0
    };
    views.set(host,ui);
    host.innerHTML = '<section class="cm-page dbm" aria-label="Databases"></section>';
    const root = host.firstElementChild;
    const find = selector => $(selector,root);
    const isServer = () => ui.engine === 'mysql';
    const inventory = () => state.items.filter(x => x.engine === ui.engine);
    const archived = item => !!Number(item.archived);
    function reset() {
      Object.assign(ui, {query:'',filter:'',page:1,sort:0});
    }
    function changeTab(engine) {
      ui.engine = engine;
      history.replaceState(history.state,'','#databases?engine='+engine);
      ui.bin = false;
      reset();
      draw();
      find('[data-engine][aria-pressed=true]').focus({preventScroll:true});
    }

    let policy, policyError = '';
    function backupStrip() {
      const area = find('.dbm-schedule');
      if (!area) return;
      const schedule = policy?.schedule;
      if (!schedule) {
        area.innerHTML = policyError
          ? `<span>${esc(policyError)}</span> ${link('retry','Retry')}` : '<span>Checking schedule…</span>';
        return;
      }
      const worker = schedule.checked && Date.now()/1000 - schedule.checked < 1800;
      const status = !policy.available ? 'ZipArchive required' : !schedule.enabled ? 'Off' :
        `Daily at ${schedule.time} ${schedule.timezone} · ${worker?'Worker active':'Waiting for worker'}`;
      area.innerHTML = `<button type="button" class="dbm-switch" role="switch" aria-checked="${!!schedule.enabled}"
        data-db="schedule" aria-label="Configure automatic panel backups"></button>
        <span>${esc(status)}</span> <a href="#backups">Backup settings ${icon('chevron-right',14)}</a>`;
    }
    async function readPolicy() {
      policyError = '';
      backupStrip();
      try { policy = await api('backups.list'); }
      catch (err) { policyError = err.message || 'Schedule unavailable'; }
      if (root.isConnected) backupStrip();
    }
    function configureSchedule() {
      const {schedule,available} = policy;
      ctx.formDialog('Auto Backup Database',
        'This changes the daily ZIP schedule for the whole panel. It includes SQLite files and excludes MySQL data. A worker must run on the host.',
        `<label class="dbm-checkbox"><input type="checkbox" name="enabled" ${schedule.enabled?'':'checked'}> Enable daily panel backups</label>
        <label class="ch-field">Start at or after (${esc(schedule.timezone)})<input type="time" name="time" required value="${esc(schedule.time)}"></label>
        <small>Keep the latest ${Number(policy.dailyLimit)} daily backups. ${available?'Check the worker in Backup settings.':'Enable PHP ZipArchive before turning on backups.'}</small>`,
        'Save schedule', async data => {
          if (data.enabled && !available) throw new Error('Enable PHP ZipArchive first.');
          policy = await api('backups.schedule',{enabled:!!data.enabled,time:data.time});
          return () => { backupStrip(); toast('Backup schedule saved'); };
        });
    }

    function setup() {
      const box = info('MySQL advanced setup', `<p>${state.mysql?'MySQL is configured. Use Sync all to check the connection.':'Connect a local MySQL or MariaDB server to enable database management.'}</p>
        <ol><li>Install the server and enable the PHP PDO MySQL extension.</li>
        <li>Set <code>CCP_MYSQL_DSN</code> for localhost or a Unix socket. Supply <code>CCP_MYSQL_USER</code> and <code>CCP_MYSQL_PASSWORD</code> in the protected panel service configuration. Use a dedicated account restricted to the <code>ccp_</code> prefix.</li>
        <li>Restart the panel and refresh this page.</li></ol>
        <p>Local application accounts are ${state.users?'enabled':'disabled'}. Review the grants in MYSQL.md before setting <code>CCP_MYSQL_APP_USERS=1</code>.</p>
        <div class="dbm-links">${store('mariadb','MariaDB in App Store')}${button('sqlite','Use SQLite',null,'btn primary')}</div>`);
      $('[data-db="sqlite"]',box).onclick = () => { box.close(); changeTab('sqlite'); };
    }

    function addDatabase() {
      const mysql = isServer();
      if (mysql && !state.mysql) return setup();
      const users = mysql && state.users;
      const fields = mysql ? `<label class="ch-field">Character set<select name="charset"><option value="utf8mb4">utf8mb4</option><option value="latin1">latin1</option></select></label>` : '';
      const account = users ? `<label class="dbm-checkbox"><input type="checkbox" name="account"> Create a local application user</label>
        <fieldset class="dbm-account" disabled hidden>
        <label class="ch-field">Username<input name="username" maxlength="18" pattern="[a-z][a-z0-9_]*" required placeholder="app_user" autocomplete="off">
        <small>The panel adds ccpu_ and a unique suffix. Connections are local only.</small></label>
        ${passwordField}${permissionField('read')}</fieldset>` : '';
      ctx.formDialog('Add DB', mysql ? 'Create a database on the local MySQL / MariaDB server.' : 'Create a private SQLite file.',
        nameField(mysql)+fields+account+note, 'Add database', async data => {
          const {account, ...values} = data;
          const result = await api('db.create',{engine:ui.engine,...values});
          return async () => {
            reset();
            ui.bin = false;
            if (result.username || result.warning) info('Database created',
              `<p>Database <strong>${esc(result.name)}</strong></p>
              ${result.username?`<p>Local application user <code>${esc(result.username)}</code></p>`:''}
              ${result.warning?`<p role="alert">${esc(result.warning)}</p>`:''}`);
            else toast('Added '+result.name);
            await ctx.loadList();
          };
        }, form => {
          if (!users) return;
          const options = $('fieldset',form);
          form.elements.account.onchange = e => { options.hidden = options.disabled = !e.target.checked; };
          bindPassword(form);
        });
    }

    function editAccount(item, permission) {
      ctx.formDialog(permission?'Change permissions':'Change password',
        `Local application user ${item.username} on ${item.name}. Enter the current password for this application user.`,
        `<label class="ch-field">Current application password<input name="currentPassword" required type="password" autocomplete="off" maxlength="64"></label>`
        + (permission ? permissionField(item.permission) : passwordField),
        'Save changes', async data => {
          await api(permission?'db.permission':'db.password',{id:item.id,confirm:true,...data});
          return async () => { toast(permission?'Permissions updated':'Application password updated'); await ctx.loadList(); };
        }, permission ? null : bindPassword);
    }

    function importFile() {
      ctx.formDialog('Import SQLite database','Restore a panel-format SQLite backup as a new private database. Maximum file size is 2 MiB.',
        nameField(false)+'<label class="ch-field">SQLite file<input type="file" name="file" required accept=".sqlite,.sqlite3,.db"></label>'+note,
        'Import', async ({name,label,file}) => {
          if (!file.size || file.size > 2*1024*1024) throw new Error('Select a non-empty file up to 2 MiB.');
          const buffer = new Uint8Array(await file.arrayBuffer());
          let binary = '';
          for (let i=0;i<buffer.length;i+=16384) binary += String.fromCharCode(...buffer.subarray(i,i+16384));
          const result = await api('db.import',{name,label,base64:btoa(binary)});
          return async () => {
            ui.bin = false;
            reset();
            toast('Imported '+(result.name || name));
            await ctx.loadList();
          };
        });
    }

    function toolbar(mysql) {
      const count = inventory().filter(archived).length;
      const status = !mysql ? 'Private storage' : !state.mysql ? 'Setup required' :
        state.version ? state.version+(state.synced?' · Synced '+when(state.synced):'') : 'Configured · '+(state.location || 'Local server');
      const admin = state.phpMyAdmin && /^https?:\/\//i.test(state.phpMyAdmin)
        ? `<a class="ch-btn" href="${esc(state.phpMyAdmin)}" target="_blank" rel="noopener noreferrer">phpMyAdmin ${icon('external-link',14)}</a>`
        : button('admin','phpMyAdmin','external-link');
      return `<div class="dbm-tools">
        <div class="ch-tools">
          ${ui.bin ? button('bin','Back to databases','arrow-left','ch-btn ch-primary') :
            button('new','Add DB','plus','ch-btn ch-primary')}
          ${!ui.bin && mysql ? `${button('root','Root password','key-round','ch-btn','title="Root password guidance"')}${admin}
            ${button('remote','Remote DB','server','ch-btn','title="Remote database availability"')}${button('setup','Advanced setup','settings-2')}` : ''}
          ${!ui.bin && !mysql ? button('import','Import database','upload') : ''}
        </div>
        ${ui.bin ? '<strong>Recycle Bin</strong>' : button('bin','Recycle Bin'+(count?' ('+count+')':''),'trash-2')}
      </div>
      <div class="dbm-tools dbm-filters">
        <div class="ch-tools">
          <span class="dbm-status ${!mysql||state.version?'is-ready':''}">${esc(status)}</span>
          ${!ui.bin ? link('sync','Sync all','refresh-ccw') : ''}
          ${mysql && !ui.bin ? link('get','Get DB from server','cloud-download') : ''}
        </div>
        <div class="ch-tools">
          <select class="dbm-select" aria-label="Filter databases" data-filter>
            <option value="">All DBs</option>
            ${Object.entries(mysql?{users:'With a user',none:'No user'}:{available:'Available',missing:'File missing'}).map(([value,label]) =>
              `<option value="${value}" ${ui.filter===value?'selected':''}>${label}</option>`).join('')}
          </select>
          <label class="ch-find">${icon('search',16)}<input type="search" aria-label="Search databases" placeholder="Search databases" value="${esc(ui.query)}"></label>
          ${small('refresh','Refresh databases','refresh-cw')}
        </div>
      </div>${state.warning ? `<div class="ch-note" role="alert">${icon('triangle-alert',16)}${esc(state.warning)}</div>` : ''}`;
    }

    function row(item) {
      const mysql = isServer();
      const ready = mysql ? state.mysql && item.verified !== false : item.bytes != null;
      const usable = ready && !ui.bin;
      const editable = usable && item.username && state.users && item.permission!=='wordpress';
      const ops = ui.bin ? link('restore','Restore','archive-restore') :
        (usable && mysql && state.phpMyAdmin && /^https?:\/\//i.test(state.phpMyAdmin)
          ? `<a class="dbm-link" href="${esc(state.phpMyAdmin)}" target="_blank" rel="noopener noreferrer" title="Sign in separately at phpMyAdmin">phpMyAdmin ${icon('external-link',12)}</a>` : '') +
        (usable ? link('tables','Tables') : '') + link('edit','Edit') + link('archive','Archive');
      return `<tr data-id="${Number(item.id)}">
        <td><input type="checkbox" data-pick aria-label="Select ${esc(item.name)}"></td>
        <td>${usable ? link('tables',item.name) : `<strong>${esc(item.name)}</strong>`}
          ${!ready ? `<small>${mysql ? state.mysql?'Could not verify':'Setup required':'File missing'}</small>` :
            item.tables != null ? `<small>${Number(item.tables)} table${Number(item.tables)===1?'':'s'}${mysql&&item.charset?' · '+esc(item.charset):''}</small>` : ''}</td>
        ${mysql ? `<td data-label="Username">${esc(item.username || '—')}
            ${item.username ? `<small>${editable ? link('permission',item.permission==='read'?'Read only':'Read and write') :
              item.permission==='wordpress'?'WordPress':item.permission==='read'?'Read only':'Read and write'}</small>`:''}</td>
          <td data-label="Password">${editable ? link('password','Change','key-round') : '—'}</td>` : ''}
        <td data-label="Size">${bytes(item.bytes)}</td>
        <td data-label="Backup">${usable ? button('export',mysql?'Export SQL':'Download',null,'dbm-link',mysql ?
          'title="Panel-format InnoDB tables only, up to 8 MiB and 50,000 rows"' : 'title="Download SQLite file up to 8 MiB"') : '—'}</td>
        <td data-label="Location">${esc(item.location || (mysql?'Local server':'Private file'))}</td>
        <td data-label="Note">${esc(item.label || '—')}</td>
        <td><div class="dbm-ops">${ops}</div></td>
      </tr>`;
    }
    function empty(filtered) {
      let title, body, action;
      if (filtered) {
        title = 'No matching databases';
        body = 'Try a different name, username or note.';
        action = button('clear','Clear filters','x');
      } else if (ui.bin) {
        title = 'Recycle Bin is empty';
        body = 'Archived databases stay on disk and can be restored from here.';
        action = link('bin','Back to databases','arrow-left');
      } else if (isServer() && !state.mysql) {
        title = 'Connect MySQL or MariaDB';
        body = 'Set up a local server to create and manage databases. SQLite is ready for private files.';
        action = button('setup','Set up MySQL','settings-2','ch-btn ch-accent')+button('sqlite','Use SQLite');
      } else {
        title = 'No '+engines[ui.engine]+' databases yet';
        body = isServer() ? 'Create a database with the ccp_ prefix on this server.' : 'Create a private file or import a panel backup.';
        action = button('new','Add DB','plus','ch-btn ch-accent');
      }
      return `<div class="ch-empty"><span class="ch-symbol">${icon(filtered?'search':ui.bin?'archive':'database',24)}</span>
        <h3>${title}</h3><p>${body}</p><div class="ch-tools">${action}</div></div>`;
    }

    function rows() {
      const q = ui.query.toLowerCase().trim();
      const filters = {users:x=>!!x.username,none:x=>!x.username,available:x=>x.bytes!=null,missing:x=>x.bytes==null};
      const items = inventory().filter(item => archived(item) === ui.bin &&
        (!ui.filter || filters[ui.filter](item)) && [item.name,item.label,item.username].join(' ').toLowerCase().includes(q));
      if (ui.sort) items.sort((a,b)=>ui.sort*a.name.localeCompare(b.name));
      const last = Math.max(1,Math.ceil(items.length/ui.limit));
      ui.page = Math.max(1, Math.min(ui.page,last));
      const start = (ui.page-1)*ui.limit;
      const page = items.slice(start,start+ui.limit);
      find('.dbm-results').innerHTML = `<div class="dbm-scroll"><table aria-label="${engines[ui.engine]} databases">
        <thead><tr><th><input type="checkbox" data-all aria-label="Select this page" ${page.length?'':'disabled'}></th>
          <th aria-sort="${ui.sort>0?'ascending':ui.sort<0?'descending':'none'}">
            ${link('sort','Database name',ui.sort>0?'arrow-up':ui.sort<0?'arrow-down':'arrow-up-down')}</th>
          ${isServer()?'<th>Username</th><th>Password</th>':''}<th>Size</th><th>Backup</th>
          <th>Location</th><th>Note</th><th>Operations</th>
        </tr></thead><tbody>${page.map(row).join('')}</tbody></table></div>
        ${page.length?'':empty(q||ui.filter)}
        <div class="ch-foot">
          <div class="ch-tools">${button('bulk',ui.bin?'Restore selected':'Archive selected',ui.bin?'archive-restore':'archive','ch-btn','disabled')}
          <span role="status">${items.length?start+1:0}–${start+page.length} of ${items.length}</span></div>
          <div class="ch-tools">
            <select class="dbm-select" aria-label="Rows per page" data-limit>${[10,20,50].map(n=>`<option value="${n}" ${ui.limit===n?'selected':''}>${n} / page</option>`).join('')}</select>
            ${small('prev','Previous page','chevron-left',ui.page===1)} Page ${ui.page} of ${last}
            ${small('next','Next page','chevron-right',ui.page===last)}
          </div>
        </div>`;
    }

    function draw() {
      const tabs = `<nav class="cm-tabs" aria-label="Database engines">${Object.entries(engines).map(([key,label]) =>
        button('tab',label,null,'',`data-engine="${key}" aria-pressed="${key===ui.engine}"`)).join('')}</nav>`;
      function positionTab() {
        const bar = find('.cm-tabs');
        if (bar.scrollWidth <= bar.clientWidth) return;
        const selected = find('[data-engine][aria-pressed=true]');
        bar.scrollLeft = selected.offsetLeft - (bar.clientWidth-selected.offsetWidth)/2;
      }
      if (!isServer() && ui.engine !== 'sqlite') {
        const available = ui.engine==='redis' || ui.engine==='postgresql';
        const name = ui.engine==='postgresql'?'PostgreSQL':engines[ui.engine];
        root.innerHTML = tabs + `<div class="cm-box ch-empty">
          <span class="ch-symbol">${icon('server',24)}</span><h3>${name}</h3>
          <p>${available?`Install ${name} on a supported host through the App Store. Manage it with its own client.`:
            `The panel has no ${name} connector. Use MySQL, MariaDB or SQLite for built-in database tools.`}</p>
          <div class="dbm-links">${available?store(ui.engine,'View in App Store'):button('mysql','MySQL')+button('sqlite','SQLite')}</div></div>`;
        positionTab();
        return;
      }
      root.innerHTML = tabs + `<aside class="cm-box dbm-backups">
        <div class="ch-heading"><span class="ch-mini">${icon('database-backup',18)}</span><div>
        <strong>Auto Backup Database</strong><p>Daily panel backups include SQLite files. Back up MySQL data separately.</p></div></div>
        <div class="dbm-schedule"></div></aside>
        <section class="cm-box dbm-panel">${toolbar(isServer())}<div class="dbm-results"></div>
          ${ui.bin?`<div class="ch-note">${icon('info',16)}Archiving only hides a database. Files, data and user access stay in place.</div>`:''}
        </section>`;
      positionTab();
      rows();
      backupStrip();
    }

    async function sync(report) {
      if (isServer() && !state.mysql) return setup();
      Object.assign(state,await api('db.sync'));
      if (!root.isConnected) return;
      draw();
      const managed = (report ? inventory() : state.items).filter(x=>!archived(x));
      const verified = managed.filter(x=>x.verified).length;
      if (!report) {
        if (state.warning) toast(state.warning,'error');
        else toast(`Verified ${verified} managed database${verified===1?'':'s'}`);
        return;
      }
      info('Get DB from server',`<p>${esc(state.warning || state.location)} · ${verified} of ${managed.length} verified</p>
        <p>The panel checks existing databases against their ownership markers. Unmanaged databases stay private on the server.</p>
        ${managed.map(x=>`<div class="dbm-check"><strong>${esc(x.name)}</strong>
        <span>${x.verified ? `${Number(x.tables)} tables · ${bytes(x.bytes)}` : 'Unverified'}</span></div>`).join('')}`);
    }

    async function batch() {
      const selected = $$('[data-pick]:checked',root).map(input=>Number(input.closest('tr').dataset.id));
      if (!selected.length) return;
      const action = ui.bin ? 'restore' : 'archive';
      const ok = await window.Panel.confirm((ui.bin?'Restore ':'Archive ')+selected.length+' selected databases?',
        ui.bin ? 'Return the selection to the active list.' : 'Hide the selection from active lists. Data, files and user access stay in place.');
      if (!ok || !root.isConnected) return;
      let done = 0;
      try {
        for (const id of selected) {
          await ctx.call(action,{id});
          done++;
        }
        toast(done+(ui.bin?' restored':' archived'));
      } catch (err) {
        toast(`${done} of ${selected.length} completed. ${err.message}`,'error');
      }
      if (root.isConnected) await ctx.loadList();
    }

    async function action(key, target) {
      const id = Number(target.closest('tr')?.dataset.id);
      const item = state.items.find(x=>Number(x.id)===id);
      switch (key) {
        case 'tab': return changeTab(target.dataset.engine);
        case 'mysql': case 'sqlite': return changeTab(key);
        case 'schedule': return configureSchedule();
        case 'retry': return readPolicy();
        case 'refresh': return ctx.loadList();
        case 'bin': ui.bin = !ui.bin; reset(); return draw();
        case 'clear': reset(); return draw();
        case 'sort': ui.sort = ui.sort>0?-1:1; ui.page = 1; return rows();
        case 'prev': ui.page--; return rows();
        case 'next': ui.page++; return rows();
        case 'new': return addDatabase();
        case 'setup': return setup();
        case 'root': return info('Root password',`<p>Manage the root password directly on the database server. The panel uses a dedicated service account and cannot read or reset root credentials.</p>
          <p>For a local application account, use Change in its Password column. You will need that account’s current password.</p>`);
        case 'remote': return info('Remote DB',`<p>Only local MySQL and MariaDB servers are supported. Remote hosts and remote user grants are unavailable.</p>
          <p>Use a database client on the remote host to manage its databases.</p>`);
        case 'admin': return info('phpMyAdmin',`<p>Install phpMyAdmin on a supported host and configure private web access. Set <code>CCP_PHPMYADMIN_URL</code> in the panel service, then restart the panel.</p>
          <div class="dbm-links">${store('phpmyadmin','View in App Store')}</div>`);
        case 'sync': case 'get': return sync(key==='get');
        case 'import': return importFile();
        case 'permission': case 'password': return editAccount(item,key==='permission');
        case 'export': {
          const file = await api('db.export',{id});
          ctx.download(file.name, Uint8Array.from(atob(file.base64), c=>c.charCodeAt(0)),
            item.engine==='mysql' ? 'application/sql' : 'application/vnd.sqlite3');
          return;
        }
        case 'bulk': return batch();
        case 'tables': case 'edit': case 'archive': case 'restore': return ctx.handle(key,id);
      }
    }

    root.addEventListener('input',event => {
      if (!event.target.matches('[type="search"]')) return;
      ui.query = event.target.value;
      ui.page = 1;
      rows();
    });
    root.addEventListener('change',event => {
      const field = event.target;
      if (field.matches('[data-filter],[data-limit]')) {
        if (field.hasAttribute('data-filter')) ui.filter = field.value;
        else ui.limit = Number(field.value);
        ui.page = 1;
        return rows();
      }
      if (!field.matches('[data-pick],[data-all]')) return;
      const all = find('[data-all]'), picks = $$('[data-pick]',root);
      if (field===all) picks.forEach(p=>{ p.checked=all.checked; });
      const count = picks.filter(p=>p.checked).length;
      all.checked = count===picks.length;
      all.indeterminate = count>0 && !all.checked;
      find('[data-db="bulk"]').disabled = !count;
    });
    root.addEventListener('click', async event => {
      const target = event.target.closest('[data-db]');
      if (!target || root.hasAttribute('aria-busy') || target.disabled) return;
      root.setAttribute('aria-busy','true');
      try { await action(target.dataset.db,target); }
      catch (err) { toast(err.message,'error'); }
      finally { root.removeAttribute('aria-busy'); }
    });
    draw();
    readPolicy();
  };
})();
