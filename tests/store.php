<?php
declare(strict_types=1);
if (PHP_SAPI!=='cli') { http_response_code(404); exit; }

// Exercise the PHP/Ubuntu boundary without invoking sudo or using any real package.
const PANEL_WIN=false;
require_once dirname(__DIR__).'/modules/store.php';
$events=$settings=$_SESSION=$requests=[];
$managed=true;
function pref(string $key,string $default=''): string {return $GLOBALS['settings'][$key]??$default;}
function save_pref(string $key,string $value): void {$GLOBALS['settings'][$key]=$value;}
function audit(string $event,string $detail): void {$GLOBALS['events'][]=$event;}
function panel_can_manage(): bool {return $GLOBALS['managed'];}
function check(bool $ok,string $name): void {if (!$ok) throw new LogicException($name);}
function reject(string $action,array $payload): void {
    try {store_api('store.'.$action,$payload);}
    catch (RuntimeException $e) {return;}
    throw new LogicException('Unexpected permission for '.$action);
}
function panel_agent(string $action,array $data): array {
    global $requests;
    check($action==='store' && array_keys($data)===['payload'],'Unexpected agent operation');
    $p=$data['payload'];
    $requests[]=$p;
    $job=['id'=>str_repeat('b',32),'app'=>'nginx','verb'=>'install','started'=>10,
          'finished'=>null,'message'=>'Working','state'=>'running'];
    if ($p['op']==='status') return ['items'=>[
        ['id'=>'nginx','package'=>'nginx','candidate'=>'1.26','installed'=>null,'url'=>'invalid'],
        ['id'=>'php-83','package'=>'php8.3-fpm','installed'=>'8.3.1','candidate'=>'8.3.2',
         'upgradable'=>true,'removeBlocked'=>'Existing install'],
        ['id'=>'php-81','blocked'=>'Unsupported on this host'],
        ['id'=>'fail2ban','installed'=>'1.0','candidate'=>'1.0','managed'=>true],
        ['id'=>'php-56','candidate'=>'5.6','actions'=>['install']],
    ],'warning'=>'','ready'=>true,'job'=>null];
    if ($p['op']==='plan') return ['fingerprint'=>str_repeat('a',64),'changes'=>[['package'=>'nginx','from'=>null,'to'=>'1.26']]];
    if ($p['op']==='execute' || $p['op']==='refresh') return ['job'=>$job];
    if ($p['op']==='job') return ['job'=>array_replace($job,['state'=>'success','finished'=>20])];
    throw new LogicException('Unexpected request');
}
$req=['id'=>'nginx','verb'=>'install'];
putenv('CCP_STORE=0');
reject('plan',$req);
check(!store_api('store.list',[])['ready'] && !$requests,'Fail closed if not enabled');
putenv('CCP_STORE=1');
$managed=false;
reject('plan',$req);
$managed=true;
$apps=array_column(store_api('store.list',[])['items'],null,'id');
check($apps['nginx']['actions']===['install'] && $apps['nginx']['url']!=='invalid','Install + metadata restrictions');
check($apps['php-83']['actions']===['update'] && $apps['fail2ban']['actions']===['remove'],'Existing and managed apps');
check(!isset($apps['php-81']) && !isset($apps['php-56']),'Suppress unavailable builds');
check(!$apps['php-86']['local'] && !$apps['php-86']['actions'],'Windows package is read-only on Ubuntu');
check(store_entries('jammy')['python-manager']['package']==='python3.10-venv','22.04 Python');
check(store_entries('noble')['python-manager']['package']==='python3.12-venv','24.04 Python');
$settings['store.pins']='["aacloud","nginx","website-stats","ghost","nginx"]';
check(array_column(store_dashboard(),'id')===['nginx'],'removed entries no longer pinned');
reject('plan',['id'=>'php-86','verb'=>'install']);
reject('pin',['id'=>'aacloud','pinned'=>true]);
reject('plan',$req+['args'=>['-y']]);
reject('plan',['id'=>'php-56','verb'=>'install']);
reject('plan',['id'=>'openclaw','verb'=>'install']);
$proposal=store_api('store.plan',$req);
$run=$req+['fingerprint'=>$proposal['fingerprint'],'confirm'=>true];
$_SESSION['store_plan']['expires']=time()-1;
reject('run',$run);
store_api('store.plan',$req);
reject('run',array_replace($run,['id'=>'apache']));
store_api('store.plan',$req);
reject('run',array_replace($run,['verb'=>'remove']));
store_api('store.plan',$req);
reject('run',array_replace($run,['fingerprint'=>str_repeat('f',64)]));
reject('run',$run);
store_api('store.plan',$req);
reject('run',array_replace($run,['confirm'=>false]));
$job=store_api('store.run',$run)['job'];
check(end($requests)===['op'=>'execute','fingerprint'=>str_repeat('a',64)]+$req,'Strict execution schema');
reject('run',$run);
check($job['state']==='running','Job queued');
for ($i=0;$i<2;$i++) store_api('store.job',['id'=>$job['id']]);
check($events===['store.started','store.success'],'Record one completion');
store_api('store.refresh',['confirm'=>true]);
check(end($requests)===['op'=>'refresh'],'Fixed refresh request');
echo "App Store PHP bridge passed. Platform, approvals, proxy payloads, actions and audit checked.\n";
