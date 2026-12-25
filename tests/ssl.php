<?php
declare(strict_types=1);

// Isolate PHP's HTTPS adapter from the real host, including on managed Ubuntu.
$managed=false;
$active=true;
$audit=[];
$requests=[];
function panel_can_manage(): bool {global $managed; return $managed;}
function panel_db(): PDO {
    static $db;
    return $db??=new PDO('sqlite::memory:',null,null,[PDO::ATTR_DEFAULT_FETCH_MODE=>PDO::FETCH_ASSOC]);
}
function audit(string $event,string $detail): void {global $audit; $audit[]=[$event,$detail];}
function panel_agent(string $action,array $params=[]): array {
    global $requests,$active;
    $row=['domain'=>'demo.example.test','enabled'=>$active,'https'=>true,'expires'=>2145916800];
    if ($action==='sites') return [$row];
    if ($action!=='ssl') throw new LogicException('Unexpected agent call');
    $payload=$params['payload'];
    if ($payload===['op'=>'status']) return ['ready'=>true,'timer'=>true,'sites'=>[$row]];
    $requests[]=$payload;
    return $row;
}
function verify(bool $value):void {if (!$value) throw new LogicException('SSL check failed');}
function deny(array $data):void {
    try {ssl_api('ssl.issue',$data);} catch (RuntimeException $error) {
        if ($error instanceof PDOException) throw $error;
        return;
    }
    throw new LogicException('Invalid request allowed');
}
require_once __DIR__.'/../modules/hosting.php';
require_once __DIR__.'/../modules/ssl.php';
hosting_db()->exec("INSERT INTO hosting_items(kind,name,archived) VALUES
    ('websites','demo.example.test',0),('websites','unused.example.test',0),
    ('websites','archived.example.test',1),('users','admin',0)");
$valid=['id'=>1,'agree'=>true,'confirm'=>true,'email'=>'operator@example.test'];
deny($valid);
verify(!ssl_api('ssl.status',[])['ready']);
$managed=true;
$status=ssl_api('ssl.status',[]);
verify($status['timer'] && $status['ready'] && count($status['sites'])===2);
verify($status['sites'][0]['https'] && $status['sites'][0]['expires']===2145916800 && !$status['sites'][1]['managed']);
foreach ([['id'=>2],['id'=>3],['id'=>4],['id'=>true],['agree'=>0],['confirm'=>'true'],
          ['email'=>"me@example.test\nBad: line"],['domain'=>'other.example.test']] as $change) {
    deny($change+$valid);
}
$active=false;
deny($valid);
verify(!$requests && !$audit);
$active=true;
verify(ssl_api('ssl.issue',$valid)['https']);
verify($requests===[['op'=>'issue','domain'=>'demo.example.test','email'=>'operator@example.test']]);
verify($audit===[['ssl.issue','demo.example.test']]);
echo "SSL adapter passed. Matched inventory, site state, confirmation, contact, payload and audit verified.\n";
