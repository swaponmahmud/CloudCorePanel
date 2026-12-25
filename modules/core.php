<?php
declare(strict_types=1);

const PANEL_VERSION = '0.6.0';
require_once __DIR__.'/resellers.php';
const PANEL_WIN = PHP_OS_FAMILY === 'Windows';
umask(0077);
date_default_timezone_set('UTC');

function panel_storage(): string
{
    static $root;
    if ($root) return $root;
    $path = getenv('CCP_DATA') ?: (PANEL_WIN
        ? (getenv('LOCALAPPDATA') ?: throw new RuntimeException('Set CCP_DATA to a private directory.')) . '\CloudCorePanel'
        : '/var/lib/cloud-core-panel');
    if (!preg_match('~^(?:[a-z]:[\\\\/]|/)~i', $path) || is_link($path)
        || (!is_dir($path) && !@mkdir($path, 0700, true) && !is_dir($path))
        || !is_writable($path) || !($dir = realpath($path))) {
        throw new RuntimeException('Set CCP_DATA to a writable private directory outside the web root.');
    }
    foreach ([dirname(__DIR__), $_SERVER['DOCUMENT_ROOT'] ?? ''] as $web) {
        if ($web && ($web = realpath($web)) && str_starts_with(strtolower($dir . DIRECTORY_SEPARATOR), strtolower(rtrim($web,'/\\') . DIRECTORY_SEPARATOR))) {
            throw new RuntimeException('Panel data must be stored outside the web root.');
        }
    }
    return $root = $dir;
}

function panel_files_root(): string
{
    $dir = panel_storage() . DIRECTORY_SEPARATOR . 'workspace';
    if (is_link($dir) || (!is_dir($dir) && !@mkdir($dir, 0700) && !is_dir($dir))) {
        throw new RuntimeException('Workspace is unavailable.');
    }
    return $dir;
}

function panel_db(): PDO
{
    static $db;
    if ($db) return $db;
    $db = new PDO('sqlite:' . panel_storage() . '/panel.sqlite', null, null, [
        PDO::ATTR_ERRMODE=>PDO::ERRMODE_EXCEPTION, PDO::ATTR_DEFAULT_FETCH_MODE=>PDO::FETCH_ASSOC,
    ]);
    $db->exec("PRAGMA busy_timeout=4000; PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS admin (
            id INTEGER PRIMARY KEY CHECK(id=1), username TEXT NOT NULL, password TEXT NOT NULL,
            generation INTEGER NOT NULL DEFAULT 1, otp TEXT, last_step INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS audit (
            id INTEGER PRIMARY KEY, ts INTEGER NOT NULL, event TEXT NOT NULL, detail TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS attempts (ip TEXT, ts INTEGER);
        CREATE TABLE IF NOT EXISTS preferences (name TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS samples (ts INTEGER PRIMARY KEY, snapshot TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS interface_samples (ts INTEGER PRIMARY KEY, counters TEXT NOT NULL);");
    return $db;
}

function sql(string $query, array $params=[]): PDOStatement
{
    $stmt = panel_db()->prepare($query);
    $stmt->execute($params);
    return $stmt;
}

function audit(string $event, string $detail): void
{
    sql('INSERT INTO audit(ts,event,detail) VALUES(?,?,?)',[time(),substr($event,0,90),substr($detail,0,650)]);
    sql('DELETE FROM audit WHERE id <= (SELECT max(id)-3000 FROM audit)');
}

function pref(string $key,string $default=''): string
{
    $value = sql('SELECT value FROM preferences WHERE name=?',[$key])->fetchColumn();
    return $value === false ? $default : $value;
}

function save_pref(string $key, string $value): void
{
    sql('INSERT INTO preferences(name,value) VALUES(?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value',[$key,$value]);
}

function local_request(): bool
{
    return in_array($_SERVER['REMOTE_ADDR'] ?? '', ['127.0.0.1','::1'], true)
        && preg_match('/^(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$/iD',$_SERVER['HTTP_HOST'] ?? '')
        && !isset($_SERVER['HTTP_X_FORWARDED_FOR']) && !isset($_SERVER['HTTP_FORWARDED']);
}

function panel_session(): void
{
    $tls = !empty($_SERVER['HTTPS']) && $_SERVER['HTTPS'] !== 'off';
    if (!local_request() && (!$tls || !getenv('CCP_HOST') || strcasecmp(getenv('CCP_HOST'), $_SERVER['HTTP_HOST']??'')!==0)) {
        http_response_code(403);
        exit('Cloud Core Panel requires a loopback address or the configured HTTPS host.');
    }
    ini_set('session.use_strict_mode','1');
    ini_set('session.use_only_cookies','1');
    ini_set('session.gc_maxlifetime','3600');
    $sessionDir = panel_storage().'/sessions';
    if (!is_dir($sessionDir) && !@mkdir($sessionDir,0700) && !is_dir($sessionDir)) throw new RuntimeException('Sessions directory unavailable.');
    session_save_path($sessionDir);
    session_name('ccp_'.substr(hash('sha256',panel_storage()),0,10));
    session_set_cookie_params(['httponly'=>true, 'secure'=>$tls,'samesite'=>'Strict','path'=>rtrim(str_replace('\\','/', dirname($_SERVER['SCRIPT_NAME'])),'/').'/']);
    if (!session_start()) throw new RuntimeException('Sessions are unavailable.');
    if (time() - ($_SESSION['seen']??time()) > 3600) $_SESSION=[];
    $_SESSION['csrf'] ??= bin2hex(random_bytes(32));
    if (!in_array($_GET['api']??'', ['metrics','history','summary','ssl.alerts'],true)) $_SESSION['seen']=time();
}

function panel_admin(): ?array
{
    return sql('SELECT * FROM admin WHERE id=1')->fetch() ?: null;
}

function authenticated(?array $admin): bool
{
    return $admin && !isset($_SESSION['reseller_id']) && isset($_SESSION['generation']) && $_SESSION['generation'] === (int)$admin['generation'];
}

function panel_boot(): array
{
    $admin = panel_admin();
    $auth = authenticated($admin);
    $partner=$admin && !$auth ? reseller_session() : null;
    return ['csrf'=>$_SESSION['csrf'], 'auth'=>$auth || (bool)$partner, 'first'=>!$admin, 'local'=>local_request(),
        'role'=>$auth?'admin':($partner?'reseller':'guest'),
        'username'=>$auth ? $admin['username'] : ($partner['username']??''), 'otp'=>$auth && (bool)$admin['otp'],
        'brand'=>pref('brand','Cloud Core'), 'tz'=>pref('tz','Asia/Dhaka'), 'host'=>($auth || !$admin && local_request()) ? gethostname() : '',
        'os'=>PANEL_WIN ? 'Windows' : 'Linux', 'manage'=>$auth && panel_can_manage(),
        'version'=>PANEL_VERSION,'time'=>time(), 'temp'=>str_starts_with(strtolower(panel_storage().DIRECTORY_SEPARATOR),strtolower(rtrim(sys_get_temp_dir(),'/\\').DIRECTORY_SEPARATOR))];
}

function admin_password_hash(mixed $password): string
{
    // Count Unicode characters only when setting a new administrator password.
    if (!is_string($password) || !preg_match('/\A[^\x00\r\n]{6,16}\z/u', $password)) {
        throw new RuntimeException('Use 6–16 characters for the administrator password.');
    }
    return password_hash($password, PASSWORD_DEFAULT);
}

function password_for(string $password): string
{
    if (strlen($password)<12 || strlen($password)>72 || str_contains($password,"\0")) {
        throw new RuntimeException('Choose a password between 12 and 72 bytes long.');
    }
    return password_hash($password, PASSWORD_DEFAULT);
}

function otp_key(): string
{
    $alphabet='ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
    $out='';
    for ($i=0;$i<32;$i++) $out.=$alphabet[random_int(0,31)];
    return $out;
}

function otp_step(string $secret, string $code): int
{
    if (!preg_match('/^\d{6}$/D',$code)) return 0;
    $bits='';
    foreach (str_split($secret) as $char) $bits.=sprintf('%05b',strpos('ABCDEFGHIJKLMNOPQRSTUVWXYZ234567',$char));
    $raw=implode('',array_map(fn($v)=>chr(bindec($v)),str_split($bits,8)));
    $step=intdiv(time(),30);
    for ($i=$step-1;$i<=$step+1;$i++) {
        $hash=hash_hmac('sha1',pack('N2',0,$i),$raw,true);
        $number=unpack('N',substr($hash, ord($hash[19]) & 15,4))[1] & 0x7fffffff;
        if (hash_equals(sprintf('%06d',$number % 1000000),$code)) return $i;
    }
    return 0;
}

function panel_auth(string $action, array $data): array
{
    $admin = panel_admin();
    $name=trim((string)($data['username']??''));
    $pass=(string)($data['password']??'');
    $code=trim((string)($data['code']??''));
    $ip=$_SERVER['REMOTE_ADDR'];
    if ($action==='logout') {
        if (authenticated($admin)) audit('Signed out',$admin['username']);
        elseif ($partner=reseller_session()) audit('Reseller signed out',$partner['username']);
        $_SESSION=[];
        session_destroy();
        return [];
    }
    if ($action==='setup' && !$admin && local_request()) {
        if (!preg_match('/^[a-zA-Z0-9_.-]{3,32}$/D',$name)) throw new RuntimeException('Use 3–32 letters, digits, dots, underscores or hyphens.');
        sql('INSERT INTO admin(id,username,password) VALUES(1,?,?)',[$name,admin_password_hash($data['password']??null)]);
        audit('Administrator created',$name);
    } elseif ($action==='login' && $admin) {
        sql('DELETE FROM attempts WHERE ts < ?',[time()-600]);
        if (sql('SELECT count(*) FROM attempts WHERE ip=?',[$ip])->fetchColumn() >= 8) throw new RuntimeException('Too many attempts. Try again in 10 minutes.');
        sql('INSERT INTO attempts(ip,ts) VALUES(?,?)',[$ip,time()]);
        $attempt=panel_db()->lastInsertId();
        $partner=hash_equals($admin['username'],$name) ? null : reseller_login($name);
        $verified=password_verify($pass,$partner['password']??$admin['password']);
        if (!$verified || strlen($pass)>72 || str_contains($pass,"\0") || (!$partner && !hash_equals($admin['username'],$name))) {
            audit('Failed login',$ip);
            throw new RuntimeException('Check your login details.');
        }
        if ($partner) {
            sql('DELETE FROM attempts WHERE ip=? AND rowid=?',[$ip,$attempt]);
            audit('Reseller signed in',$partner['username'].' / '.$ip);
            return reseller_start($partner);
        }
        if ($admin['otp']) {
            $step=otp_step($admin['otp'],$code);
            if (!$step || !sql('UPDATE admin SET last_step=? WHERE id=1 AND last_step<? AND generation=?',[$step,$step,$admin['generation']])->rowCount()) {
                throw new RuntimeException('Enter a new six-digit authenticator code.');
            }
        }
        sql('DELETE FROM attempts WHERE ip=? AND rowid=?',[$ip,$attempt]);
        audit('Signed in',$name.' · '.$ip);
    } elseif (authenticated($admin) && in_array($action,['password','otp.start','otp.enable','otp.disable'],true)) {
        if ($action==='otp.enable' && !$admin['otp']) {
            $secret = $_SESSION['otp_pending'] ?? '';
            if (!$secret || !($step=otp_step($secret,$code))) throw new RuntimeException('Check the code and your device clock.');
            sql('UPDATE admin SET otp=?, last_step=?, generation=generation+1 WHERE id=1',[$secret,$step]);
            audit('Two-factor authentication enabled',$admin['username']);
        } else {
            if (!password_verify($pass,$admin['password'])) throw new RuntimeException('Current password is incorrect.');
            if ($action==='password') {
                sql('UPDATE admin SET password=?,generation=generation+1 WHERE id=1',[admin_password_hash($data['newPassword']??null)]);
                audit('Password changed',$admin['username']);
            } elseif ($action==='otp.start' && !$admin['otp']) {
                return ['secret'=>$_SESSION['otp_pending']=otp_key()];
            } elseif ($action==='otp.disable' && $admin['otp'] && otp_step($admin['otp'],$code)>$admin['last_step']) {
                sql('UPDATE admin SET otp=NULL, last_step=0, generation=generation+1 WHERE id=1');
                audit('Two-factor authentication disabled',$admin['username']);
            } else throw new RuntimeException('Use a new authenticator code.');
        }
    } else throw new RuntimeException('This action is unavailable.');
    session_regenerate_id(true);
    $_SESSION=['generation'=>(int)panel_admin()['generation'],'csrf'=>bin2hex(random_bytes(32)),'seen'=>time()];
    return panel_boot();
}

function panel_can_manage(): bool
{
    return PHP_OS_FAMILY==='Linux' && getenv('CCP_MANAGE')==='1' && is_file('/usr/local/lib/cloud-core-panel/panel_agent.py');
}

function panel_agent(string $action, array $params=[]): array
{
    $tools=in_array($action,['git.history','git.commit','git.read','docker.list'],true);
    $portable=$action==='store' && PANEL_WIN;
    $read=$portable || $tools || in_array($action,['metrics','processes','storage','services','network','sites'],true);
    if (!$read && (!panel_can_manage() || !in_array($action,['site.create','site.enable','site.disable','nginx.reload','service.restart','mail','ftp','ssl','store','runtime','wordpress','apps','protection'],true))) {
        throw new RuntimeException('This action requires the managed Ubuntu agent.');
    }
    $python=getenv('CCP_PYTHON') ?: '/usr/bin/python3';
    if (PANEL_WIN && !getenv('CCP_PYTHON')) {
        $choices=array_merge(glob('C:/Program Files/Python3*/python.exe')?:[],glob('C:/laragon/bin/python/python-3*/python.exe')?:[]);
        $python=$choices[0]??'';
    }
    if (!is_file($python) || !function_exists('proc_open')) throw new RuntimeException('Install Python 3 and set CCP_PYTHON to its executable. PHP needs proc_open.');
    $cmd=$read ? [$python,'-I',dirname(__DIR__).'/agent/'.(PANEL_WIN?'windows.py':'panel_agent.py')] :
        ['/usr/bin/sudo','-n','/usr/bin/python3','-I','/usr/local/lib/cloud-core-panel/panel_agent.py','--manage'];
    if ($tools) {
        $cmd=[$python,'-I',dirname(__DIR__).'/agent/tools.py'];
        $params['storage']=panel_storage();
    }
    if ($portable) {
        $cmd=[$python,'-I','-B',dirname(__DIR__).'/agent/store_jobs.py'];
        $params['storage']=panel_storage();
    }
    // The monitoring and Git helpers never need credentials from the PHP service.
    $env=[];
    foreach (['SystemRoot','WINDIR','PROCESSOR_ARCHITECTURE','PROCESSOR_ARCHITEW6432','PATH','PATHEXT','USERPROFILE','APPDATA','LOCALAPPDATA','ProgramFiles','SystemDrive','COMSPEC','TEMP','TMP','LANG','LC_ALL','HOME','CCP_GIT','CCP_DOCKER'] as $key) {
        $value=getenv($key);
        if ($value!==false) $env[$key]=$value;
    }
    $p=proc_open($cmd,[0=>['pipe','r'],1=>['pipe','w'],2=>['file',PANEL_WIN?'NUL':'/dev/null','a']],$pipes,dirname(__DIR__),$env,['bypass_shell'=>true,'create_no_window'=>true]);
    if (!is_resource($p)) throw new RuntimeException('Could not start the local agent.');
    $input=json_encode(['action'=>$action]+$params,JSON_THROW_ON_ERROR);
    for ($offset=0;$offset<strlen($input);$offset+=$written) {
        $written=fwrite($pipes[0],substr($input,$offset));
        if (!$written) break;
    }
    fclose($pipes[0]);
    stream_set_blocking($pipes[1],false);
    $out='';
    $until=microtime(true)+($action==='store'?48:($read?10:match($action){'ssl'=>180,'wordpress'=>205,'runtime','apps'=>90,'protection'=>65,'mail','ftp'=>45,default=>24}));
    while (!feof($pipes[1])) {
        $chunk=fread($pipes[1],65536);
        if ($chunk!==false) $out.=$chunk;
        if (strlen($out)>4194304 || microtime(true)>$until) {
            proc_terminate($p);
            fclose($pipes[1]);
            proc_close($p);
            throw new RuntimeException('Agent response limit reached. Check server status.');
        }
        if (!$chunk) usleep(10000);
    }
    fclose($pipes[1]);
    proc_close($p);
    $response=json_decode($out,true);
    if (empty($response['ok'])) throw new RuntimeException($response['error']??'The local agent is unavailable. Check Python and access permissions.');
    return $response['data'];
}

function panel_metrics(bool $withInterfaces=false): array
{
    $recent=sql('SELECT ts,snapshot FROM samples ORDER BY ts DESC LIMIT 1')->fetch();
    $now=time();
    $prev=$recent ? json_decode($recent['snapshot'],true) : null;
    if ($prev && $now-$prev['ts']>=0 && $now-$prev['ts']<2) {
        if ($withInterfaces) {
            $raw=sql('SELECT counters FROM interface_samples WHERE ts=?',[$prev['ts']])->fetchColumn();
            $prev['adapters']=$raw ? json_decode($raw,true) : [];
        }
        return $prev;
    }
    $m=panel_agent('metrics');
    $m['ts']=time();
    $adapters=[];
    foreach (array_slice($m['interfaces']??[],0,128) as $nic) {
        $adapters[]=[$nic['name'],$nic['rxBytes'],$nic['txBytes'],$nic['state']];
    }
    unset($m['interfaces']);
    $dt=$m['ts']-($prev['ts']??0);
    foreach (['rxBytes'=>'rxBps','txBytes'=>'txBps','diskReadBytes'=>'readBps','diskWriteBytes'=>'writeBps'] as $src=>$key) {
        if ($dt>0 && $dt<=90 && isset($prev[$src],$m[$src]) && $m[$src]>=$prev[$src]) {
            $m[$key]=round(($m[$src]-$prev[$src])/$dt);
        } else $m[$key]??=null;
    }
    $store=panel_db();
    $store->beginTransaction();
    try {
        sql('INSERT OR REPLACE INTO samples(ts,snapshot) VALUES(?,?)',[$m['ts'],json_encode($m,JSON_THROW_ON_ERROR)]);
        sql('DELETE FROM samples WHERE ts<?',[$m['ts']-86400]);
        sql('INSERT OR REPLACE INTO interface_samples(ts,counters) VALUES(?,?)',[$m['ts'],json_encode($adapters,JSON_THROW_ON_ERROR)]);
        sql('DELETE FROM interface_samples WHERE ts<?',[$m['ts']-920]);
        $store->commit();
    } catch (Throwable $error) {
        if ($store->inTransaction()) $store->rollBack();
        throw $error;
    }
    if ($withInterfaces) $m['adapters']=$adapters;
    return $m;
}

function panel_history(int $seconds, bool $withInterfaces=false): array
{
    $query=$withInterfaces ? 'SELECT snapshot,counters FROM samples LEFT JOIN interface_samples USING(ts)' : 'SELECT snapshot FROM samples';
    $rows=sql($query.' WHERE ts>=? ORDER BY ts',[time()-min(900,max(60,$seconds))]);
    $items=[];
    foreach ($rows as $row) {
        $m=json_decode($row['snapshot'],true);
        $sample=[$m['ts'],$m['rxBps'],$m['txBps'],$m['readBps'],$m['writeBps'],$m['cpuPercent'],round($m['memoryUsed']*100/$m['memoryTotal'],1)];
        if ($withInterfaces) $sample[]=json_decode($row['counters']??'[]',true);
        $items[]=$sample;
    }
    return $items;
}
