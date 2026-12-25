<?php
declare(strict_types=1);
if (PHP_SAPI!=='cli') {http_response_code(404); exit;}
require_once dirname(__DIR__).'/modules/db_manager.php';

// The service environment and real databases are never used by these tests.
foreach (['CCP_MYSQL_DSN','CCP_MYSQL_USER','CCP_MYSQL_PASSWORD','CCP_MYSQL_APP_USERS','CCP_PHPMYADMIN_URL'] as $var) putenv($var);
function panel_db(): PDO {
    static $db;
    return $db ??= new PDO('sqlite::memory:',null,null,[PDO::ATTR_DEFAULT_FETCH_MODE=>PDO::FETCH_ASSOC]);
}
function panel_storage(): string { return $GLOBALS['work']; }
function panel_can_manage(): bool { return false; }
function audit(string $event,string $detail): void { $GLOBALS['log'][]=[$event,$detail]; }
function pref(string $key,string $default=''): string { return $GLOBALS['prefs'][$key]??$default; }
function save_pref(string $key,string $value): void { $GLOBALS['prefs'][$key]=$value; }
function check(bool $value): void {
    if (!$value) throw new RuntimeException('Database fixture failure on line '.debug_backtrace(DEBUG_BACKTRACE_IGNORE_ARGS,1)[0]['line']);
    ++$GLOBALS['checks'];
}
function reject(callable $fn): void {
    try { $fn(); } catch (RuntimeException $e) { check(!($e instanceof PDOException)); return; }
    throw new RuntimeException('Expected rejection on line '.debug_backtrace(DEBUG_BACKTRACE_IGNORE_ARGS,1)[0]['line']);
}

final class MockServer extends PDO {
    public array $ddl=[];
    public bool $partial=false;
    public function __construct() {
        parent::__construct('sqlite::memory:',null,null,[PDO::ATTR_DEFAULT_FETCH_MODE=>PDO::FETCH_ASSOC]);
        parent::exec("ATTACH DATABASE ':memory:' AS information_schema;
            ATTACH DATABASE ':memory:' AS ccp_demo;
            CREATE TABLE information_schema.TABLES(TABLE_NAME,TABLE_SCHEMA,TABLE_TYPE,ENGINE,DATA_LENGTH,INDEX_LENGTH);
            CREATE TABLE information_schema.SCHEMATA(SCHEMA_NAME,DEFAULT_CHARACTER_SET_NAME);
            CREATE TABLE information_schema.COLUMNS(TABLE_SCHEMA,TABLE_NAME,COLUMN_NAME,COLUMN_TYPE,COLUMN_KEY,
                ORDINAL_POSITION,IS_NULLABLE,COLUMN_DEFAULT,EXTRA);
            INSERT INTO information_schema.SCHEMATA VALUES('ccp_demo','utf8mb4');
            INSERT INTO information_schema.TABLES VALUES('clients','ccp_demo','BASE TABLE','InnoDB',200,100);
            INSERT INTO information_schema.COLUMNS VALUES
                ('ccp_demo','clients','id','bigint(20) unsigned','PRI',1,'NO',NULL,'auto_increment'),
                ('ccp_demo','clients','name','text','',2,'YES',NULL,''),
                ('ccp_demo','clients','size','int(11)','',3,'YES','NULL',''),
                ('ccp_demo','clients','data','blob','',4,'YES',NULL,'');
            CREATE TABLE ccp_demo.clients(id INTEGER PRIMARY KEY,name TEXT,size INTEGER,data BLOB);
            INSERT INTO ccp_demo.clients VALUES(1,'O''Brien',NULL,X'00ff')");
    }
    public function exec(string $statement): int|false {
        $this->ddl[]=$statement;
        return 1;
    }
    public function query(string $query,?int $fetchMode=null,mixed ...$args): PDOStatement|false {
        if (str_starts_with($query,'SHOW GLOBAL VARIABLES')) {
            return parent::query("SELECT 'partial_revokes','".($this->partial?'ON':'OFF')."'");
        }
        return parent::query($query,$fetchMode,...$args);
    }
}

$checks=0;
$base=realpath(sys_get_temp_dir());
if (!$base) throw new RuntimeException('Missing temporary directory.');
$work=$base.DIRECTORY_SEPARATOR.'ccp-db-tests-'.bin2hex(random_bytes(12));
if (!mkdir($work,0700) || realpath($work)!==$work) throw new RuntimeException('Cannot create test folder.');
try {
    $state=db_manager_api('db.list',[]);
    check(!$state['mysql'] && !$state['users'] && $state['phpMyAdmin']===null && $state['items']===[]);
    reject(fn()=>db_manager_api('db.drop',[]));
    reject(fn()=>db_manager_api('db.sync',['server'=>'127.0.0.1']));
    reject(fn()=>db_manager_api('db.create',['engine'=>'mysql','name'=>'test','username'=>'demo']));
    reject(fn()=>db_manager_api('db.create',['engine'=>'mysql','name'=>'test','charset'=>'unknown']));
    reject(fn()=>db_manager_api('db.create',['engine'=>'sqlite','name'=>'test','password'=>'invalid']));
    reject(fn()=>db_manager_api('db.password',['id'=>1,'confirm'=>true]));
    reject(fn()=>db_manager_api('db.permission',['id'=>1,'confirm'=>true]));
    $first=db_manager_api('db.create',['engine'=>'sqlite','name'=>'orders','label'=>'test']);
    $id=$first['id'];
    $empty=db_manager_api('db.export',['id'=>$id]);
    check($empty['name']==='orders.sqlite' && str_starts_with(base64_decode($empty['base64']),"SQLite format 3\0"));
    hosting_database('hosting.table',['id'=>$id,'table'=>'clients','columns'=>[
        ['name'=>'note','type'=>'TEXT'],['name'=>'size','type'=>'INTEGER'],['name'=>'data','type'=>'BLOB']
    ]]);
    $local=hosting_open_db(hosting_item($id));
    $local->exec("INSERT INTO clients VALUES(1, 'test', 24, X'00ff')");
    unset($local);
    $out=db_manager_api('db.export',['id'=>$id]);
    $copy=db_manager_api('db.import',['name'=>'order_copy','base64'=>$out['base64']]);
    $copyItem=hosting_item($copy['id']);
    check(hosting_open_db($copyItem)->query('SELECT note FROM clients')->fetchColumn()==='test');
    $synced=db_manager_api('db.sync',[]);
    check(count($synced['items'])===2 && $synced['synced']>0 && $synced['warning']==='');
    foreach (db_manager_api('db.list',[])['items'] as $row) {
        check(!isset($row['db_token']) && $row['engine']==='sqlite' && $row['verified'] && $row['tables']===1 && $row['bytes']>0);
    }
    reject(fn()=>db_manager_api('db.import',['name'=>'order_copy','base64'=>$out['base64']]));
    reject(fn()=>db_manager_api('db.import',['name'=>'../outside','base64'=>$out['base64']]));
    reject(fn()=>db_manager_api('db.import',['name'=>'bad','base64'=>base64_encode('invalid')]));
    reject(fn()=>db_manager_api('db.import',['name'=>'bad','base64'=>str_repeat('A',2796205)]));
    $wal=substr_replace(base64_decode($out['base64']),"\x02\x02",18,2);
    reject(fn()=>db_manager_api('db.import',['name'=>'bad','base64'=>base64_encode($wal)]));
    $corrupt=substr_replace(base64_decode($out['base64']),"\x00\x03",16,2);
    reject(fn()=>db_manager_api('db.import',['name'=>'bad','base64'=>base64_encode($corrupt)]));
    hosting_open_db($copyItem)->exec('CREATE VIEW summary AS SELECT note FROM clients');
    $withView=db_manager_api('db.export',['id'=>$copy['id']]);
    reject(fn()=>db_manager_api('db.import',['name'=>'bad','base64'=>$withView['base64']]));
    check(count(glob($work.'/hosting-databases/*.sqlite'))===2);
    hosting_update('hosting.archive',['id'=>$copy['id']]);
    reject(fn()=>db_manager_api('db.export',['id'=>$copy['id']]));
    reject(fn()=>db_manager_api('db.export',['id'=>true]));
    reject(fn()=>db_manager_api('db.import',['name'=>'order_copy','base64'=>$out['base64']]));

    putenv('CCP_PHPMYADMIN_URL=https://tools.example.test/phpmyadmin/');
    check(dbm_admin_url()==='https://tools.example.test/phpmyadmin/');
    foreach (['https://user:pass@example.test/','https://example.test/?token=abc','http://example.test/','javascript:alert(1)'] as $bad) {
        putenv('CCP_PHPMYADMIN_URL='.$bad);
        check(dbm_admin_url()===null);
    }
    putenv('CCP_MYSQL_DSN=mysql:host=127.0.0.1;port=3309');
    check(dbm_location()==='127.0.0.1:3309');
    putenv('CCP_MYSQL_DSN');
    $token=bin2hex(random_bytes(16));
    hosting_query("INSERT INTO hosting_items(kind,name,db_token) VALUES('mysql_databases','ccp_demo',?)",[$token]);
    $item=hosting_item((int)hosting_db()->lastInsertId());
    $state=db_manager_api('db.sync',[]);
    check($state['items'][0]['verified']===false && $state['warning']!=='' && !str_contains(json_encode($state),$token));
    reject(fn()=>db_manager_api('db.export',['id'=>$item['id']]));

    $server=new MockServer();
    reject(fn()=>dbm_export_mysql($server,$item));
    reject(fn()=>dbm_mysql_snapshot($server,$item));
    $server->prepare("INSERT INTO information_schema.TABLES VALUES(?,'ccp_demo','BASE TABLE','InnoDB',200,100)")
        ->execute(['_ccp_owner_'.$token]);
    check(dbm_mysql_snapshot($server,$item)===[300,1,'utf8mb4']);
    $sql=base64_decode(dbm_export_mysql($server,$item)['base64']);
    check(!str_contains($sql,$token) && str_contains($sql,'CREATE TABLE `clients`'));
    check(str_contains($sql,"VALUES (1,CONVERT(X'4f27427269656e' USING utf8mb4),NULL,X'00ff')"));
    reject(fn()=>dbm_sql_value('INTEGER','1+1'));
    $server->prepare("UPDATE information_schema.TABLES SET TABLE_TYPE='VIEW' WHERE TABLE_NAME='clients'")->execute();
    reject(fn()=>dbm_export_mysql($server,$item));
    check(!$server->inTransaction());

    $user='ccpu_demo_0123cdef';
    $pw='my-test-password!23';
    reject(fn()=>dbm_account('root'));
    reject(fn()=>dbm_provision($server,$item,$user,$pw,'admin'));
    reject(fn()=>dbm_password('too short'));
    reject(fn()=>dbm_password($pw."'"));
    check(dbm_scope('ccp_my_db')==='`ccp\_my\_db`.*');
    $server->partial=true;
    reject(fn()=>dbm_provision($server,$item,$user,$pw,'read'));
    check(!$server->ddl);
    $server->partial=false;
    dbm_provision($server,$item,$user,$pw,'read');
    $account=dbm_account($user);
    $grant="GRANT SELECT ON `ccp\\_demo`.* TO $account";
    check(count($server->ddl)===2 && str_starts_with($server->ddl[0],"CREATE USER $account ") && $server->ddl[1]===$grant);
    dbm_verify_grants(["GRANT USAGE ON *.* TO $account",$grant],'ccp_demo','read');
    dbm_verify_grants([str_replace('SELECT','SELECT, INSERT, UPDATE, DELETE',$grant)],'ccp_demo','write');
    reject(fn()=>dbm_verify_grants([$grant],'ccp_demo','write'));
    reject(fn()=>dbm_verify_grants([$grant],'ccp_other','read'));
    reject(fn()=>dbm_verify_grants([$grant.' WITH GRANT OPTION'],'ccp_demo','read'));
    reject(fn()=>dbm_verify_grants([$grant,"GRANT SELECT ON *.* TO $account"],'ccp_demo','read'));
    check(!str_contains(json_encode($log),$pw));
    echo "Database manager checks passed ($checks).\n";
} finally {
    $dir=$work.DIRECTORY_SEPARATOR.'hosting-databases';
    if (realpath($work)===$work && realpath($dir)===$dir && !is_link($dir)) {
        foreach (scandir($dir) as $name) {
            if (preg_match('/^[a-f0-9]{32}\.sqlite$/D',$name)) unlink($dir.DIRECTORY_SEPARATOR.$name);
        }
        rmdir($dir);
    }
    if (realpath($work)===$work) rmdir($work);
}
