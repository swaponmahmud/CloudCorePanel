<?php
declare(strict_types=1);
if (PHP_SAPI!=='cli') { http_response_code(404); exit; }

// Exercise the real creation paths, db transactions and worker with no network,
// sudo, real subscriber agreement or real panel data.
require_once __DIR__.'/../modules/sites_manager.php';
require_once __DIR__.'/../modules/ssl.php';
const PANEL_WIN=PHP_OS_FAMILY==='Windows';
$root=realpath(sys_get_temp_dir()).DIRECTORY_SEPARATOR.'ccp-ssl-test-'.bin2hex(random_bytes(12));
if (!mkdir($root,0700)) throw new RuntimeException('Cannot create disposable storage.');
$managed=true;
$requests=$live=$events=[];
$dns=false;
$hasWWW=false;
$failed=false;
$checks=0;
function panel_storage(): string { global $root; return $root; }
function panel_files_root(): string { return panel_storage().DIRECTORY_SEPARATOR.'workspace'; }
function panel_can_manage(): bool { global $managed; return $managed; }
function panel_db(): PDO {
    static $db;
    return $db??=new PDO('sqlite::memory:',null,null,[PDO::ATTR_DEFAULT_FETCH_MODE=>PDO::FETCH_ASSOC]);
}
function sql(string $query,array $params=[]): PDOStatement {return hosting_query($query,$params);}
function pref(string $key,string $default=''): string {return $default;}
function audit(string $event,string $detail): void {global $events; $events[]=$event;}
function reseller_assign(int $id,array $partner): void {}
function panel_agent(string $action,array $params=[]): array {
    global $requests,$dns,$hasWWW,$failed,$live;
    if ($action==='sites') return array_values($live);
    if ($action==='site.disable') {
        $live[$params['domain']]['enabled']=false;
        return [];
    }
    if ($action!=='ssl') throw new LogicException('Unexpected agent action');
    $p=$params['payload'];
    if ($p['op']==='status') return ['ready'=>true,'timer'=>true,'autoTimer'=>true,
        'renewalFailed'=>$failed,'sites'=>array_values($live)];
    if ($p['op']!=='auto') throw new LogicException('Unexpected SSL operation');
    $requests[]=$p;
    if (!$dns) throw new RuntimeException('DNS is not ready.');
    $d=$p['domain'];
    if (!$p['create'] && !isset($live[$d])) throw new LogicException('Unexpected new site');
    return $live[$d]=['domain'=>$d,'enabled'=>true,'https'=>true,'expires'=>time()+86400*60,
        'www'=>$p['www']&&$hasWWW,'force'=>$p['force']];
}
function check_auto(bool $test,string $description): void {
    global $checks;
    if (!$test) throw new LogicException('Failed: '.$description);
    $checks++;
}
function denied_auto(callable $call): void {
    try { $call(); } catch (RuntimeException $e) {
        if ($e instanceof PDOException) throw $e;
        check_auto(true,'request denied');
        return;
    }
    throw new LogicException('Expected rejection');
}

try {
    $policy=['enabled'=>true,'email'=>'admin@example.test','agree'=>true,'confirm'=>true,'www'=>true,'force'=>true];
    $batch=['domains'=>['one.example.test','second.example.test','one.example.test']];
    $new=fn(string $name)=>sites_manager_api('sites.create',['domains'=>[$name]])['items'][0]['id'];
    $job=fn(int $id)=>auto_ssl_jobs()[$id];
    check_auto(!ssl_api('ssl.status',[])['settings']['enabled'],'opt in required');
    $before=$new('before.example.test');
    denied_auto(fn()=>ssl_api('ssl.configure',['agree'=>false]+$policy));
    denied_auto(fn()=>ssl_api('ssl.configure',['confirm'=>false]+$policy));
    denied_auto(fn()=>ssl_api('ssl.configure',['email'=>'nope']+$policy));
    denied_auto(fn()=>sites_manager_api('sites.create',['autoSSL'=>true]+$batch));
    check_auto(ssl_api('ssl.configure',$policy)['enabled'],'configure once');
    denied_auto(fn()=>ssl_api('ssl.configure',['email'=>'new@example.test','confirm'=>false]+$policy));
    $defaults=ssl_api('ssl.configure',['agree'=>false,'confirm'=>false]+$policy);
    check_auto($defaults['enabled'] && $defaults['www'] && $defaults['force'],'same settings retain consent');
    check_auto(sites_manager_api('sites.list',[])['autoSSL']===$defaults,'creation defaults');
    denied_auto(fn()=>sites_manager_api('sites.create',['autoSSL'=>'yes']+$batch));
    sites_manager_api('sites.create',['domains'=>['private.example.test'],'autoSSL'=>false]);
    hosting_create(['section'=>'websites','name'=>'reseller.example.test','autoSSL'=>true],['id'=>1]);
    check_auto(!auto_ssl_jobs(),'no retroactive jobs, opt out and reseller isolation');
    $result=sites_manager_api('sites.create',$batch);
    $id=$result['items'][0]['id'];
    $id2=$result['items'][1]['id'];
    check_auto($result['autoQueued']===2 && count($result['errors'])===1 && count(auto_ssl_jobs())===2,'one job per successful new site');
    check_auto(!$requests && $job($id)['state']==='queued','publishing asynchronous');
    check_auto(auto_ssl_work()===2 && count($requests)===2 && $job($id)['state']==='retry','DNS retry');
    check_auto($requests[0]===['op'=>'auto','domain'=>'one.example.test','email'=>'admin@example.test',
        'www'=>true,'force'=>true,'create'=>true],'fixed agent contract');
    check_auto(auto_ssl_work()===0 && $job($id)['next']>=time()+295,'backoff');
    check_auto(count(ssl_alerts(true))===2,'failed jobs in notifications');
    denied_auto(fn()=>ssl_api('ssl.queue',['id'=>$id,'domain'=>'foreign.example.test']));
    denied_auto(fn()=>ssl_api('ssl.queue',['id'=>true]));
    denied_auto(fn()=>ssl_api('ssl.queue',['id'=>$id,'force'=>1]));
    ssl_api('ssl.pause',['id'=>$id2]);
    check_auto($job($id2)['state']==='paused','pause');
    $dns=true;
    hosting_query('UPDATE auto_ssl_jobs SET next=1 WHERE site_id=?',[$id]);
    auto_ssl_work();
    check_auto($job($id)['attempts']===2 && $job($id)['state']==='retry' && $job($id)['next']>=time()+1195,'pending alias backoff');
    check_auto(hosting_item($id)['nginx']==='enabled' && $live['one.example.test']['https'],'primary enabled without www');
    $hasWWW=true;
    hosting_query('UPDATE auto_ssl_jobs SET next=1 WHERE site_id=?',[$id]);
    auto_ssl_work();
    check_auto($job($id)['state']==='issued' && $live['one.example.test']['www'] && !end($requests)['create'],'alias expands existing site');
    ssl_api('ssl.queue',['id'=>$id,'force'=>false]);
    auto_ssl_work();
    check_auto(!$live['one.example.test']['force'],'redirect may be turned off');
    $failed=true;
    $live['one.example.test']['expires']=time()+86400*5;
    $alerts=ssl_alerts(true);
    check_auto(count($alerts)===2 && str_contains($alerts[0],'renewal failed') && str_contains($alerts[1],'expires in'),'service failure and expiry');
    $failed=false;
    $live['one.example.test']['expires']=time()-90;
    check_auto(str_contains(ssl_alerts(true)[0],'expired'),'expired alert');
    $live['one.example.test']['expires']=time()+86400*80;
    check_auto(ssl_alerts(true)===[],'renewal clears alerts');
    ssl_api('ssl.queue',['id'=>$id]);
    hosting_nginx(['id'=>$id,'command'=>'disable']);
    check_auto($job($id)['state']==='paused','disable pauses queue');
    denied_auto(fn()=>ssl_api('ssl.queue',['id'=>$id]));
    $other=hosting_create(['section'=>'websites','name'=>'legacy.example.test']);
    check_auto($other['autoQueued']===1,'legacy admin creation');
    hosting_update('hosting.archive',['id'=>$other['id']]);
    check_auto($job($other['id'])['state']==='paused' && !auto_ssl_work(),'archive stops publishing');
    $pair=sites_manager_api('sites.create',['domains'=>['pair.example.test','www.pair.example.test']]);
    auto_ssl_work();
    check_auto(!$live['pair.example.test']['www'] && !$live['www.pair.example.test']['www'],'registered www separate');
    $stale=$new('stale.example.test');
    hosting_query("UPDATE auto_ssl_jobs SET state='running' WHERE site_id=?",[$stale]);
    denied_auto(fn()=>hosting_update('hosting.archive',['id'=>$stale]));
    denied_auto(fn()=>ssl_api('ssl.queue',['id'=>$stale]));
    check_auto(auto_ssl_work()===0 && $job($stale)['state']==='running','no duplicate claim');
    hosting_query("UPDATE auto_ssl_jobs SET updated=1 WHERE site_id=?",[$stale]);
    auto_ssl_work();
    check_auto($job($stale)['state']==='retry','recover interrupted jobs');
    ssl_api('ssl.configure',['enabled'=>false]);
    check_auto($job($stale)['state']==='paused','global off');
    ssl_api('ssl.configure',$policy);
    check_auto(auto_ssl_work()===0,'no silent reactivation after consent withdrawn');
    $managed=false;
    check_auto(!auto_ssl_settings()['enabled'],'no policy activation on unmanaged hosts');
    denied_auto(fn()=>ssl_api('ssl.configure',$policy));
    denied_auto(fn()=>auto_ssl_work());
    echo "$checks Auto SSL checks passed.\n";
} finally {
    if (dirname($root)===realpath(sys_get_temp_dir()) && realpath($root)===$root && !is_link($root)
        && preg_match('/^ccp-ssl-test-[a-f0-9]{24}$/D',basename($root))) {
        $files=new RecursiveIteratorIterator(new RecursiveDirectoryIterator($root, FilesystemIterator::SKIP_DOTS), RecursiveIteratorIterator::CHILD_FIRST);
        foreach ($files as $entry) {
            $entry->isDir() && !$entry->isLink()?rmdir($entry->getPathname()):unlink($entry->getPathname());
        }
        rmdir($root);
    }
}
