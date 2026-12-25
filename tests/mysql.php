<?php
declare(strict_types=1);
if (PHP_SAPI!=='cli') {http_response_code(404); exit;}
require_once dirname(__DIR__).'/modules/hosting.php';

// Never instantiate a MySQL connection. All SQL metadata lives in temporary SQLite memory.
putenv('CCP_MYSQL_DSN');
putenv('CCP_MYSQL_USER');
putenv('CCP_MYSQL_PASSWORD');
function panel_db(): PDO {
    static $db;
    return $db ??= new PDO('sqlite::memory:',null,null,[PDO::ATTR_DEFAULT_FETCH_MODE=>PDO::FETCH_ASSOC]);
}
function panel_can_manage(): bool { return false; }
function audit(string $event,string $detail): void {}
function verify(bool $ok):void {
    if (!$ok) throw new RuntimeException('MySQL fixture check failed.');
    ++$GLOBALS['checks'];
}
function expect_error(callable $fn):void {
    try {$fn();} catch(RuntimeException) {verify(true);return;}
    throw new RuntimeException('Expected rejection.');
}
final class MysqlStub extends PDO {
    public array $ddl=[];
    public bool $reject=false;
    public function __construct() {
        parent::__construct('sqlite::memory:',null,null,[PDO::ATTR_DEFAULT_FETCH_MODE=>PDO::FETCH_ASSOC]);
        parent::exec("ATTACH DATABASE ':memory:' AS information_schema;
          CREATE TABLE information_schema.TABLES(TABLE_NAME,TABLE_SCHEMA,TABLE_TYPE);
          CREATE TABLE information_schema.COLUMNS(TABLE_SCHEMA,TABLE_NAME,COLUMN_NAME,COLUMN_TYPE,COLUMN_KEY,ORDINAL_POSITION);
          INSERT INTO information_schema.COLUMNS VALUES('ccp_demo','client','id','bigint unsigned','PRI',1)");
    }
    public function exec(string $statement):int|false {
        $this->ddl[]=$statement;
        if ($this->reject) throw new PDOException('Duplicate database');
        return 1;
    }
}
$checks=0;
verify(!ccp_mysql_enabled());
verify(ccp_mysql_allowed_dsn('mysql:host=127.0.0.1;port=3306;charset=utf8mb4'));
verify(ccp_mysql_allowed_dsn('mysql:host=localhost'));
foreach (['sqlite::memory:', 'mysql:host=example.test', 'mysql:host=localhost;dbname=test',
          'mysql:host=127.0.0.1;host=localhost','mysql:port=3306'] as $dsn) {
    verify(!ccp_mysql_allowed_dsn($dsn));
}
expect_error(fn()=>hosting_create(['section'=>'databases','name'=>'demo','engine'=>'mysql']));
verify(hosting_counts()['databases']===0);
verify(ccp_mysql_name('demo')==='ccp_demo');
expect_error(fn()=>ccp_mysql_name('bad name'));
$token = bin2hex(random_bytes(16));
hosting_query("INSERT INTO hosting_items(kind,name,db_token) VALUES('mysql_databases','ccp_demo',?)",[$token]);
$item=hosting_item(1);
$rows=hosting_list('databases')['items'];
verify(count($rows)===1 && $rows[0]['engine']==='mysql' && !isset($rows[0]['db_token']));
verify(hosting_counts()['databases']===1);
verify(!hosting_query("SELECT db_token FROM hosting_items WHERE kind='databases'")->fetchColumn());
$db=new MysqlStub();
$db->reject=true;
expect_error(fn()=>ccp_mysql_create($db,$item));
verify(count($db->ddl)===1);
$db->reject=false;
ccp_mysql_create($db,$item);
verify(count($db->ddl)===3 && str_starts_with($db->ddl[1],'CREATE DATABASE ') && str_contains($db->ddl[2],$token));
$data=['table'=>'client','columns'=>[['name'=>'note','type'=>'TEXT']]];
expect_error(fn()=>ccp_mysql_tables($db,$item,'hosting.table',$data));
verify(count($db->ddl)===3);
$db->prepare("INSERT INTO information_schema.TABLES VALUES(?,?,'BASE TABLE')")->execute(['_ccp_owner_'.$token,'ccp_demo']);
$result=ccp_mysql_tables($db,$item,'hosting.table',$data);
verify(count($db->ddl)===4 && str_contains($db->ddl[3],'AUTO_INCREMENT'));
verify($result['tables'][0]['columns'][0]['pk']===1);
expect_error(fn()=>ccp_mysql_table_sql('ccp_demo',['table'=>'invalid-table']+$data));
expect_error(fn()=>ccp_mysql_table_sql('ccp_demo',['columns'=>[['name'=>'id','type'=>'TEXT']]]+$data));
expect_error(fn()=>ccp_mysql_table_sql('ccp_demo',['columns'=>[['name'=>'val','type'=>'unknown']]]+$data));
expect_error(fn()=>ccp_mysql_tables($db,$item,'hosting.download',[]));
hosting_update('hosting.archive',['id'=>1]);
verify(hosting_counts()['databases']===0);
hosting_update('hosting.restore',['id'=>1]);
verify(hosting_counts()['databases']===1);
echo "Passed $checks optional MySQL checks with in-memory fixtures.\n";

