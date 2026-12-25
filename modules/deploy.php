<?php
declare(strict_types=1);
require_once __DIR__.'/sites_manager.php';
require_once __DIR__.'/db_manager.php';
require_once __DIR__.'/ssl.php';

function deploy_agent(string $action,array $payload): array
{
    return panel_agent($action,['payload'=>$payload]);
}

function deploy_socket(): bool
{
    return dbm_users() && preg_match('~(?:^mysql:|;)unix_socket=/(?:var/)?run/mysqld/mysqld\.sock(?:;|$)~D',
        (string)getenv('CCP_MYSQL_DSN'))===1;
}

function deploy_status(): array
{
    $state=['managed'=>panel_can_manage(),'ready'=>false,'versions'=>[],'sites'=>[],
        'mysql'=>ccp_mysql_enabled(),'accounts'=>dbm_users(),'wpDatabase'=>deploy_socket(),
        'adminUrl'=>dbm_admin_url(),'ssl'=>false,'renew'=>false,'protection'=>null,'warnings'=>[],
        'autoSSL'=>auto_ssl_settings()['enabled'],'autoTimer'=>false,'renewalFailed'=>false];
    $live=$ssl=[];
    if ($state['managed']) {
        try {
            $result=deploy_agent('runtime',['op'=>'status']);
            $state['versions']=$result['versions'];
            $live=array_column($result['sites'],null,'domain');
            $state['ready']=true;
        } catch (RuntimeException $e) { $state['warnings'][]=$e->getMessage(); }
        try {
            $result=deploy_agent('ssl',['op'=>'status']);
            $state['ssl']=$result['ready'];
            $state['renew']=$result['timer'];
            $state['autoTimer']=($result['autoTimer']??false)===true;
            $state['renewalFailed']=($result['renewalFailed']??false)===true;
            $ssl=array_column($result['sites'],null,'domain');
        } catch (RuntimeException $e) { $state['warnings'][]=$e->getMessage(); }
        try {
            $state['protection']=deploy_agent('protection',['op'=>'status']);
        } catch (RuntimeException $e) { $state['warnings'][]=$e->getMessage(); }
    }
    foreach (hosting_query("SELECT id,name FROM hosting_items WHERE kind='websites' AND archived=0 ORDER BY name") as $site) {
        $domain=$site['name'];
        $row=$live[$domain]??[];
        $state['sites'][]=['id'=>(int)$site['id'],'name'=>$domain,'mode'=>$row['mode']??'private',
            'version'=>$row['version']??'','enabled'=>($row['enabled']??false)===true,'waf'=>(bool)($row['waf']??false),
            'https'=>($ssl[$domain]['https']??false)===true,'expires'=>$ssl[$domain]['expires']??null];
    }
    return $state;
}

function deploy_wp_fields(array $data): array
{
    $title=hosting_string($data,'title',120);
    $admin=hosting_string($data,'admin',40);
    $email=hosting_string($data,'email',254);
    $password=hosting_string($data,'password',128);
    if ($title==='' || strpbrk($title,'<>')!==false || !preg_match('/^[a-zA-Z][a-zA-Z0-9_.-]{2,39}$/D',$admin) ||
        !preg_match('/^[a-zA-Z0-9_.+\-]+@[a-zA-Z0-9.-]+$/D',$email) || !filter_var($email,FILTER_VALIDATE_EMAIL) ||
        strlen($password)<12 || $password!==$data['password'] || !preg_match('/^[\x20-\x7E]+$/D',$password)) {
        throw new RuntimeException('Enter a title, a valid username and email, and a 12–128 character printable ASCII password without outer spaces.');
    }
    return compact('title','admin','email','password');
}

function deploy_wp(string $domain,string $version,array $data): array
{
    if (!deploy_socket()) throw new RuntimeException('WordPress requires application users and a local MySQL socket.');
    $fields=deploy_wp_fields($data);
    $ssl=array_column(deploy_agent('ssl',['op'=>'status'])['sites'],null,'domain')[$domain]??[];
    if (empty($ssl['enabled']) || empty($ssl['https']) || ($ssl['expires']??0)<=time()) {
        throw new RuntimeException('Enable HTTPS and verify a valid certificate before installing WordPress.');
    }
    deploy_agent('runtime',['op'=>'prepare','domain'=>$domain]);
    deploy_agent('wordpress',['op'=>'check','domain'=>$domain,'version'=>$version]);
    dbm_init();
    $dbPassword=bin2hex(random_bytes(22));
    $name='wp_'.bin2hex(random_bytes(6));
    $db=dbm_create(['name'=>$name,'label'=>'WordPress · '.$domain,'engine'=>'mysql','username'=>$name,
        'password'=>$dbPassword,'permission'=>'write'],true);
    if (empty($db['username'])) throw new RuntimeException($db['warning']??'Review the new WordPress database on the server.');
    try {
        $result=deploy_agent('wordpress',$fields+['domain'=>$domain,'version'=>$version,
            'dbName'=>$db['name'],'dbUser'=>$db['username'],'dbPassword'=>$dbPassword]);
        if (empty($result['installed'])) throw new RuntimeException('Could not confirm installation.');
    } catch (Throwable $e) {
        audit('wordpress.incomplete',$domain.' / '.$db['name']);
        throw new RuntimeException('WordPress installation was interrupted. Inspect '.$domain.' and '.$db['name'].' before retrying. The database was retained.');
    }
    audit('wordpress.install',$domain.' / '.$db['name']);
    return ['database'=>$db['name'],'adminUrl'=>'https://'.$domain.'/wp-admin/'];
}

function deploy_upload(string $domain,string $mode): void
{
    $file=$_FILES['bundle']??[];
    if (($file['error']??null)!==UPLOAD_ERR_OK || !is_uploaded_file($file['tmp_name']) ||
        $file['size']<1 || $file['size']>33554432 || panel_storage()!=='/var/lib/cloud-core-panel') {
        throw new RuntimeException('Upload a ZIP up to 32 MiB on the installed Ubuntu panel.');
    }
    deploy_agent('runtime',['op'=>'prepare','domain'=>$domain]);
    $token=bin2hex(random_bytes(16));
    $target=panel_storage().'/release-'.$token.'.zip';
    if (!move_uploaded_file($file['tmp_name'],$target)) throw new RuntimeException('Could not stage your ZIP.');
    try {
        if (!chmod($target,0600)) throw new RuntimeException('Could not protect your ZIP.');
        deploy_agent('apps',['op'=>'install','domain'=>$domain,'mode'=>$mode,'token'=>$token]);
    } finally {
        @unlink($target);
    }
}

function deploy_index(string $domain): array
{
    $index=dirname(hosting_public_index($domain)).'/index.php';
    $draft=files_api('files.read',['path'=>'sites/'.$domain.'/index.php'])['content'];
    if (!str_starts_with($draft,'<?php') || strlen($draft)>524288 || str_contains($draft,"\0")) {
        throw new RuntimeException('Use a PHP draft beginning with <?php of at most 512 KiB.');
    }
    if (is_link($index) || file_exists($index)) {
        hosting_regular_file($index,524288);
        $previous=file_get_contents($index);
        if ($previous===false) throw new RuntimeException('Could not save the previous PHP entry point.');
        $backup=panel_storage().'/php-'.hash('sha256',$domain).'.previous';
        hosting_atomic_write($backup,$previous,0600);
    }
    hosting_atomic_write($index,$draft,0644);
    audit('deploy.publish',$domain);
    return ['domain'=>$domain];
}

function deploy_api(string $action,array $data): array
{
    if ($action==='deploy.status' && !$data) return deploy_status();
    $allowed=match ($action) {
        'deploy.apply'=>['id','confirm','version','mode'],
        'deploy.wordpress'=>['id','confirm','version','title','admin','password','email'],
        'deploy.application'=>['id','confirm','mode'],
        'deploy.publish'=>['id','confirm'],
        'deploy.waf'=>['id','confirm','enabled'],
        'deploy.protect'=>['op','confirm'],
        default=>throw new RuntimeException('Unknown deployment action.')
    };
    if (array_diff(array_keys($data),$allowed) ||
        (($data['confirm']??false)!==true && !($action==='deploy.application' && ($data['confirm']??null)==='yes'))) {
        throw new RuntimeException('Review the deployment and confirm the change.');
    }
    if (!panel_can_manage()) throw new RuntimeException('Install the Ubuntu management agent first.');
    if ($action==='deploy.protect') {
        $op=$data['op']??'';
        if (!in_array($op,['allowWeb','startFail2ban','reloadFail2ban','backupNow'],true)) {
            throw new RuntimeException('Unsupported server operation.');
        }
        $result=deploy_agent('protection',['op'=>$op]);
        audit('deploy.protect',$op);
        return $result;
    }
    $id=sites_id($data);
    $domain=hosting_domain(hosting_item($id,'websites')['name']);
    $status=deploy_agent('runtime',['op'=>'status']);
    $current=array_column($status['sites'],null,'domain')[$domain]??null;
    if (empty($current['enabled'])) throw new RuntimeException('Deploy or enable this Nginx site in Websites first.');
    if ($action==='deploy.publish') {
        if (($current['mode']??'')!=='php') throw new RuntimeException('Activate PHP for this site before publishing.');
        return deploy_index($domain);
    }
    if ($action==='deploy.waf') {
        if (!is_bool($data['enabled']??null)) throw new RuntimeException('Select the WAF state.');
        if ($data['enabled']) deploy_agent('protection',['op'=>'prepareWaf','domain'=>$domain]);
        $result=deploy_agent('runtime',['op'=>'waf','domain'=>$domain,'enabled'=>$data['enabled']]);
        audit('deploy.waf',$domain.($data['enabled']?' / on':' / off'));
        return $result;
    }
    $mode=$action==='deploy.wordpress'?'wordpress':hosting_string($data,'mode',12);
    $version=hosting_string($data,'version',5);
    if (!in_array($mode,['static','php','wordpress','node','python','go'],true) ||
        (in_array($mode,['wordpress','php'],true)?!in_array($version,$status['versions'],true):$version!=='') ||
        ($action==='deploy.application' && !in_array($mode,['node','python','go'],true))) {
        throw new RuntimeException('Choose a supported runtime installed on this server.');
    }
    $extra=[];
    if ($action==='deploy.wordpress') $extra=deploy_wp($domain,$version,$data);
    if ($action==='deploy.application') deploy_upload($domain,$mode);
    try {
        $result=deploy_agent('runtime',compact('domain','mode','version')+['op'=>'apply']);
    } catch (RuntimeException $e) {
        if ($extra) throw new RuntimeException('WordPress installed with '.$extra['database'].'. Select existing WordPress to retry activation. '.$e->getMessage());
        if ($action==='deploy.application') throw new RuntimeException('Application staged. Check its service and retry activation. '.$e->getMessage());
        throw $e;
    }
    sites_schema();
    sites_edit(hosting_item($id,'websites'),['project'=>in_array($mode,['node','python','go'],true)?$mode:'php','runtime'=>$version?:'Static']);
    audit('deploy.'.$mode,$domain.' / '.$version);
    return $extra+$result;
}
