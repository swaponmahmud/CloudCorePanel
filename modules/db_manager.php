<?php
declare(strict_types=1);

require_once __DIR__.'/hosting.php';

// Credentials remain in the service environment or in the current request.
function dbm_init(): void
{
    hosting_db()->exec("CREATE TABLE IF NOT EXISTS db_manager (
        item_id INTEGER PRIMARY KEY REFERENCES hosting_items(id),
        username TEXT UNIQUE, permission TEXT, charset TEXT, size_bytes INTEGER,
        table_count INTEGER, verified INTEGER, checked INTEGER
    )");
}

function dbm_users(): bool
{
    return ccp_mysql_enabled() && getenv('CCP_MYSQL_APP_USERS')==='1';
}

function dbm_admin_url(): ?string
{
    $url=(string)getenv('CCP_PHPMYADMIN_URL');
    if (!$url || strlen($url)>1024 || !filter_var($url,FILTER_VALIDATE_URL)
        || !preg_match('~^https?://[a-zA-Z0-9.-]+(?::\d+)?(?:/[a-zA-Z0-9._/-]*)?$~D',$url)) return null;
    $parts=parse_url($url);
    if ($parts['scheme']!=='https' && !in_array($parts['host'],['127.0.0.1','localhost'],true)) return null;
    return $url;
}

function dbm_location(): string
{
    $dsn=(string)getenv('CCP_MYSQL_DSN');
    if (!ccp_mysql_allowed_dsn($dsn)) return 'Local server';
    if (str_contains($dsn,'unix_socket=')) return 'Local socket';
    preg_match('/(?:^mysql:|;)host=([^;]+)/',$dsn,$host);
    preg_match('/(?:^mysql:|;)port=([0-9]+)/',$dsn,$port);
    return ($host[1]==='::1'?'[::1]':$host[1]).':'.($port[1]??'3306');
}

function dbm_item(array $data, bool $mysql=false): array
{
    if (is_bool($data['id']??null)) throw new RuntimeException('Invalid database ID.');
    $item=hosting_item(hosting_number($data,'id'),$mysql?'mysql_databases':null);
    if (!in_array($item['kind'],['databases','mysql_databases'],true)) {
        throw new RuntimeException('Unknown database.');
    }
    return $item;
}

function dbm_verify(PDO $db,array $item): array
{
    [$name,$marker]=ccp_mysql_identity($item);
    $stmt=$db->prepare("SELECT TABLE_NAME FROM information_schema.TABLES
        WHERE TABLE_SCHEMA=? AND TABLE_NAME=? AND TABLE_TYPE='BASE TABLE'");
    $stmt->execute([$name,$marker]);
    if ($stmt->fetchColumn()!==$marker) throw new RuntimeException('Database ownership could not be verified.');
    $stmt->closeCursor();
    return [$name,$marker];
}

function dbm_mysql_snapshot(PDO $db,array $item): array
{
    [$schema,$marker]=dbm_verify($db,$item);
    $q=$db->prepare('SELECT DEFAULT_CHARACTER_SET_NAME FROM information_schema.SCHEMATA WHERE SCHEMA_NAME=?');
    $q->execute([$schema]);
    $charset=$q->fetchColumn();
    if (!$charset) throw new RuntimeException('Database metadata is unavailable.');
    $q=$db->prepare("SELECT COUNT(*) AS n, COALESCE(SUM(DATA_LENGTH+INDEX_LENGTH),0) AS bytes
        FROM information_schema.TABLES WHERE TABLE_SCHEMA=? AND TABLE_NAME<>? AND TABLE_TYPE='BASE TABLE'");
    $q->execute([$schema,$marker]);
    $meta=$q->fetch(PDO::FETCH_ASSOC);
    return [(int)$meta['bytes'],(int)$meta['n'],$charset];
}

function dbm_list(bool $sync): array
{
    $state=hosting_list('databases');
    $state+=['users'=>dbm_users(),'phpMyAdmin'=>dbm_admin_url(),'location'=>dbm_location(),
        'version'=>pref('dbm.version')?:null,'synced'=>(int)pref('dbm.synced')?:null,'warning'=>''];
    $connection=null;
    if ($sync && $state['mysql']) {
        try {
            $connection=ccp_mysql_connect();
            $version=$connection->query('SELECT VERSION()')->fetchColumn();
            if (is_string($version) && preg_match('/^[0-9]+\.[0-9]+(?:\.[0-9]+)?/D',$version,$match)) {
                $state['version']=(stripos($version,'mariadb')!==false?'MariaDB ':'MySQL ').$match[0];
                save_pref('dbm.version',$state['version']);
            }
        } catch (RuntimeException) {
            $connection=null;
            $state['version']=null;
            save_pref('dbm.version','');
            $state['warning']='The local MySQL server could not be reached. Check the server and service credentials.';
        }
    }
    if (!$state['mysql']) $state['version']=null;
    $cached=hosting_query('SELECT * FROM db_manager')->fetchAll(PDO::FETCH_UNIQUE|PDO::FETCH_ASSOC);
    $failed=0;
    $updated=0;
    foreach ($state['items'] as &$row) {
        $id=(int)$row['id'];
        $meta=$cached[$id]??[];
        $mysql=$row['kind']==='mysql_databases';
        $row['engine']=$mysql?'mysql':'sqlite';
        $row['location']=$mysql?$state['location']:'Private storage';
        $row['username']=$mysql?($meta['username']??null):null;
        $row['permission']=$mysql?($meta['permission']??null):null;
        $row['charset']=$mysql?($meta['charset']??null):'UTF-8';
        if ($mysql) $row['bytes']=$meta['size_bytes']??null;
        $row['tables']=$meta['table_count']??null;
        $row['verified']=$mysql?($state['mysql'] && isset($meta['verified'])?(bool)$meta['verified']:null):isset($row['bytes']);
        if (!$sync || $row['archived']) continue;
        try {
            $item=dbm_item(['id'=>$id]);
            if ($mysql) {
                if (!$connection) throw new RuntimeException('MySQL unavailable.');
                [$row['bytes'],$row['tables'],$row['charset']]=dbm_mysql_snapshot($connection,$item);
            } else {
                $local=hosting_open_db($item);
                $row['tables']=(int)$local->query("SELECT count(*) FROM sqlite_master WHERE type='table' AND name NOT GLOB 'sqlite_*'")->fetchColumn();
                unset($local);
            }
            $row['verified']=true;
            $updated++;
        } catch (RuntimeException) {
            $row['verified']=false;
            $row['tables']=$row['bytes']=null;
            ++$failed;
        }
        hosting_query('INSERT INTO db_manager(item_id,size_bytes,table_count,charset,verified,checked) VALUES(?,?,?,?,?,?)
            ON CONFLICT(item_id) DO UPDATE SET size_bytes=excluded.size_bytes,table_count=excluded.table_count,
            charset=excluded.charset,verified=excluded.verified,checked=excluded.checked',
            [$id,$row['bytes'],$row['tables'],$row['charset'],(int)$row['verified'],time()]);
    }
    unset($row);
    if ($sync) {
        if ($failed) $state['warning']=trim($state['warning']." $failed managed database(s) could not be verified.");
        $state['synced']=time();
        save_pref('dbm.synced',(string)$state['synced']);
        audit('db.sync',"$updated verified, $failed unavailable");
    }
    return $state;
}

function dbm_password(mixed $password): string
{
    if (!is_string($password) || !preg_match('/^[!-~]{12,64}$/D',$password) || strpbrk($password,"'\"\\")!==false) {
        throw new RuntimeException('Use 12–64 printable ASCII characters without spaces, quotes or backslashes.');
    }
    return $password;
}

function dbm_role(mixed $permission): string
{
    if (!in_array($permission,['read','write'],true)) throw new RuntimeException('Choose read or write access.');
    return $permission;
}

function dbm_account(string $user): string
{
    if (!preg_match('/^ccpu_[a-z][a-z0-9_]{0,17}_[a-f0-9]{8}$/D',$user) ||
        strcasecmp($user,(string)getenv('CCP_MYSQL_USER'))===0) {
        throw new RuntimeException('Invalid managed application account.');
    }
    return "'$user'@'localhost'";
}

function dbm_scope(string $schema): string
{
    if (!preg_match('/^ccp_[a-z][a-z0-9_]{0,59}$/D',$schema)) throw new RuntimeException('Invalid schema.');
    // MySQL/MariaDB interpret underscores in schema-level grants as wildcards.
    return '`'.str_replace('_','\\_',$schema).'`.*';
}

function dbm_check_grant_mode(PDO $db): void
{
    $row=$db->query("SHOW GLOBAL VARIABLES WHERE Variable_name='partial_revokes'")->fetch(PDO::FETCH_NUM);
    if ($row && !in_array(strtoupper((string)$row[1]),['OFF','0'],true)) {
        throw new RuntimeException('Manage users on the host when MySQL partial revokes are enabled.');
    }
}

function dbm_provision(PDO $db, array $item, string $username,string $password,string $role,bool $wordpress=false): void
{
    dbm_role($role);
    [$schema]=dbm_verify($db,$item);
    $account=dbm_account($username);
    $scope=dbm_scope($schema);
    $rights=$role==='read'?'SELECT':'SELECT, INSERT, UPDATE, DELETE';
    if ($wordpress) $rights='SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, DROP';
    $secret=$db->quote(dbm_password($password));
    if ($secret===false) throw new RuntimeException('Cannot prepare account credentials.');
    dbm_check_grant_mode($db);
    // Exact CREATE only, never replace or grant to an existing account.
    $db->exec("CREATE USER $account IDENTIFIED BY $secret");
    $db->exec("GRANT $rights ON $scope TO $account");
}

function dbm_create(array $data, bool $wordpress=false): array
{
    $name=strtolower(hosting_string($data,'name',63));
    $label=hosting_string($data,'label',180);
    $username=hosting_string($data,'username',18);
    if (($data['engine']??null)==='sqlite') {
        if ($username!=='' || !empty($data['password'])) throw new RuntimeException('SQLite uses file access only.');
        return hosting_create(['section'=>'databases','engine'=>'sqlite','name'=>$name,'label'=>$label]);
    }
    if (($data['engine']??null)!=='mysql') throw new RuntimeException('Choose a supported database engine.');
    $schema=ccp_mysql_name($name);
    $charset=$data['charset']??'utf8mb4';
    if (!in_array($charset,['utf8mb4','latin1'],true)) throw new RuntimeException('Unsupported character set.');
    if ($username!=='') {
        if (!dbm_users()) throw new RuntimeException('Application user provisioning is disabled on this host.');
        if (!preg_match('/^[a-z][a-z0-9_]{0,17}$/D',$username)) {
            throw new RuntimeException('Enter a lowercase username starting with a letter, up to 18 letters, digits or underscores.');
        }
        $user='ccpu_'.$username.'_'.bin2hex(random_bytes(4));
        dbm_account($user);
        $password=dbm_password($data['password']??null);
        $role=dbm_role($data['permission']??null);
    } elseif (!empty($data['password'])) {
        throw new RuntimeException('Enter an application username or clear its password.');
    }
    $server=ccp_mysql_connect();
    if (isset($user)) dbm_check_grant_mode($server);
    $panel=hosting_db();
    $panel->beginTransaction();
    $token=bin2hex(random_bytes(16));
    $item=['kind'=>'mysql_databases','name'=>$schema,'db_token'=>$token];
    try {
        $insert=hosting_query("INSERT INTO hosting_items(kind,name,label,db_token) VALUES('mysql_databases',?,?,?)
            ON CONFLICT(kind,name) DO NOTHING",[$schema,$label,$token]);
        if (!$insert->rowCount()) throw new RuntimeException('This name is already registered. Check archived databases too.');
        $id=(int)$panel->lastInsertId();
        hosting_query('INSERT INTO db_manager(item_id,charset) VALUES(?,?)',[$id,$charset]);
        if ($charset==='utf8mb4') {
            ccp_mysql_create($server,$item);
        } else {
            [, $marker]=ccp_mysql_identity($item);
            $server->exec("CREATE DATABASE `$schema` CHARACTER SET latin1");
            try {
                $server->exec("CREATE TABLE `$schema`.`$marker` (id TINYINT PRIMARY KEY) ENGINE=InnoDB");
            } catch (PDOException) {
                throw new RuntimeException("Created $schema but the marker failed. Check the server before retrying.");
            }
        }
        $panel->commit();
    } catch (Throwable $e) {
        if ($panel->inTransaction()) $panel->rollBack();
        throw $e;
    }
    audit('hosting.create',"mysql_databases / $schema");
    $result=['id'=>$id,'name'=>$schema];
    if (isset($user)) {
        try {
            dbm_provision($server,$item,$user,$password,$role,$wordpress);
            if ($wordpress) $role='wordpress';
            hosting_query('UPDATE db_manager SET username=?,permission=? WHERE item_id=?',[$user,$role,$id]);
            $result['username']=$user;
            audit('db.user.create',"$schema / $user / $role");
        } catch (RuntimeException) {
            // MySQL DDL commits independently. Never drop users or data to compensate.
            $result['warning']="Database created. Account setup was incomplete. Check $user@localhost on the server before retrying.";
            audit('db.user.incomplete',"$schema / $user");
        }
    }
    return $result;
}

// Re-authenticate the app account, then accept only its original database-scoped grants.
function dbm_verify_grants(array $grants, string $schema,string $role): void
{
    dbm_role($role);
    $scope=dbm_scope($schema);
    $found=false;
    foreach ($grants as $line) {
        if (str_starts_with($line,'GRANT USAGE ON *.* TO ') && !str_contains($line,'WITH GRANT OPTION')) continue;
        if ($found || !preg_match('/^GRANT ([A-Z, ]+) ON (.+) TO [^ ]+$/D',$line,$match) || $match[2]!==$scope) {
            throw new RuntimeException('Account grants changed outside the panel. Check them on the host.');
        }
        $rights=array_map('trim',explode(',',$match[1]));
        sort($rights);
        if ($rights!==($role==='read'?['SELECT']:['DELETE','INSERT','SELECT','UPDATE'])) {
            throw new RuntimeException('Unexpected application privileges. Check them on the host.');
        }
        $found=true;
    }
    if (!$found) throw new RuntimeException('Missing application grant. Review this account on the host.');
}

function dbm_change(string $action,array $data): array
{
    if (!dbm_users()) throw new RuntimeException('Application user provisioning is disabled on this host.');
    if (($data['confirm']??false)!==true) throw new RuntimeException('Confirm the application account change.');
    $item=dbm_item($data,true);
    $meta=hosting_query('SELECT username,permission FROM db_manager WHERE item_id=?',[$item['id']])->fetch(PDO::FETCH_ASSOC);
    if (empty($meta['username'])) throw new RuntimeException('Only accounts created for this database can be changed.');
    if ($meta['permission']==='wordpress') throw new RuntimeException('WordPress credentials belong to the installed site.');
    $user=$meta['username'];
    $account=dbm_account($user);
    $current=dbm_password($data['currentPassword']??null);
    $service=ccp_mysql_connect();
    [$schema]=dbm_verify($service,$item);
    dbm_check_grant_mode($service);
    try {
        $app=new PDO((string)getenv('CCP_MYSQL_DSN'),$user,$current,[
            PDO::ATTR_ERRMODE=>PDO::ERRMODE_EXCEPTION, PDO::ATTR_TIMEOUT=>4, PDO::ATTR_EMULATE_PREPARES=>false,
        ]);
    } catch (PDOException) {
        throw new RuntimeException('Check the current application password and localhost account.');
    }
    if ($app->query('SELECT CURRENT_USER()')->fetchColumn()!==$user.'@localhost') {
        throw new RuntimeException('Cannot verify this localhost user.');
    }
    dbm_verify_grants($app->query('SHOW GRANTS')->fetchAll(PDO::FETCH_COLUMN),$schema,$meta['permission']);
    if ($action==='db.password') {
        $password=dbm_password($data['password']??null);
        if ($current===$password) throw new RuntimeException('Choose a different password.');
        $secret=$app->quote($password);
        if ($secret===false) throw new RuntimeException('Cannot prepare account credentials.');
        $app->exec("ALTER USER $account IDENTIFIED BY $secret");
    } else {
        $role=dbm_role($data['permission']??null);
        if ($role!==$meta['permission']) {
            $scope=dbm_scope($schema);
            $service->exec($role==='write'?"GRANT INSERT, UPDATE, DELETE ON $scope TO $account":
                "REVOKE INSERT, UPDATE, DELETE ON $scope FROM $account");
            hosting_query('UPDATE db_manager SET permission=? WHERE item_id=?',[$role,$item['id']]);
        }
    }
    audit($action,"$schema / $user");
    return ['id'=>(int)$item['id'],'username'=>$user,'permission'=>$role??$meta['permission']];
}

// Inspect the standalone file read-only. SQL text from uploads is never executed.
function dbm_validate_sqlite(string $path): void
{
    $flags=class_exists('Pdo\\Sqlite')?Pdo\Sqlite::ATTR_OPEN_FLAGS:PDO::SQLITE_ATTR_OPEN_FLAGS;
    $readonly=class_exists('Pdo\\Sqlite')?Pdo\Sqlite::OPEN_READONLY:PDO::SQLITE_OPEN_READONLY;
    $db=new PDO('sqlite:'.$path,null,null,[PDO::ATTR_ERRMODE=>PDO::ERRMODE_EXCEPTION,$flags=>$readonly]);
    $db->exec('PRAGMA trusted_schema=OFF; PRAGMA query_only=ON; PRAGMA cell_size_check=ON');
    $count=0;
    $rule='~^CREATE TABLE "((?!sqlite_)[a-z][a-z0-9_]{0,62})" \("id" INTEGER PRIMARY KEY'
        .'(?:, "(?!sqlite_)[a-z][a-z0-9_]{0,62}" (?:INTEGER|REAL|TEXT|BLOB|NUMERIC)){1,20}\)$~D';
    foreach ($db->query('SELECT type,name,tbl_name,sql FROM sqlite_master LIMIT 101',PDO::FETCH_ASSOC) as $row) {
        if (++$count>100 || $row['type']!=='table' || !preg_match($rule,(string)$row['sql'],$match)
            || $row['name']!==$match[1] || $row['tbl_name']!==$match[1]) {
            throw new RuntimeException('Use a panel SQLite backup with up to 100 standard tables and no other objects.');
        }
    }
    if ($db->query('PRAGMA integrity_check(1)')->fetchColumn()!=='ok'
        || $db->query('PRAGMA encoding')->fetchColumn()!=='UTF-8') {
        throw new RuntimeException('Use an intact UTF-8 SQLite backup.');
    }
}

function dbm_import(array $data): array
{
    $name=strtolower(hosting_string($data,'name',63));
    if (!preg_match('/^[a-z][a-z0-9_]{0,62}$/D',$name)) {
        throw new RuntimeException('Use 1–63 letters, digits and underscores. Start with a letter.');
    }
    $label=hosting_string($data,'label',180);
    $encoded=$data['base64']??null;
    $bytes=is_string($encoded) && strlen($encoded)<=2796204 ? base64_decode($encoded,true) : false;
    if ($bytes===false || strlen($bytes)>2097152 || strlen($bytes)<512
        || !str_starts_with($bytes,"SQLite format 3\0") || substr($bytes,18,2)!=="\x01\x01") {
        throw new RuntimeException('Select a standalone SQLite backup up to 2 MiB, without WAL mode.');
    }
    $token=bin2hex(random_bytes(16));
    $path=hosting_db_path($token);
    $handle=@fopen($path,'xb');
    if (!$handle) throw new RuntimeException('Could not create a new database file.');
    try {
        @chmod($path,0600);
        try {
            if (fwrite($handle,$bytes)!==strlen($bytes) || !fflush($handle)) {
                throw new RuntimeException('Could not save the entire database.');
            }
        } finally {
            fclose($handle);
        }
        try {
            dbm_validate_sqlite($path);
        } catch (PDOException) {
            throw new RuntimeException('Invalid or damaged SQLite backup.');
        }
        $insert=hosting_query("INSERT INTO hosting_items(kind,name,label,db_token) VALUES('databases',?,?,?)
            ON CONFLICT(kind,name) DO NOTHING",[$name,$label,$token]);
        if (!$insert->rowCount()) throw new RuntimeException('Choose a new database name. Archived names remain reserved.');
    } catch (Throwable $e) {
        @unlink($path);
        throw $e;
    }
    $id=(int)hosting_db()->lastInsertId();
    audit('db.import',$name);
    return ['id'=>$id,'name'=>$name];
}

function dbm_sql_value(string $type, mixed $value): string
{
    if ($value===null) return 'NULL';
    $value=(string)$value;
    if ($type==='TEXT') return "CONVERT(X'".bin2hex($value)."' USING utf8mb4)";
    if ($type==='BLOB') return "X'".bin2hex($value)."'";
    if (!preg_match('/^-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?$/D',$value)) {
        throw new RuntimeException('The database contains an unsupported numeric value.');
    }
    return $value;
}

// Only serialize known panel tables. Rebuild their SQL from validated identifiers and
// type mappings instead of including arbitrary stored definitions in the download.
function dbm_export_tables(PDO $db,string $schema,string $marker): array
{
    $q=$db->prepare("SELECT t.TABLE_NAME, t.TABLE_TYPE, t.ENGINE, c.COLUMN_NAME, c.COLUMN_TYPE,
            c.COLUMN_KEY, c.IS_NULLABLE, c.COLUMN_DEFAULT, c.EXTRA
        FROM information_schema.TABLES t LEFT JOIN information_schema.COLUMNS c
        ON c.TABLE_SCHEMA=t.TABLE_SCHEMA AND c.TABLE_NAME=t.TABLE_NAME
        WHERE t.TABLE_SCHEMA=? AND t.TABLE_NAME<>?
        ORDER BY t.TABLE_NAME,c.ORDINAL_POSITION LIMIT 2101");
    $q->execute([$schema,$marker]);
    $types=['int'=>'INTEGER','double'=>'REAL','decimal(20,6)'=>'NUMERIC','text'=>'TEXT','blob'=>'BLOB'];
    $tables=[];
    $error='Use server backup tools for databases outside the panel table format or over 100 tables.';
    while ($row=$q->fetch(PDO::FETCH_ASSOC)) {
        $table=$row['TABLE_NAME'];
        $name=$row['COLUMN_NAME'];
        if ($row['TABLE_TYPE']!=='BASE TABLE' || $row['ENGINE']!=='InnoDB'
            || !preg_match('/^[a-z][a-z0-9_]{0,62}$/D',$table)
            || !preg_match('/^[a-z][a-z0-9_]{0,62}$/D',(string)$name)) throw new RuntimeException($error);
        $type=preg_replace('/^(bigint|int)\(\d+\)/','$1',strtolower($row['COLUMN_TYPE']));
        if (!isset($tables[$table])) {
            if (count($tables)>=100 || $name!=='id' || $type!=='bigint unsigned'
                || $row['COLUMN_KEY']!=='PRI' || $row['EXTRA']!=='auto_increment') throw new RuntimeException($error);
            $tables[$table]=[];
        } else {
            if (count($tables[$table])>=20 || !isset($types[$type]) || $row['COLUMN_KEY']!==''
                || $row['EXTRA']!=='' || $row['IS_NULLABLE']!=='YES'
                || !in_array($row['COLUMN_DEFAULT'],[null,'NULL'],true)) throw new RuntimeException($error);
            $tables[$table][]=['name'=>$name,'type'=>$types[$type]];
        }
    }
    return $tables;
}

function dbm_export_mysql(PDO $db,array $item): array
{
    [$schema,$marker]=dbm_verify($db,$item);
    if ($db->getAttribute(PDO::ATTR_DRIVER_NAME)==='mysql') {
        $buffer=class_exists('Pdo\\Mysql')?Pdo\Mysql::ATTR_USE_BUFFERED_QUERY:PDO::MYSQL_ATTR_USE_BUFFERED_QUERY;
        $db->setAttribute($buffer,false);
        $db->setAttribute(PDO::ATTR_STRINGIFY_FETCHES,true);
        $db->exec('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ');
    }
    $db->beginTransaction();
    $sql="-- Cloud Core Panel application tables for $schema\nSET NAMES utf8mb4;\n";
    $count=0;
    try {
        $tables=dbm_export_tables($db,$schema,$marker);
        foreach ($tables as $table=>$columns) {
            $ddl=ccp_mysql_table_sql($schema,['table'=>$table,'columns'=>$columns]);
            $sql.=str_replace("`$schema`.",'',$ddl).";\n";
            $names=array_merge(['id'],array_column($columns,'name'));
            $types=array_merge(['INTEGER'],array_column($columns,'type'));
            $fields='`'.implode('`,`',$names).'`';
            $rows=$db->query("SELECT $fields FROM `$schema`.`$table` ORDER BY `id` LIMIT 50001");
            try {
                while ($row=$rows->fetch(PDO::FETCH_NUM)) {
                    $values=array_map('dbm_sql_value',$types,$row);
                    $sql.="INSERT INTO `$table` VALUES (".implode(',',$values).");\n";
                    if (++$count>50000 || strlen($sql)>8388608) {
                        throw new RuntimeException('Use a server backup for exports over 8 MiB or 50,000 rows.');
                    }
                }
            } finally {
                $rows->closeCursor();
            }
        }
    } finally {
        $db->rollBack();
    }
    audit('db.export',$schema);
    return ['name'=>$schema.'.sql','base64'=>base64_encode($sql)];
}

function dbm_export(array $data): array
{
    $item=dbm_item($data);
    return $item['kind']==='databases' ? hosting_database('hosting.download',$data)
        : dbm_export_mysql(ccp_mysql_connect(),$item);
}

function db_manager_api(string $action,array $data): array
{
    $allowed=match($action) {
        'db.list','db.sync'=>[],
        'db.create'=>['engine','name','label','charset','username','password','permission'],
        'db.password'=>['id','currentPassword','password','confirm'],
        'db.permission'=>['id','currentPassword','permission','confirm'],
        'db.export'=>['id'],
        'db.import'=>['name','label','base64'],
        default=>throw new RuntimeException('Unknown database operation.'),
    };
    if (array_diff(array_keys($data),$allowed)) throw new RuntimeException('Unsupported database option.');
    try {
        dbm_init();
        return match($action) {
            'db.list','db.sync'=>dbm_list($action==='db.sync'),
            'db.create'=>dbm_create($data),
            'db.password','db.permission'=>dbm_change($action,$data),
            'db.export'=>dbm_export($data),
            'db.import'=>dbm_import($data),
        };
    } catch (PDOException) {
        // Driver messages may echo SQL, account details or private paths.
        throw new RuntimeException('Database operation failed. Check the server, permissions and database name.');
    }
}
