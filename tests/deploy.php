<?php
declare(strict_types=1);
if (PHP_SAPI!=='cli') { http_response_code(404); exit; }
require_once dirname(__DIR__).'/modules/deploy.php';
$managed=true;
$enabled=true;
$requests=[];
$events=[];
function panel_can_manage(): bool {global $managed;return $managed;}
function panel_db(): PDO {
    static $db;
    return $db??=new PDO('sqlite::memory:',null,null,[PDO::ATTR_DEFAULT_FETCH_MODE=>PDO::FETCH_ASSOC]);
}
function sql(string $query,array $bind=[]): PDOStatement { return hosting_query($query,$bind); }
function audit(string $event,string $detail): void {global $events;$events[]=[$event,$detail];}
function panel_agent(string $action,array $params=[]): array {
    global $requests,$enabled;
    $p=$params['payload'];
    $requests[]=[$action,$p];
    $row=['domain'=>'cloud.test','mode'=>'static','version'=>'','enabled'=>$enabled,'waf'=>false];
    if ($action==='runtime' && $p===['op'=>'status']) return ['versions'=>['8.3'],'sites'=>[$row]];
    if ($action==='ssl' && $p===['op'=>'status']) return ['ready'=>true,'timer'=>true,'autoTimer'=>true,'renewalFailed'=>true,
        'sites'=>[$row+['https'=>true,'expires'=>2130000000]]];
    if ($action==='protection') return ['ufw'=>'inactive','backupTimer'=>true];
    if ($action==='runtime') return $p;
    throw new LogicException('Unexpected operation.');
}
function assert_deploy(bool $condition): void {
    if (!$condition) throw new LogicException('Deployment assertion failed.');
}
function reject_deploy(string $op,array $opts): void {
    try { deploy_api('deploy.'.$op,$opts); } catch (RuntimeException $e) {
        if ($e instanceof PDOException) throw $e;
        return;
    }
    throw new LogicException('Expected rejection of '.$op);
}
putenv('CCP_MYSQL_APP_USERS');
putenv('CCP_MYSQL_DSN');
hosting_db()->exec("INSERT INTO hosting_items(kind,name,archived) VALUES
    ('websites','cloud.test',0),('websites','archive.test',1),('users','staff',0)");
$state=deploy_api('deploy.status',[]);
assert_deploy($state['ready'] && $state['ssl'] && $state['renew'] && $state['protection']['backupTimer']);
assert_deploy(!$state['autoSSL'] && $state['autoTimer'] && $state['renewalFailed']);
assert_deploy(count($state['sites'])===1 && $state['sites'][0]['https'] && !$state['wpDatabase']);
$ok=['id'=>1,'confirm'=>true];
$options=$ok+['mode'=>'php','version'=>'8.3'];
foreach ([['id'=>true],['id'=>2],['id'=>3],['mode'=>'exec'],['shell'=>'x'],['domain'=>'other.test'],
    ['version'=>'8.2'],['version'=>'8.3;'],['confirm'=>'yes'],['confirm'=>false]] as $change) {
    reject_deploy('apply',$change+$options);
}
$enabled=false;
reject_deploy('apply',$options);
$enabled=true;
assert_deploy(deploy_api('deploy.apply',$options)===['domain'=>'cloud.test','mode'=>'php','version'=>'8.3','op'=>'apply']);
assert_deploy(sql('SELECT runtime FROM site_options WHERE site_id=1')->fetchColumn()==='8.3');
reject_deploy('wordpress',$ok+['version'=>'8.3']);
reject_deploy('publish',$ok);
reject_deploy('application',$ok+['mode'=>'node']);
reject_deploy('application',$ok+['mode'=>'static']);
reject_deploy('protect',['op'=>'stopSsh','confirm'=>true]);
reject_deploy('waf',$ok+['enabled'=>'true']);
deploy_api('deploy.waf',$ok+['enabled'=>true]);
assert_deploy(array_slice($requests,-2)===[['protection',['op'=>'prepareWaf','domain'=>'cloud.test']],
    ['runtime',['op'=>'waf','domain'=>'cloud.test','enabled'=>true]]]);
deploy_api('deploy.protect',['op'=>'backupNow','confirm'=>true]);
assert_deploy(end($requests)===['protection',['op'=>'backupNow']]);
$fields=['title'=>'Cloud','admin'=>'site_owner','password'=>bin2hex(random_bytes(9)),'email'=>'test@example.com'];
assert_deploy(deploy_wp_fields($fields)==$fields);
foreach (['admin'=>'ab','title'=>'<html>','password'=>'too-short','email'=>'not mail'] as $key=>$value) {
    try { deploy_wp_fields([$key=>$value]+$fields); } catch (RuntimeException) { continue; }
    throw new LogicException('Invalid site details accepted.');
}
assert_deploy(!str_contains(json_encode($events),$fields['password']));
$managed=false;
reject_deploy('apply',$options);
echo "Deployment adapter tests passed.\n";
