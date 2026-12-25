<?php
declare(strict_types=1);
if (PHP_SAPI!=='cli') {http_response_code(404);exit;}
require_once dirname(__DIR__).'/modules/cloudflare.php';

// The fixture replaces transport completely. It never consults a real zone or token.
$checks=0;
$events=[];
function audit(string $event,string $detail): void { $GLOBALS['events'][]=[$event,$detail]; }
function check(bool $ok): void {
    if (!$ok) throw new LogicException('Cloudflare fixture failure at line '.debug_backtrace(DEBUG_BACKTRACE_IGNORE_ARGS,1)[0]['line']);
    ++$GLOBALS['checks'];
}
function reject(callable $fn,string $message=''): void {
    try {$fn();}
    catch (RuntimeException $e) {
        check(!str_contains($e->getMessage(),'fixture-secret') && str_contains($e->getMessage(),$message));
        return;
    }
    throw new LogicException('Expected rejection on line '.debug_backtrace(DEBUG_BACKTRACE_IGNORE_ARGS,1)[0]['line']);
}
foreach (['CCP_CF_API_TOKEN','CCP_CF_ACCOUNT_ID','CCP_CF_ZONE_ID','CCP_CF_WRITE','CCP_HOST'] as $key) putenv($key);
$zoneId=str_repeat('a',32);
$account=str_repeat('b',32);
$rid=str_repeat('c',32);
$tid='abcde123-4567-89ab-1234-0123456789ab';
$zone=['id'=>$zoneId,'account'=>['id'=>$account],'name'=>'demo.test','status'=>'active'];
$tunnel=['name'=>'test-web','id'=>$tid,'account_tag'=>$account,'status'=>'inactive','remote_config'=>true,
    'credentials_file'=>['TunnelSecret'=>'fixture-secret'], 'token'=>'fixture-secret'];
$record=['id'=>$rid,'type'=>'A','name'=>'www.demo.test','content'=>'192.0.2.1','ttl'=>60,'proxied'=>false,
    'modified_on'=>'2026-01-01T12:00:00.000Z','meta'=>['other'=>'fixture-secret']];
$dns="/zones/$zoneId/dns_records";
$tunnels="/accounts/$account/cfd_tunnel";
$records=[];
$calls=[];
$failOn='';
$mock=static function($verb,$path,$payload) use (&$calls,&$zone,&$records,&$failOn,$zoneId,$dns,$tunnels,$tunnel,$tid,$rid) {
    $calls[]=[$verb,$path,$payload];
    $endpoint=explode('?',$path)[0];
    if ("$verb $endpoint"===$failOn) return [403,['success'=>false,'errors'=>[['code'=>10000,'message'=>'fixture-secret']]]];
    $result=match ("$verb $endpoint") {
        "GET /zones/$zoneId"=>$zone,
        "GET $dns"=>$records,
        "GET $tunnels"=>[$tunnel],
        "POST $dns","PATCH $dns/$rid"=>$payload+['id'=>$rid],
        "POST $tunnels"=>$tunnel,
        "PUT $tunnels/$tid/configurations"=>$payload,
        default=>throw new LogicException('Unexpected Cloudflare request.')
    };
    return [200,['success'=>true,'result'=>$result,'result_info'=>['total_count'=>count($result)]]];
};
$off=new CcpCloudflare($mock);
check(!$off->run('cloudflare.status',[])['configured']);
reject(fn()=>$off->run('cloudflare.dns',['zone'=>'demo.test']));
check(!$calls);
putenv("CCP_CF_ACCOUNT_ID=$account");
putenv("CCP_CF_ZONE_ID=$zoneId");
putenv('CCP_CF_API_TOKEN=fixture-secret-abcdefghijklmnop');
putenv('CCP_HOST=admin.demo.test:443');
$ro=new CcpCloudflare($mock);
$status=$ro->run('cloudflare.status',[]);
check($status['configured'] && !$status['write'] && $status['zone']['name']==='demo.test');
$input=['zone'=>'demo.test','confirm'=>true];
$new=$input+['type'=>'A','name'=>'www.demo.test','content'=>'192.0.2.2','ttl'=>3600,'proxied'=>true];
reject(fn()=>$ro->run('cloudflare.create',$new),'CCP_CF_WRITE');
putenv('CCP_CF_WRITE=1');
$cf=new CcpCloudflare($mock);
$run=fn($action,$data=[])=>$cf->run('cloudflare.'.$action,$data+$input);
reject(fn()=>$run('create',['confirm'=>false]+$new),'confirmation');
reject(fn()=>$run('dns',['zone'=>'other.test']),'zone changed');
$zone['account']['id']=str_repeat('c',32);
reject(fn()=>$run('status'),'selected account');
$zone['account']['id']=$account;
$zone['status']='pending';
reject(fn()=>$run('create',$new),'active');
$zone['status']='active';
$failOn="GET /zones/$zoneId";
reject(fn()=>$run('status'),'10000');
$failOn='';
$records=[$record];
$rows=$run('dns',['search'=>'www','page'=>2]);
check(count($rows['items'])===1 && $rows['items'][0]['editable'] && !str_contains(json_encode($rows),'fixture-secret'));
check(str_contains(end($calls)[1],'page=2') && str_contains(end($calls)[1],'name.contains=www'));
check(!$ro->run('cloudflare.dns',$input)['items'][0]['editable']);
$tu=$run('tunnels');
check($tu['items'][0]['id']===$tid && !str_contains(json_encode($tu),'fixture-secret'));
check(str_contains(end($calls)[1],'is_deleted=false'));
reject(fn()=>$run('dns',['page'=>'../../']));
reject(fn()=>$run('dns',['search'=>'&key=other']));
foreach ([
    ['name'=>'www.other.test'], ['name'=>'bad-demo.test'], ['name'=>'admin.demo.test'], ['name'=>'*.demo.test'],
    ['type'=>'NS'], ['content'=>'192.0.2.500'], ['type'=>'AAAA'], ['type'=>'CNAME','content'=>'www.demo.test'],
    ['ttl'=>55], ['ttl'=>86401], ['content'=>'192.0.2.1'], ['type'=>'TXT','content'=>"hello\r\nworld"],
    ['type'=>'MX','content'=>'mail.demo.test','priority'=>-1],
    ['type'=>'CNAME','content'=>'elsewhere.test'], ['content'=>'192.0.2.11','proxied'=>true]
] as $bad) reject(fn()=>$run('create',$bad+$new));
reject(fn()=>$run('edit',['id'=>'../../bad']+$new));
reject(fn()=>$run('edit',['id'=>$rid,'modified_on'=>'stale']+$new),'changed');
reject(fn()=>$run('edit',['id'=>str_repeat('d',32),'proxied'=>false]+$new),'removed');
reject(fn()=>$run('edit',['type'=>'AAAA','content'=>'2001:db8::1']+$record),'changed');
check(!array_filter($calls,fn($r)=>$r[0]!=='GET'));
$run('edit',$new+$record);
check(end($calls)===['PATCH',"$dns/$rid",['type'=>'A','name'=>'www.demo.test','content'=>'192.0.2.2','ttl'=>1,'proxied'=>true]]);
$records=[];
foreach ([
    $new,
    ['type'=>'AAAA','content'=>'2001:db8::5'],
    ['type'=>'CNAME','content'=>'cdn.demo.test.'],
    ['type'=>'MX','name'=>'@','content'=>'mail.demo.test','priority'=>0],
    ['type'=>'TXT','name'=>'_dmarc.demo.test','content'=>'"v=DMARC1; p=none"']
] as $ok) {
    $run('create',$ok+$new);
    check(end($calls)[0]==='POST' && end($calls)[1]===$dns && end($calls)[2]['type']===$ok['type']);
}
$create=['name'=>'test-web','hostname'=>'www.demo.test'];
reject(fn()=>$run('tunnel',['name'=>'test web']));
reject(fn()=>$run('tunnel',['hostname'=>'sub.www.demo.test']+$create));
reject(fn()=>$run('tunnel',['hostname'=>'admin.demo.test']+$create));
$records=[$record];
reject(fn()=>$run('tunnel',$create),'existing records');
$records=[];
$bare=$run('tunnel',['name'=>'test-web']);
check($bare['id']===$tid && $bare['hostname']===null && !str_contains(json_encode($bare),'fixture-secret'));
check(end($calls)===['POST',$tunnels,['name'=>'test-web','config_src'=>'cloudflare']]);
$failOn="PUT $tunnels/$tid/configurations";
$partial=$run('tunnel',$create);
check(str_contains($partial['warning'],'ingress') && end($calls)[0]==='PUT');
$failOn="POST $dns";
$partial=$run('tunnel',$create);
check(str_contains($partial['warning'],'DNS') && !str_contains(json_encode($partial),'fixture-secret'));
$failOn='';
$route=$run('tunnel',$create+['service'=>'http://127.0.0.1:2087','token'=>'bad']);
check($route['hostname']==='www.demo.test');
$config=$calls[count($calls)-3];
check($config[0]==='PUT' && $config[2]['config']['ingress']===[['hostname'=>'www.demo.test','service'=>'http://127.0.0.1:80'],['service'=>'http_status:404']]);
check(end($calls)[2]===['type'=>'CNAME','name'=>'www.demo.test','content'=>"$tid.cfargotunnel.com",'proxied'=>true,'ttl'=>1]);
check(!str_contains(json_encode([$calls,$events,$route]),'fixture-secret') && !str_contains(json_encode($events),'DMARC1'));
echo "Cloudflare offline checks passed ($checks)\n";
