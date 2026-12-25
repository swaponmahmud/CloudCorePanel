<?php
declare(strict_types=1);
require_once __DIR__.'/store_catalog.php';

function store_entries(?string $release=null): array
{
    $entries=[];
    foreach (store_catalog() as $entry) {
        $id=$entry['id'];
        $portable=$entry['windows'];
        $ubuntu=$entry['releases'];
        unset($entry['windows'],$entry['releases']);
        $entry['local']=PANEL_WIN ? $portable!==null : (bool)$ubuntu;
        if (!$ubuntu || (PANEL_WIN && $portable!==null)) {
            $entry['url']=$portable;
            $entry['package']=match($id){
                'nodejs'=>'node.exe','google-drive'=>'rclone.exe','python-manager'=>'python.exe',default=>'php.exe'
            };
            if (str_starts_with($id,'php-')) {
                $entry['description']='Run PHP scripts with the portable Windows x64 thread-safe build.';
                $entry['note']='The panel keeps its current PHP version.';
            } elseif ($id==='python-manager') {
                $entry['name']='Python (embeddable)';
                $entry['description']='Use the lightweight Windows x64 Python runtime inside an application.';
                $entry['note']='The embeddable distribution omits pip and the standard installer.';
            }
            if (PANEL_WIN) $entry['note'].=' Installed separately from Laragon and PATH.';
        } else {
            $suite=$release!==null && isset($ubuntu[$release])?$release:array_key_first($ubuntu);
            $entry['package']=$ubuntu[$suite];
            $entry['url']='https://packages.ubuntu.com/'.$suite.'/'.$entry['package'];
            if (str_starts_with($id,'php-')) $entry['name'].=' FPM';
            if ($id==='python-manager') {
                $entry['name']='Python venv';
                $entry['description']='Create isolated virtual environments using the distribution’s Python 3 runtime.';
            }
        }
        $entries[$id]=$entry;
    }
    return $entries;
}

function store_pins(): array
{
    $pins=json_decode(pref('store.pins','[]'),true);
    return is_array($pins)?array_values(array_unique(array_filter($pins,'is_string'))):[];
}

function store_dashboard(): array
{
    $apps=store_entries();
    $links=[];
    foreach (store_pins() as $id) {
        if (isset($apps[$id])) $links[]=array_intersect_key($apps[$id],array_flip(['name','id','category']));
    }
    return $links;
}

function store_detected(): array
{
    if (!PANEL_WIN) return [];
    $found=['php-'.PHP_MAJOR_VERSION.PHP_MINOR_VERSION=>PHP_VERSION];
    $root=dirname(__DIR__,3).'/bin';
    if (strcasecmp(basename(dirname($root)),'laragon')!==0) return $found;
    $binaries=['nodejs'=>'node.exe','php'=>'php.exe','python'=>'python.exe'];
    foreach ($binaries as $kind=>$exe) {
        foreach (glob($root.'/'.$kind.'/*',GLOB_ONLYDIR)?:[] as $dir) {
            if (!is_file($dir.'/'.$exe) || !preg_match('/(?:^|(?<=-))v?(\d+)(?:\.(\d+)(?:\.\d+){0,2})?/',basename($dir),$v)) continue;
            $version=ltrim($v[0],'v');
            if ($kind==='php' && !isset($v[2])) continue;
            $id=match($kind){'php'=>'php-'.$v[1].$v[2],'python'=>'python-manager',default=>$kind};
            if (!isset($found[$id]) || version_compare($version,$found[$id],'>')) $found[$id]=$version;
        }
    }
    return $found;
}

function store_host(array $payload): array
{
    if (PANEL_WIN) {
        if (!local_request() || getenv('CCP_STORE')==='0') {
            throw new RuntimeException('Portable operations require an enabled panel on localhost.');
        }
    } elseif (!panel_can_manage() || getenv('CCP_STORE')!=='1') {
        throw new RuntimeException('Enable the managed App Store on Ubuntu to change system packages.');
    }
    return panel_agent('store',['payload'=>$payload]);
}

function store_record(?array $job): void
{
    if (!$job || $job['state']==='running' || pref('store.hostLast')===$job['id']) return;
    audit('store.'.$job['state'],trim($job['verb'].' '.$job['app']).' ('.$job['id'].')');
    save_pref('store.hostLast',$job['id']);
}

function store_list(): array
{
    $detected=store_detected();
    $pins=store_pins();
    try {
        $status=store_host(['op'=>'status']);
    } catch (RuntimeException $e) {
        $status=['items'=>[],'ready'=>false,'warning'=>$e->getMessage(),'job'=>null];
    }
    $rows=array_column($status['items'],null,'id');
    $job=$status['job']??null;
    store_record($job);
    $defaults=['installed'=>null,'candidate'=>null,'upgradable'=>false,'blocked'=>'',
        'removeBlocked'=>'','path'=>null,'managed'=>false,'checkUpdate'=>false];
    $items=[];
    foreach (store_entries($status['release']??null) as $id=>$app) {
        $app+=$defaults;
        $app['detected']=$app['local']?($detected[$id]??null):null;
        $app['pinned']=in_array($id,$pins,true);
        $app['actions']=[];
        if ($app['local']) {
            $row=$rows[$id]??[];
            // A confirmed missing release is different from an offline version check.
            // Keep installed software accessible even if the upstream build disappears.
            if (empty($row['installed']) && (!empty($row['unavailable']) ||
                (!PANEL_WIN && $status['ready'] && empty($row['candidate'])))) continue;
            if (!$row) {
                $app['blocked']=$status['warning']?:'Update the package index and check the installed agent.';
            } else {
                $app=array_replace($app,array_intersect_key($row,$defaults));
                if ($status['ready'] && !$app['blocked']) {
                    if (!$app['installed']) {
                        if (PANEL_WIN || $app['candidate']) $app['actions'][]='install';
                    } else {
                        if ($app['upgradable'] || $app['checkUpdate']) $app['actions'][]='update';
                        if (!$app['removeBlocked']) $app['actions'][]='remove';
                    }
                }
            }
        }
        $items[]=$app;
    }
    return ['ready'=>$status['ready'],'warning'=>$status['warning'],'os'=>PANEL_WIN?'Windows':'Ubuntu',
        'items'=>$items,'job'=>$job];
}

function store_api(string $action,array $data): array
{
    $expected=match($action) {
        'store.list'=>[], 'store.pin'=>['id','pinned'], 'store.job'=>['id'],
        'store.plan'=>['id','verb'], 'store.run'=>['id','verb','fingerprint','confirm'],
        'store.refresh'=>['confirm'], default=>throw new RuntimeException('Unknown App Store operation.')
    };
    if (count($data)!==count($expected) || array_diff($expected,array_keys($data))) {
        throw new RuntimeException('Invalid App Store request.');
    }
    if ($action==='store.list') return store_list();
    $id=$data['id']??'';
    if (!is_string($id)) throw new RuntimeException('Invalid app identifier.');
    if ($action==='store.job') {
        if (!preg_match('/^[a-f0-9]{32}$/D',$id)) throw new RuntimeException('Invalid operation ID.');
        $result=store_host(['op'=>'job','id'=>$id]);
        store_record($result['job']);
        return $result;
    }
    if (in_array($action,['store.refresh','store.run'],true) && $data['confirm']!==true) {
        throw new RuntimeException('Review and confirm this operation.');
    }
    if ($action==='store.refresh') {
        $result=store_host(['op'=>'refresh']);
        audit('store.started','refresh ('.$result['job']['id'].')');
        return $result;
    }
    $app=store_entries()[$id]??throw new RuntimeException('Unknown application.');
    if ($action==='store.pin') {
        if (!is_bool($data['pinned'])) throw new RuntimeException('Invalid pin setting.');
        $pins=array_values(array_diff(store_pins(),[$id]));
        if ($data['pinned']) $pins[]=$id;
        save_pref('store.pins',json_encode($pins,JSON_THROW_ON_ERROR));
        return ['pinned'=>$data['pinned']];
    }
    $verb=$data['verb'];
    if (!in_array($verb,['install','update','remove'],true) || !$app['local']) {
        throw new RuntimeException('This package operation is unavailable on this host.');
    }
    $request=compact('id','verb');
    if ($action==='store.plan') {
        unset($_SESSION['store_plan']);
        $plan=store_host(['op'=>'plan']+$request);
        $_SESSION['store_plan']=$request+['fingerprint'=>$plan['fingerprint'],'expires'=>time()+300];
        return $plan;
    }
    $plan=$_SESSION['store_plan']??null;
    unset($_SESSION['store_plan']);
    $fingerprint=$data['fingerprint'];
    if (!$plan || $plan['expires']<time() || $plan['id']!==$id || $plan['verb']!==$verb ||
        !is_string($fingerprint) || !preg_match('/^[a-f0-9]{64}$/D',$fingerprint) || !hash_equals($plan['fingerprint'],$fingerprint)) {
        throw new RuntimeException('The approval expired or changed. Review the proposed changes again.');
    }
    $result=store_host(['op'=>'execute','fingerprint'=>$fingerprint]+$request);
    $job=$result['job'];
    if ($job['state']==='running') audit('store.started',"$verb $id (".$job['id'].')');
    else store_record($job);
    return $result;
}
