<?php
declare(strict_types=1);
require_once __DIR__.'/files.php';
require_once __DIR__.'/hosting.php';

function run_api(string $action, array $data): array
{
    $admin=panel_admin();
    $auth=authenticated($admin);
    if (isset($_SESSION['reseller_id']) && $action!=='logout') {
        if (!$admin || !($partner=reseller_session())) {
            http_response_code(401);
            throw new RuntimeException('Your session has ended. Sign in again.');
        }
        if (!str_starts_with($action,'partner.')) {
            http_response_code(403);
            throw new RuntimeException('This action requires administrator access.');
        }
        return partner_api($partner,$action,$data);
    }
    if (in_array($action,['setup','login','logout','password','otp.start','otp.enable','otp.disable'],true)) {
        return panel_auth($action,$data);
    }
    $preview=!$admin && local_request();
    if (!$auth && (!$preview || !in_array($action,['dashboard','metrics','history','summary'],true))) {
        http_response_code(401);
        throw new RuntimeException($admin?'Sign in to continue.':'Create an administrator first.');
    }
    if (in_array($action,['metrics','dashboard','history','services','storage','processes','network','summary'],true)) session_write_close();
    if ($auth && str_starts_with($action,'deploy.')) {
        require_once __DIR__.'/deploy.php';
        return deploy_api($action,$data);
    }
    if ($auth && str_starts_with($action,'sites.')) {
        require_once __DIR__.'/sites_manager.php';
        if ($action==='sites.metrics') {
            require_once __DIR__.'/site_metrics.php';
            return site_metrics($data);
        }
        return sites_manager_api($action,$data);
    }
    if ($auth && str_starts_with($action,'db.')) {
        require_once __DIR__.'/db_manager.php';
        return db_manager_api($action,$data);
    }
    if (str_starts_with($action,'hosting.')) return hosting_api($action,$data);
    if ($auth && str_starts_with($action,'store.')) {
        require_once __DIR__.'/store.php';
        return store_api($action,$data);
    }
    if ($auth && str_starts_with($action,'reseller.')) return reseller_api($action,$data);
    if ($auth && str_starts_with($action,'mail.')) {
        require_once __DIR__.'/mail.php';
        return mail_api($action,$data);
    }
    if ($auth && str_starts_with($action,'ftp.')) {
        require_once __DIR__.'/ftp.php';
        return ftp_api($action,$data);
    }
    if ($auth && str_starts_with($action,'cloudflare.')) {
        require_once __DIR__.'/cloudflare.php';
        return cloudflare_api($action,$data);
    }
    if ($auth && str_starts_with($action,'ssl.')) {
        require_once __DIR__.'/ssl.php';
        return ssl_api($action,$data);
    }
    if (str_starts_with($action,'files.')) return files_api($action,$data);
    if (str_starts_with($action,'tools.')) {
        require_once __DIR__.'/tools.php';
        return tools_api($action,$data);
    }
    if (str_starts_with($action,'backups.')) {
        require_once __DIR__.'/backups.php';
        return backups_api($action,$data);
    }
    switch ($action) {
        case 'dashboard':
            $stats=hosting_counts();
            $response=['counts'=>$stats,'events'=>$auth ? sql('SELECT * FROM audit ORDER BY id DESC LIMIT 6')->fetchAll() : []];
            if ($auth && pref('store.pins','[]')!=='[]') {
                require_once __DIR__.'/store.php';
                $response['pinned']=store_dashboard();
            }
            try {
                $response['metrics']=panel_metrics($auth);
                $response['history']=panel_history(900,$auth);
            } catch (RuntimeException $ex) {
                if ($ex instanceof PDOException) throw $ex;
                $response['warning']=$ex->getMessage();
            }
            return $response;
        case 'metrics': return panel_metrics($auth);
        case 'history': return panel_history((int)($data['seconds']??900),$auth);
        case 'services': case 'network': case 'storage': case 'processes': return panel_agent($action);
        case 'summary':
            $rows=panel_agent('services');
            return array_values(array_filter($rows, fn($row)=>preg_match('/^(nginx|apache2|httpd|mysql(d)?|mariadb(d)?|php(-cgi|[0-9.]*-fpm)?|redis-server|docker|postfix|dovecot|cloudflared|fail2ban)$/iD',$row['name']) && !in_array($row['status'],['missing','not-found','not installed','unavailable'])));
        case 'service.restart':
            $name=(string)($data['name']??'');
            $result=panel_agent($action,['name'=>$name]);
            audit('Service restarted',$name);
            return $result;
        case 'events': return sql('SELECT * FROM audit ORDER BY id DESC LIMIT 500')->fetchAll();
        case 'config':
            $brand=trim((string)($data['brand']??''));
            if (!preg_match('/^[\p{L}\p{N}\p{M} ._-]{2,26}$/uD',$brand)) throw new RuntimeException('Enter a brand name with 2–26 characters.');
            $tz=(string)($data['tz']??'');
            if (!in_array($tz,timezone_identifiers_list(),true)) throw new RuntimeException('Choose a valid time zone.');
            save_pref('brand',$brand);
            save_pref('tz',$tz);
            audit('Panel settings updated',$brand.' · '.$tz);
            return panel_boot();
        case 'info':
            return ['metrics'=>panel_metrics(),'php'=>PHP_VERSION,'storage'=>panel_storage(),
                'extensions'=>get_loaded_extensions(),'timezones'=>timezone_identifiers_list(),
                'upload'=>ini_get('upload_max_filesize'),'memory'=>ini_get('memory_limit'),
                'sqlite'=>panel_db()->query('SELECT sqlite_version()')->fetchColumn()];
        case 'terminal':
            $cmd=(string)($data['command']??'');
            $result=match ($cmd) {
                'hostname'=>gethostname(), 'uptime'=>panel_metrics()['uptimeSeconds'].' seconds',
                'uname'=>php_uname(), 'php -v'=>'PHP '.PHP_VERSION.' ('.PHP_SAPI.')',
                'date'=>date_create('now',new DateTimeZone(pref('tz','Asia/Dhaka')))->format('r'),
                'df'=>panel_agent('storage'), 'free'=>array_intersect_key(panel_metrics(),array_flip(['memoryUsed','memoryTotal','swapUsed','swapTotal'])),
                'ps'=>array_slice(panel_agent('processes'),0,30), 'services'=>panel_agent('services'),
                'network'=>panel_agent('network'), 'metrics'=>panel_metrics(),
                'ls'=>array_values(array_diff(scandir(panel_files_root()),['.','..','.panel-data'])),
                default=>throw new RuntimeException('Unknown diagnostic. Enter help to list commands.'),
            };
            return ['output'=>is_string($result)?$result:json_encode($result,JSON_PRETTY_PRINT|JSON_UNESCAPED_SLASHES|JSON_UNESCAPED_UNICODE)];
        default: throw new RuntimeException('Unknown request.');
    }
}
