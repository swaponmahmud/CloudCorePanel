"""Local HTTP integration tests with disposable storage. Never use a running panel."""
import base64
from contextlib import closing
import hashlib
import hmac
from html import unescape
import http.client
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import socket
import sqlite3
import subprocess
import struct
import sys
import tempfile
import time
from uuid import uuid4

project = Path(__file__).resolve().parents[1]
host='127.0.0.1'
cookie=''
csrf=''
count=0


def request(path, data=None, token=True):
    global cookie
    client=http.client.HTTPConnection(host,port,timeout=12)
    headers={'Cookie':cookie}
    if token:
        headers['X-CSRF-Token']=csrf
    if data is not None:
        headers['Content-Type']='application/json'
    try:
        client.request('POST' if data is not None else 'GET',path,json.dumps(data) if data is not None else None,headers)
        r=client.getresponse()
        if r.getheader('Set-Cookie'):
            jar=SimpleCookie(r.getheader('Set-Cookie'))
            cookie='; '.join(k+'='+v.value for k,v in jar.items())
        return r.status,r.read()
    finally:
        client.close()


def expect(condition, name):
    global count
    if not condition:
        raise AssertionError(name)
    count+=1


def state():
    global csrf
    status,body=request('/')
    expect(status==200,'Panel homepage')
    boot=json.loads(unescape(re.search(r'data-boot="([^"]+)"',body.decode())[1]))
    csrf=boot['csrf']
    return boot


def api(action, data=None, status=200, token=True):
    code,response=request('/index.php?api='+action,data or {},token)
    result=json.loads(response)
    expect(code==status and result['ok']==(code==200), action+' '+str(code)+' '+result.get('error',''))
    return result.get('data')


def code(secret,shift=0):
    key=base64.b32decode(secret)
    msg=struct.pack('>Q',int(time.time()/30)+shift)
    digest=hmac.new(key,msg,hashlib.sha1).digest()
    start=digest[-1]&15
    return '%06d'%((struct.unpack('>I',digest[start:start+4])[0]&0x7fffffff)%1000000)


def partner_suite(admin_site):
    global cookie,csrf
    admin=cookie,csrf
    clients=[]
    for username in ('partner1','partner2'):
        partner=api('hosting.create',dict(section='resellers',name=username))
        credentials=dict(username=username,password=uuid4().hex)
        api('reseller.provision',dict(id=partner['id'],quota=1,username='Tester',password=uuid4().hex),400)
        api('reseller.provision',dict(id=partner['id'],quota=1,**credentials))
        clients.append((partner['id'],credentials))
    accounts=api('reseller.list')['items']
    expect(len(accounts)==2 and 'password' not in accounts[0],'reseller overview')
    partner,login=clients[0]
    cookie=''
    state()
    csrf=api('login',login)['csrf']
    profile=state()
    expect(profile['role']=='reseller' and not profile['host'] and not profile['manage'],'scoped login')
    for action in ('files.list','otp.start','password','dashboard','backups.run','hosting.create','tools.commit',
                   'sites.list','sites.create','sites.restore','db.list','db.create','db.export','db.import',
                   'deploy.status','deploy.apply','deploy.publish','deploy.application','deploy.wordpress','deploy.waf','deploy.protect',
                   'mail.status','ftp.list','ssl.status','ssl.alerts','ssl.queue','ssl.configure','ssl.pause',
                   'cloudflare.status','reseller.list','terminal',
                   'store.list','store.stats','store.plan','store.pin','store.refresh','store.run','store.job'):
        api(action,status=403)
    api('partner.draft',dict(id=admin_site),400)
    site=api('partner.create',dict(section='databases',name='client.example.test'))['id']
    api('partner.create',dict(name='limit.example.test'),400)
    doc='<h1>Test draft</h1>'
    api('partner.save',dict(id=site,draft=doc,revision=0))
    api('partner.save',dict(id=site,draft='stale',revision=0),400)
    record=dict(id=site,owner='@',ttl=3600,type='NS',value='ns.example.test')
    ns=api('partner.saveRecord',record)['records'][0]
    expect('ns.example.test.' in api('partner.export',dict(id=site))['text'],'partner zone')
    api('partner.deleteRecord',dict(id=site,recordId=ns['id']))
    new_password=uuid4().hex
    csrf=api('partner.password',dict(password=login['password'],newPassword=new_password))['csrf']
    login['password']=new_password
    first_session=cookie,csrf
    cookie=''
    state()
    csrf=api('login',clients[1][1])['csrf']
    expect(not api('partner.home')['sites'],'tenants isolated')
    for action in ('partner.records','partner.saveRecord','partner.draft','partner.save'):
        api(action,dict(**record,draft='unauthorized',revision=1),400)
    api('logout')
    cookie,csrf=admin
    expect(api('reseller.review',dict(id=site))['draft']==doc,'review')
    api('reseller.import',dict(id=site,revision=2),400)
    api('reseller.import',dict(id=site,revision=1))
    api('reseller.import',dict(id=site,revision=1),400)
    expect(api('files.read',dict(path='sites/client.example.test/index.html'))['content']==doc,'imported HTML')
    api('reseller.quota',dict(id=partner,quota=2))
    api('reseller.suspend',dict(id=partner))
    cookie,csrf=first_session
    api('partner.home',status=401)
    expect(not state()['auth'],'suspended session revoked')
    api('login',login,400)
    cookie,csrf=admin
    api('reseller.resume',dict(id=partner))
    cookie=''
    state()
    csrf=api('login',login)['csrf']
    expect(api('partner.home')['quota']==2,'changed quota')
    api('partner.create',dict(name='second.example.test'))
    first_session=cookie,csrf
    cookie,csrf=admin
    api('reseller.quota',dict(id=partner,quota=1),400)
    api('hosting.archive',dict(id=site))
    api('reseller.quota',dict(id=partner,quota=1))
    api('hosting.restore',dict(id=site),400)
    api('reseller.quota',dict(id=partner,quota=2))
    api('hosting.restore',dict(id=site))
    api('reseller.reset',dict(id=partner,password=uuid4().hex))
    cookie,csrf=first_session
    api('partner.home',status=401)
    cookie,csrf=admin
    api('hosting.archive',dict(id=partner))
    api('hosting.restore',dict(id=partner))
    expect(not api('reseller.list')['items'][0]['active'],'restore requires explicit reactivation')


def admin_password_fixture():
    global csrf
    # The server and this SQLite connection share only the disposable test directory.
    with closing(sqlite3.connect(folder / 'panel.sqlite')) as db:
        for size in (5,17):
            api('setup',dict(username='tester',password=uuid4().hex[:size]),400)
        for size in (6,16):
            creds=dict(username='tester',password=uuid4().hex[:size])
            csrf=api('setup',creds)['csrf']
            api('logout')
            state()
            csrf=api('login',creds)['csrf']
            api('logout')
            with db:
                db.execute('DELETE FROM admin WHERE id=1')
            expect(state()['first'],'reset disposable setup fixture')

        # Model an account created by an earlier version with a longer password.
        legacy=uuid4().hex
        digest=subprocess.run([os.getenv('CCP_PHP','php'),'-r',
            'echo password_hash(stream_get_contents(STDIN), PASSWORD_DEFAULT);'],
            input=legacy,text=True,capture_output=True,check=True,timeout=10).stdout
        with db:
            db.execute('INSERT INTO admin(id,username,password) VALUES(1,?,?)',('tester',digest))
        profile=api('login',dict(username='tester',password=legacy))
        expect(profile['role']=='admin','legacy password sign-in')
        csrf=profile['csrf']
        api('logout')
        with db:
            db.execute('DELETE FROM admin WHERE id=1')
        expect(state()['first'],'reset legacy fixture')


def store_suite():
    key='nodejs'
    req=dict(id=key,verb='install')
    def item():
        return next(r for r in api('store.list')['items'] if r['id']==key)
    view=api('store.list')
    rows={r['id']:r for r in view['items']}
    expect(len(rows)==37 and view['job'] is None,'public catalog')
    expect(all(r['kind']=='package' and r['url'].startswith('https://') for r in rows.values()),'public package links')
    expect(rows['google-drive']['name']=='rclone' and rows['s3-storage']['name']=='s3cmd','actual upstream names')
    for retired in ('aacloud','ai-assistant','php-56','website-stats','mail-server','openclaw','pm2','onedrive'):
        expect(retired not in rows,'no obsolete or reference-only entry')
        api('store.pin',dict(id=retired,pinned=True),400)
        api('store.plan',dict(req,id=retired),400)
    api('store.stats',status=400)
    if os.name=='nt':
        expect(sum(r['local'] for r in rows.values())==8,'Windows public builds')
        expect('install' in rows['python-manager']['actions'],'embeddable Python')
        versions=folder/'portable-apps'/'versions.json'
        versions.write_text('{"php-86":null}', encoding='utf8')
        expect(not any(a['id']=='php-86' for a in api('store.list')['items']),'unpublished releases hidden')
        versions.unlink()
        expect(view['ready'] and 'install' in rows['nodejs']['actions'] and not rows['nginx']['actions'],'portable host')
        api('store.plan',dict(id='nginx',verb='install'),400)
        # Test a real detached process without network access or executable software.
        mod=runpy.run_path(str(project/'agent/store_windows.py'))
        dummy=folder/'portable-apps'/'nodejs'
        dummy.mkdir()
        (dummy/'node.exe').write_bytes(b'inert test fixture')
        record=dict(id='nodejs',version='22.0.0',tree=mod['tree_digest'](dummy))
        (dummy/mod['MANIFEST']).write_text(json.dumps(record),encoding='utf8')
        remove=dict(id='nodejs',verb='remove')
        plan=api('store.plan',remove)
        payload=dict(remove,confirm=True,fingerprint=plan['fingerprint'])
        api('store.run',dict(payload,fingerprint='0'*64),400)
        api('store.run',payload,400)
        expect(dummy.exists(),'denied approval has no side effects')
        plan=api('store.plan',remove)
        payload=dict(remove,confirm=True,fingerprint=plan['fingerprint'])
        pending=api('store.run',payload)['job']
        api('store.run',payload,400)
        expect(pending['state']=='running','detached Windows worker launched')
        for attempt in range(15):
            result=api('store.job',dict(id=pending['id']))['job']
            if result['state']!='running':
                break
            time.sleep(.2)
        expect(result['state']=='success' and not dummy.exists(),'detached worker removed only the test copy')
    api('store.pin',dict(id=key,pinned=True),token=False,status=403)
    api('store.pin',dict(id=key,pinned=True))
    expect(item()['pinned'] and api('dashboard')['pinned'][0]['id']==key,'pin is persistent')
    api('store.pin',dict(id=key,pinned=False))
    expect(not item()['pinned'],'unpin')
    api('store.plan',dict(req,command='invalid'),400)
    api('store.plan',dict(req,id='php-56'),400)
    api('store.plan',dict(req,id='../other'),400)
    api('store.plan',dict(req,verb='purge'),400)
    api('store.refresh',dict(confirm=False),400)
    api('store.job',dict(id='../other'),400)
    api('store.run',dict(req,confirm=True,fingerprint='0'*64),400)
    api('store.run',dict(req,confirm=False,fingerprint='0'*64),400)


def website_suite():
    api('sites.create',dict(domains=['blocked.example.test']),token=False,status=403)
    api('sites.defaults',dict(runtime='8.3',category='Tests',template='<h1>{{domain}}</h1>',starter=True))
    result=api('sites.create',dict(domains=['portal.example.test','qa.example.test','invalid'],label='Initial'))
    expect(len(result['items'])==1 and len(result['errors'])==2,'website batch duplicate and invalid input')
    site=dict(id=result['items'][0]['id'])
    status=api('deploy.status')
    expect(not status['managed'] and not status['ready'] and status['versions']==[], 'agent unavailable')
    expect(any(s['id']==site['id'] and s['mode']=='private' for s in status['sites']), 'deployment website lookup')
    api('deploy.status',token=False,status=403)
    api('deploy.apply',dict(site,mode='php',version='8.3',confirm=True),400)
    api('deploy.protect',dict(op='allowWeb',confirm=True),400)
    def entry():
        return next(row for row in api('sites.list')['items'] if row['id']==site['id'])
    row=entry()
    expect(row['category']=='Tests' and row['runtime']=='8.3' and row['path']=='sites/portal.example.test',
           'website creation defaults')
    api('sites.edit',dict(site,expires='2029-02-29'),400)
    api('sites.edit',dict(site,label='Revised',category='Portals',expires='2028-02-29',runtime='8.4'))
    row=entry()
    expect(row['label']=='Revised' and row['category']=='Portals' and row['expires']=='2028-02-29'
           and row['runtime']=='8.4','saved website details')
    page=dict(path=row['path']+'/index.html')
    original=api('files.read',page)
    expect(original['content']=='<h1>portal.example.test</h1>','domain starter')
    log=api('sites.logs',site)['items']
    expect({'hosting.create','sites.edit','files.create'}<={event['event'] for event in log}
           and all('portal.example.test' in event['detail'] for event in log),'site activity')
    if api('sites.backups',site)['available']:
        snapshot=api('sites.backup',site)
        chosen=dict(site,backupId=snapshot['id'])
        expect(entry()['backups']==1 and snapshot['files']==1,'site backup inventory')
        expect(base64.b64decode(api('sites.download',chosen)['base64']).startswith(b'PK'),'site ZIP')
        api('files.save',dict(page,version=original['version'],content='after backup'))
        api('sites.restore',chosen,400)
        restored=api('sites.restore',dict(chosen,confirm=True))
        expect(restored['previous']['automatic'] and api('files.read',page)==original,'restore and automatic backup')
        api('sites.restore',dict(site,backupId=restored['previous']['id'],confirm=True))
        expect(api('files.read',page)['content']=='after backup','undo website restore')
        api('sites.deleteBackup',dict(chosen,confirm=True))
        api('sites.download',chosen,400)
    api('hosting.archive',site)
    expect(entry()['archived'],'archived website inventory')
    api('sites.edit',dict(site,label='Blocked'),400)
    api('hosting.restore',site)
    expect(not entry()['archived'] and entry()['category']=='Portals','reactivated website metadata')


def database_suite():
    api('db.create',dict(engine='sqlite',name='blocked'),token=False,status=403)
    result=api('db.create',dict(engine='sqlite',name='portal_db',label='Portal'))
    db=dict(id=result['id'])
    api('hosting.edit',dict(db,label='Revised'))
    api('hosting.table',dict(db,table='contacts',columns=[dict(name='name',type='TEXT')]))
    snapshot=api('db.export',db)
    expect(snapshot['name']=='portal_db.sqlite' and base64.b64decode(snapshot['base64']).startswith(b'SQLite format 3\0'),
           'SQLite export')
    api('db.import',dict(name='portal_db',base64=snapshot['base64']),400)
    api('db.import',dict(name='bad_db',base64='invalid'),400)
    copy=api('db.import',dict(name='portal_copy',base64=snapshot['base64'],label='Imported'))
    restored=dict(id=copy['id'])
    expect(api('hosting.database',restored)['tables'][0]['name']=='contacts','SQLite import retained table')
    sync=api('db.sync')
    expect(sync['synced'] and not sync['mysql'] and not sync['warning'],'offline database sync')
    def inventory():
        return {row['name']:row for row in api('db.list')['items']}
    rows=inventory()
    expect(rows['portal_db']['label']=='Revised' and rows['portal_copy']['label']=='Imported'
           and 'bad_db' not in rows,'database labels and failed import isolation')
    for name in ('portal_db','portal_copy'):
        row=rows[name]
        expect(row['engine']=='sqlite' and row['tables']==1 and row['bytes']>0 and row['verified']
               and 'db_token' not in row,'database inventory')
    api('hosting.archive',restored)
    expect(inventory()['portal_copy']['archived'],'archived database inventory')
    api('db.export',restored,400)
    api('hosting.restore',restored)
    expect(not inventory()['portal_copy']['archived'] and api('db.export',restored)['base64']==snapshot['base64'],
           'reactivated SQLite content')


def suite():
    global csrf,cookie
    expect(state()['first'],'fresh panel')
    expect(request('/modules/core.php')[0]==404,'router')
    expect(request('/agent/panel_agent.py')[0]==404,'agent privacy')
    expect(request('/auto-ssl-worker.php')[0]==404,'CLI-only Auto SSL worker')
    preview=api('dashboard')
    expect(preview['counts']['websites']==0,'initial count')
    expect('adapters' not in preview.get('metrics',{}),'interface details hidden before setup')
    api('files.list',status=401)
    api('sites.list',status=401)
    for action in ('ssl.alerts','ssl.configure','ssl.queue','ssl.pause'):
        api(action,status=401)
    api('deploy.status',status=401)
    api('deploy.apply',status=401)
    api('db.list',status=401)
    api('store.list',status=401)
    api('store.stats',status=401)
    api('setup',status=403,token=False)
    admin_password_fixture()
    creds=dict(username='tester',password=uuid4().hex[:10])
    boot=api('setup',creds)
    expect(boot['auth'] and not boot['otp'],'setup')
    previous_csrf=csrf
    csrf=boot['csrf']
    expect(previous_csrf!=csrf,'csrf rotation')
    store_suite()
    status=api('dashboard')
    expect('metrics' in status and status['metrics']['memoryTotal']>0,'host metrics')
    expect(isinstance(status['metrics']['adapters'],list),'adapter selection')
    expect(all(len(r)==4 for r in status['metrics']['adapters']),'adapter fields')
    history=api('history',dict(seconds=60))
    expect(history and len(history[-1])==8 and isinstance(history[-1][7],list),'per-interface history')
    api('setup',creds,400)
    site=api('hosting.create',dict(section='websites',name='qa.example.test'))
    name='sites/qa.example.test'
    api('files.create',dict(path=name,name='index.html',content='<h1>Local test</h1>'))
    page=api('files.read',dict(path=name+'/index.html'))
    expect(page['content']=='<h1>Local test</h1>','content')
    api('files.save',dict(path=name+'/index.html',content='new',version=page['version']))
    api('files.save',dict(path=name+'/index.html',content='stale',version=page['version']),400)
    expect(api('dashboard')['counts']['websites']==1,'updated count')
    db=api('hosting.create',dict(section='databases',name='demo'))
    api('hosting.table',dict(id=db['id'],table='contacts',columns=[dict(name='name',type='TEXT')]))
    expect(api('hosting.database',dict(id=db['id']))['tables'][0]['name']=='contacts','table')
    if os.getenv('CCP_GIT') or Path('C:/Program Files/Git/cmd/git.exe' if os.name=='nt' else '/usr/bin/git').is_file():
        commit=api('tools.commit',dict(id=site['id'],message='First page'))['commits'][0]
        expect(api('tools.read',dict(id=site['id'],sha=commit['sha']))['content']=='new','revision')
    expect(len(api('backups.run')['items'])==1,'snapshot')
    api('config',dict(brand='Local QA',tz='Asia/Dhaka'))
    expect(api('terminal',dict(command='hostname'))['output'],'hostname')
    expect(api('events'),'audit')
    for kind in ('emails','ftp'):
        api('hosting.create',dict(section=kind,name='example',siteId=site['id']))
    mail=api('mail.status')
    ftp=api('ftp.list')
    ssl=api('ssl.status')
    expect(not mail['ready'] and 'example@qa.example.test' in mail['inventory'],'mail offline inventory')
    expect(not ftp['ready'] and ftp['accounts'][0]['name']=='example@qa.example.test','FTPS offline inventory')
    expect(not ssl['ready'] and not ssl['sites'][0]['managed'],'SSL offline inventory')
    expect(not ssl['managed'] and not ssl['settings']['enabled'] and not ssl['sites'][0]['job'],'Auto SSL off on private hosts')
    expect(not api('ssl.alerts')['alerts'] and not api('sites.list')['autoSSL']['enabled'],'Private host alerts and defaults')
    for action in ('ssl.configure','ssl.queue','ssl.pause'):
        api(action,dict(id=site['id']),403,token=False)
        api(action,dict(id=site['id']),400)
    api('sites.create',dict(domains=['blocked.example.test'],autoSSL=True),400)
    expect(not api('cloudflare.status')['configured'],'Cloudflare disconnected')
    for action in ('mail.create','ftp.create','ssl.issue','cloudflare.tunnel'):
        api(action,status=400)
    website_suite()
    database_suite()
    partner_suite(site['id'])
    secret=api('otp.start',creds)['secret']
    csrf=api('otp.enable',dict(code=code(secret,-1)))['csrf']
    expect(state()['otp'],'2fa enabled')
    api('logout')
    expect(not state()['auth'],'signed out')
    api('dashboard',status=401)
    api('login',creds,400)
    csrf=api('login',dict(**creds,code=code(secret)))['csrf']
    expect(state()['auth'],'2fa sign in')
    csrf=api('otp.disable',dict(**creds,code=code(secret,1)))['csrf']
    for size in (5,17):
        api('password',dict(**creds,newPassword=uuid4().hex[:size]),400)
    for size in (6,16,10):
        old_cookie=cookie
        next_pass=uuid4().hex[:size]
        csrf=api('password',dict(**creds,newPassword=next_pass))['csrf']
        expect(old_cookie!=cookie,'password session rotation')
        api('logout')
        state()
        api('login',creds,400)
        creds['password']=next_pass
        profile=api('login',creds)
        expect(profile['auth'],'changed password')
        csrf=profile['csrf']
    print('Passed',count,'HTTP checks covering authentication, monitoring, websites, databases, files, backups, App Store, reseller isolation and offline integrations.')


if __name__=='__main__':
    folder = Path(tempfile.gettempdir()).resolve() / ('ccp-test-'+uuid4().hex)
    folder.mkdir(mode=0o755)
    process=None
    try:
        with socket.socket() as sock:
            sock.bind((host,0))
            port=sock.getsockname()[1]
        env={key:value for key,value in os.environ.items() if not key.upper().startswith(('CCP_MYSQL_','CCP_CF_'))}
        process=subprocess.Popen([os.getenv('CCP_PHP','php'),'-S',f'{host}:{port}','router.php'],
            cwd=project,env=dict(env, CCP_DATA=str(folder),CCP_PYTHON=sys.executable,CCP_MANAGE='0',CCP_STORE='1'),
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        for _ in range(50):
            try:
                request('/')
                break
            except OSError:
                time.sleep(.1)
        suite()
    finally:
        if process and process.poll() is None:
            process.terminate()
            process.wait(timeout=6)
        if folder.parent==Path(tempfile.gettempdir()).resolve() and re.fullmatch(r'ccp-test-[0-9a-f]{32}',folder.name):
            if os.name=='nt':
                for item in folder.glob('repositories/*/.git/objects/*/*'):
                    if item.is_file() and item.resolve().is_relative_to(folder):
                        item.chmod(0o600)
            shutil.rmtree(folder)
