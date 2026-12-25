<?php
declare(strict_types=1);

require_once __DIR__.'/hosting.php';

// The policy applies to future administrator-created sites only. No credentials,
// commands or client-supplied host names are serialized in the job queue.
function auto_ssl_init(): void
{
    static $ready=false;
    if ($ready) return;
    hosting_db()->exec(<<<'SQL'
        CREATE TABLE IF NOT EXISTS auto_ssl_policy (
            id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL DEFAULT 0,
            email TEXT NOT NULL DEFAULT '', www INTEGER NOT NULL DEFAULT 1,
            force INTEGER NOT NULL DEFAULT 1, accepted INTEGER NOT NULL DEFAULT 0,
            checked INTEGER NOT NULL DEFAULT 0, heartbeat INTEGER NOT NULL DEFAULT 0,
            health TEXT NOT NULL DEFAULT '[]'
        );
        INSERT OR IGNORE INTO auto_ssl_policy(id) VALUES(1);
        CREATE TABLE IF NOT EXISTS auto_ssl_jobs (
            site_id INTEGER PRIMARY KEY REFERENCES hosting_items(id) ON DELETE CASCADE,
            www INTEGER NOT NULL, force INTEGER NOT NULL, create_site INTEGER NOT NULL,
            state TEXT NOT NULL, message TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
            next INTEGER NOT NULL, updated INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS auto_ssl_due ON auto_ssl_jobs(state,next);
        CREATE TRIGGER IF NOT EXISTS auto_ssl_archive BEFORE UPDATE OF archived ON hosting_items
        WHEN NEW.archived=1 AND NEW.kind='websites'
        BEGIN
            SELECT RAISE(ABORT, 'Auto SSL is in progress') WHERE EXISTS (
                SELECT 1 FROM auto_ssl_jobs WHERE site_id=OLD.id AND state='running'
            );
            UPDATE auto_ssl_jobs SET state='paused', next=0, message='Site archived. Queue again after restoring.'
            WHERE site_id=OLD.id;
        END;
        SQL);
    $ready=true;
}

function auto_ssl_settings(): array
{
    auto_ssl_init();
    $row=hosting_query('SELECT * FROM auto_ssl_policy WHERE id=1')->fetch(PDO::FETCH_ASSOC);
    return ['enabled'=>panel_can_manage() && $row['enabled'] && $row['accepted']>0,
        'email'=>$row['email'],'www'=>(bool)$row['www'],'force'=>(bool)$row['force']];
}

function ssl_contact(array $data): string
{
    $email=hosting_string($data,'email',254);
    if (!preg_match('/^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+$/D',$email)
        || !filter_var($email,FILTER_VALIDATE_EMAIL)) {
        throw new RuntimeException('Enter a valid ASCII account email address.');
    }
    hosting_domain(explode('@',$email,2)[1]);
    return $email;
}

function auto_ssl_flag(array $data,string $key,bool $default): bool
{
    if (!array_key_exists($key,$data)) return $default;
    if (!is_bool($data[$key])) throw new RuntimeException('Invalid Auto SSL option.');
    return $data[$key];
}

function auto_ssl_configure(array $data): array
{
    if (!panel_can_manage() || !is_bool($data['enabled']??null)) {
        throw new RuntimeException('Auto SSL requires a managed Ubuntu server.');
    }
    $current=auto_ssl_settings();
    $enabled=$data['enabled'];
    $email=$enabled?ssl_contact($data):$current['email'];
    $accept=$enabled && (!$current['enabled'] || $email!==$current['email']);
    if ($accept && (($data['agree']??false)!==true || ($data['confirm']??false)!==true)) {
        throw new RuntimeException("Accept the Let's Encrypt Subscriber Agreement and authorize website deployment.");
    }
    $www=auto_ssl_flag($data,'www',$current['www']);
    $force=auto_ssl_flag($data,'force',$current['force']);
    $db=hosting_db();
    $db->beginTransaction();
    try {
        $changed=hosting_query('UPDATE auto_ssl_policy SET enabled=?,email=?,www=?,force=?,
            accepted=CASE WHEN CAST(? AS INTEGER)=1 THEN ? ELSE accepted END,checked=0
            WHERE id=1 AND enabled=? AND email=?',[(int)$enabled,$email,(int)$www,(int)$force,
                (int)$accept,$accept?time():0,(int)$current['enabled'],$current['email']]);
        if (!$changed->rowCount()) throw new RuntimeException('SSL settings changed. Refresh and try again.');
        if (!$enabled) {
            hosting_query("UPDATE auto_ssl_jobs SET state='paused',next=0,updated=?,message='Auto SSL disabled. Queue again to resume.'
                WHERE state IN ('queued','retry')",[time()]);
        }
        audit('ssl.configure',$enabled?($accept?'Auto SSL enabled with agreement and deployment consent':'Auto SSL defaults updated'):'Auto SSL disabled');
        $db->commit();
    } catch (Throwable $e) {
        if ($db->inTransaction()) $db->rollBack();
        throw $e;
    }
    return auto_ssl_settings();
}

function auto_ssl_options(array $data): ?array
{
    $settings=auto_ssl_settings();
    if (!auto_ssl_flag($data,'autoSSL',$settings['enabled'])) return null;
    if (!$settings['enabled']) throw new RuntimeException('Enable Auto SSL in SSL Certificates first.');
    return ['www'=>auto_ssl_flag($data,'www',$settings['www']),'force'=>auto_ssl_flag($data,'force',$settings['force'])];
}

function auto_ssl_enqueue(int $id,string $domain,array $options,bool $create): void
{
    $www=$options['www'] && !str_starts_with($domain,'www.');
    $now=time();
    $result=hosting_query(<<<'SQL'
        INSERT INTO auto_ssl_jobs(site_id,www,force,create_site,state,message,next,updated)
        SELECT id,?,?,?,'queued','Waiting for DNS verification.',?,? FROM hosting_items
        WHERE id=? AND name=? AND kind='websites' AND archived=0
          AND EXISTS(SELECT 1 FROM auto_ssl_policy WHERE enabled=1 AND accepted>0)
        ON CONFLICT(site_id) DO UPDATE SET www=excluded.www,force=excluded.force,
            create_site=excluded.create_site,state=excluded.state,message=excluded.message,
            attempts=0,next=excluded.next,updated=excluded.updated
        WHERE auto_ssl_jobs.state!='running'
        SQL,[(int)$www,(int)$options['force'],(int)$create,$now,$now,$id,$domain]);
    if (!$result->rowCount()) throw new RuntimeException('Auto SSL is running or the site settings changed. Refresh the list.');
    audit('ssl.queued',$domain);
}

function auto_ssl_pause(int $id,string $reason): bool
{
    auto_ssl_init();
    return (bool)hosting_query("UPDATE auto_ssl_jobs SET state='paused',message=?,updated=?,next=0
        WHERE site_id=? AND state IN ('retry','queued')",[$reason,time(),$id])->rowCount();
}

function auto_ssl_site_action(string $action,array $data): array
{
    if (is_bool($data['id']??null) || array_key_exists('domain',$data)) {
        throw new RuntimeException('Select a registered website by ID.');
    }
    $id=hosting_number($data,'id');
    $site=hosting_item($id,'websites');
    $domain=hosting_domain($site['name']);
    if ($action==='ssl.pause') {
        if (!auto_ssl_pause($id,'Paused by administrator.')) throw new RuntimeException('Only waiting jobs can be paused.');
        audit('ssl.pause',$domain);
        return ['state'=>'paused'];
    }
    $options=auto_ssl_options(['autoSSL'=>true]+$data);
    $state=hosting_live_sites()[$domain]??'local';
    if ($state==='disabled') throw new RuntimeException('Enable the Nginx site before requesting Auto SSL.');
    auto_ssl_enqueue($id,$domain,$options,$state==='local' && $site['nginx']==='local');
    return ['state'=>'queued'];
}

function auto_ssl_jobs(): array
{
    auto_ssl_init();
    $jobs=[];
    foreach (hosting_query('SELECT * FROM auto_ssl_jobs') as $row) {
        $jobs[$row['site_id']]=['state'=>$row['state'],'message'=>$row['message'],'next'=>(int)$row['next'],
            'attempts'=>(int)$row['attempts'],'www'=>(bool)$row['www'],'force'=>(bool)$row['force']];
    }
    return $jobs;
}

// UPDATE is the claim. Neither DNS nor Certbot ever runs under a SQLite write lock.
function auto_ssl_process(int $id): bool
{
    $now=time();
    if (!panel_can_manage() || !hosting_query(<<<'SQL'
        UPDATE auto_ssl_jobs SET state='running',updated=?,message='Checking DNS and requesting HTTPS.',next=0,
            attempts=attempts+1 WHERE site_id=? AND state IN ('queued','retry') AND next<=?
            AND EXISTS(SELECT 1 FROM hosting_items WHERE id=? AND kind='websites' AND archived=0)
            AND EXISTS(SELECT 1 FROM auto_ssl_policy WHERE enabled=1 AND accepted>0)
        SQL,[$now,$id,$now,$id])->rowCount()) return false;
    $job=hosting_query('SELECT * FROM auto_ssl_jobs WHERE site_id=?',[$id])->fetch(PDO::FETCH_ASSOC);
    $domain=hosting_domain(hosting_item($id,'websites')['name']);
    $attempt=(int)$job['attempts'];
    $www=(bool)$job['www'];
    $conflict=$www && hosting_query("SELECT 1 FROM hosting_items WHERE kind='websites' AND name=?",['www.'.$domain])->fetchColumn();
    $retry=true;
    $live=false;
    try {
        $settings=auto_ssl_settings();
        if (!$settings['enabled']) throw new RuntimeException('Auto SSL is disabled.');
        $reply=panel_agent('ssl',['payload'=>['op'=>'auto','domain'=>$domain,'email'=>ssl_contact($settings),
            'www'=>$www && !$conflict,'force'=>(bool)$job['force'],'create'=>(bool)$job['create_site']]]);
        if (($reply['domain']??'')!==$domain || ($reply['https']??false)!==true || ($reply['expires']??0)<=time()
            || ($reply['force']??null)!==(bool)$job['force']) {
            throw new RuntimeException('HTTPS activation was not confirmed. Check the installed agent.');
        }
        $live=true;
        $retry=$www && !$conflict && empty($reply['www']);
        $message=$retry?($reply['warning']??'HTTPS active. Waiting for www DNS.'):
            ($conflict?'HTTPS active. The www hostname is registered separately.':'HTTPS active.');
    } catch (RuntimeException $e) {
        if ($e instanceof PDOException) throw $e;
        $message=$e->getMessage();
    }
    $state=$retry?'retry':'issued';
    $delays=[300,1200,3600,14400,43200,86400];
    $next=$retry?time()+$delays[min($attempt-1,count($delays)-1)]:0;
    $db=hosting_db();
    $db->beginTransaction();
    try {
        if ($live) hosting_query("UPDATE hosting_items SET nginx='enabled' WHERE id=?",[$id]);
        if ($retry && !auto_ssl_settings()['enabled']) {
            $state='paused';
            $message='Auto SSL disabled. Queue again to resume.';
            $next=0;
        }
        hosting_query("UPDATE auto_ssl_jobs SET state=?,message=?,next=?,updated=?,create_site=?
            WHERE site_id=? AND state='running'",[$state,substr($message,0,400),$next,time(),(int)(!$live && $job['create_site']),$id]);
        audit('ssl.'.$state,$domain.' / '.$message);
        $db->commit();
    } catch (Throwable $e) {
        if ($db->inTransaction()) $db->rollBack();
        throw $e;
    }
    return true;
}

function auto_ssl_work(int $limit=10): int
{
    if (!panel_can_manage()) throw new RuntimeException('Auto SSL requires the managed Ubuntu agent.');
    auto_ssl_init();
    $start=time();
    hosting_query('UPDATE auto_ssl_policy SET heartbeat=? WHERE id=1',[$start]);
    // The CLI worker holds the only worker lock. Recover interrupted runs after
    // allowing the privileged helper ample time to finish following a timeout.
    hosting_query("UPDATE auto_ssl_jobs SET state='retry',message='Interrupted. Retrying automatically.',next=?
        WHERE state='running' AND updated<?",[$start+300,$start-600]);
    if (!auto_ssl_settings()['enabled']) {
        hosting_query("UPDATE auto_ssl_jobs SET state='paused',next=0,message='Auto SSL disabled.' WHERE state IN ('retry','queued')");
        return 0;
    }
    $ids=hosting_query("SELECT site_id FROM auto_ssl_jobs WHERE state IN ('queued','retry') AND next<=?
        ORDER BY next,site_id LIMIT ?",[$start,$limit])->fetchAll(PDO::FETCH_COLUMN);
    $count=0;
    foreach ($ids as $id) {
        if (time()-$start>=420) break;
        if (auto_ssl_process((int)$id)) $count++;
    }
    return $count;
}
