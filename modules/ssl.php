<?php
declare(strict_types=1);
require_once __DIR__.'/auto_ssl.php';

function ssl_notifications(array $result): array
{
    $alerts=[];
    if ($result['renewalFailed']) $alerts[]='Automatic renewal failed. Check cloud-core-renew.service and the Nginx reload hook.';
    if (!$result['timer']) $alerts[]='Certificate renewal timer is inactive. Check cloud-core-renew.timer.';
    if ($result['settings']['enabled'] && !$result['autoTimer']) $alerts[]='Auto SSL jobs are waiting. Check cloud-core-autossl.timer.';
    foreach ($result['sites'] as $site) {
        if (!$site['https']) continue;
        $name=$site['domain'];
        $expiry=$site['expires'];
        if (!$expiry) $alerts[]="$name has an unreadable certificate. Check the installed chain.";
        elseif ($expiry<=time()) $alerts[]="$name has an expired certificate.";
        elseif ($expiry<=time()+15*86400) {
            $days=(int)ceil(($expiry-time())/86400);
            $alerts[]="$name expires in $days ".($days===1?'day.':'days.').' Verify renewal.';
        }
    }
    return $alerts;
}

// Cache host checks for the dashboard. Avoid reading every certificate every
// time an administrator opens the panel or refreshes the notification bell.
function ssl_alerts(bool $refresh=false): array
{
    if (!panel_can_manage()) return [];
    auto_ssl_init();
    $row=hosting_query('SELECT * FROM auto_ssl_policy WHERE id=1')->fetch(PDO::FETCH_ASSOC);
    if ($refresh || time()-(int)$row['checked']>=600) {
        $current=ccp_ssl_status();
        $alerts=$current['alerts'];
    } else {
        $alerts=json_decode($row['health'],true,5,JSON_THROW_ON_ERROR);
    }
    $job=hosting_query("SELECT h.name,j.message FROM auto_ssl_jobs j JOIN hosting_items h ON h.id=j.site_id
        WHERE j.state='retry' AND h.archived=0 ORDER BY j.updated DESC LIMIT 3")->fetchAll(PDO::FETCH_ASSOC);
    foreach ($job as $item) $alerts[]=$item['name'].' • '.$item['message'].' Auto SSL will retry.';
    if ($row['enabled'] && time()-(int)$row['heartbeat']>900 && hosting_query(
        "SELECT 1 FROM auto_ssl_jobs WHERE state IN ('queued','running','retry') AND updated<? LIMIT 1",[time()-900])->fetchColumn()) {
        $alerts[]='Auto SSL worker has not checked in. Check cloud-core-autossl.service.';
    }
    return $alerts;
}

function ccp_ssl_status(): array
{
    $inventory=hosting_query("SELECT id,name FROM hosting_items WHERE kind='websites' AND archived=0 ORDER BY name")->fetchAll(PDO::FETCH_ASSOC);
    $jobs=auto_ssl_jobs();
    $result=['ready'=>false,'timer'=>false,'sites'=>[],'warning'=>'','settings'=>auto_ssl_settings(),
        'managed'=>panel_can_manage(),'autoTimer'=>false,'renewalFailed'=>false,'alerts'=>[]];
    $states=[];
    if (!panel_can_manage()) {
        $result['warning']='Enable the managed Ubuntu agent to check Nginx and issue certificates.';
    } else {
        try {
            $snapshot=panel_agent('ssl',['payload'=>['op'=>'status']]);
            $result['ready']=($snapshot['ready']??false)===true;
            $result['timer']=($snapshot['timer']??false)===true;
            $result['autoTimer']=($snapshot['autoTimer']??false)===true;
            $result['renewalFailed']=($snapshot['renewalFailed']??false)===true;
            foreach ($snapshot['sites'] as $row) $states[$row['domain']]=$row;
            if (!$result['ready']) {
                $result['warning']=$snapshot['warning']??'Check the Certbot installation and SSL setup on Ubuntu.';
            }
        } catch (RuntimeException $error) {
            $result['warning']=$error->getMessage();
        }
    }
    foreach ($inventory as $site) {
        $live=$states[$site['name']]??null;
        $result['sites'][]=[
            'id'=>(int)$site['id'],'domain'=>$site['name'],'managed'=>(bool)$live,
            'enabled'=>($live['enabled']??false)===true,'https'=>($live['https']??false)===true,
            'expires'=>isset($live['expires'])?(int)$live['expires']:null,
            'www'=>($live['www']??false)===true,'force'=>($live['force']??false)===true,
            'job'=>$jobs[$site['id']]??null,
        ];
    }
    if (isset($snapshot)) {
        $result['alerts']=ssl_notifications($result);
        if (!$result['ready']) $result['alerts'][]=$result['warning'];
        $encoded=json_encode($result['alerts'],JSON_THROW_ON_ERROR);
        $old=hosting_query('SELECT health FROM auto_ssl_policy WHERE id=1')->fetchColumn();
        if ($encoded!==$old) {
            foreach (array_diff($result['alerts'],json_decode($old,true,5,JSON_THROW_ON_ERROR)) as $alert) audit('ssl.alert',$alert);
        }
        hosting_query('UPDATE auto_ssl_policy SET checked=?,health=? WHERE id=1',[time(),$encoded]);
    } elseif ($result['managed']) {
        $result['alerts']=json_decode(hosting_query('SELECT health FROM auto_ssl_policy WHERE id=1')->fetchColumn(),true,5,JSON_THROW_ON_ERROR);
        $result['alerts'][]='Certificate status is temporarily unavailable. Refresh after the current server operation.';
    }
    return $result;
}

function ssl_api(string $action, array $data): array
{
    if ($action==='ssl.status') return ccp_ssl_status();
    if ($action==='ssl.alerts') return ['alerts'=>ssl_alerts()];
    if (!panel_can_manage()) throw new RuntimeException('Certificates need the managed Ubuntu agent.');
    if ($action==='ssl.configure') return auto_ssl_configure($data);
    if ($action==='ssl.queue' || $action==='ssl.pause') return auto_ssl_site_action($action,$data);
    if ($action!=='ssl.issue') throw new RuntimeException('Unknown certificate operation.');
    if (($data['confirm']??false)!==true || ($data['agree']??false)!==true) {
        throw new RuntimeException("Confirm domain control and accept the Let's Encrypt Subscriber Agreement.");
    }
    $email=ssl_contact($data);
    auto_ssl_init();
    if (is_bool($data['id']??null) || isset($data['domain'])) {
        throw new RuntimeException('Select a registered website by ID.');
    }
    $site=hosting_item(hosting_number($data,'id'),'websites');
    $domain=hosting_domain($site['name']);
    if ((hosting_live_sites()[$domain]??null)!=='enabled') {
        throw new RuntimeException('Enable the managed Nginx website before issuing a certificate.');
    }
    $result=panel_agent('ssl',['payload'=>['op'=>'issue','domain'=>$domain,'email'=>$email]]);
    hosting_query('UPDATE auto_ssl_policy SET checked=0 WHERE id=1');
    audit('ssl.issue',$domain);
    return $result;
}

