<?php
declare(strict_types=1);

// Optional local MySQL/MariaDB support. Only the service environment supplies credentials.
function ccp_mysql_allowed_dsn(string $dsn): bool
{
    if (!str_starts_with($dsn,'mysql:') || strlen($dsn) > 800) return false;
    $parts = explode(';',rtrim(substr($dsn,6),';'));
    $settings = [];
    foreach ($parts as $pair) {
        if (!str_contains($pair,'=')) return false;
        [$key,$val] = explode('=',$pair,2);
        if (isset($settings[$key])) return false;
        $settings[$key] = $val;
        $valid = match ($key) {
            'host' => in_array($val,['localhost','127.0.0.1','::1'],true),
            'port' => preg_match('/^[1-9][0-9]{0,4}$/D',$val) && (int)$val <= 65535,
            'unix_socket' => PHP_OS_FAMILY !== 'Windows' && preg_match('~^/[a-zA-Z0-9_./-]+$~D',$val)
                && !str_contains($val,'..'),
            'charset' => $val === 'utf8mb4',
            default => false,
        };
        if (!$valid) return false;
    }
    if (isset($settings['unix_socket'])) return !isset($settings['host']) && !isset($settings['port']);
    return isset($settings['host']);
}

function ccp_mysql_enabled(): bool
{
    $user = (string)getenv('CCP_MYSQL_USER');
    return extension_loaded('pdo_mysql') && ccp_mysql_allowed_dsn((string)getenv('CCP_MYSQL_DSN'))
        && trim($user) !== '' && strcasecmp(trim($user),'root') !== 0 && (string)getenv('CCP_MYSQL_PASSWORD') !== '';
}

function ccp_mysql_connect(): PDO
{
    if (!ccp_mysql_enabled()) throw new RuntimeException('MySQL is not configured. Review MYSQL.md on the server.');
    $dsn = rtrim((string)getenv('CCP_MYSQL_DSN'),';');
    if (!str_contains($dsn,';charset=')) $dsn .= ';charset=utf8mb4';
    try {
        return new PDO($dsn, getenv('CCP_MYSQL_USER'), getenv('CCP_MYSQL_PASSWORD'), [
            PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION,
            PDO::ATTR_EMULATE_PREPARES => false,
            PDO::ATTR_TIMEOUT => 4,
            PDO::ATTR_DEFAULT_FETCH_MODE => PDO::FETCH_ASSOC,
        ]);
    } catch (PDOException) {
        throw new RuntimeException('Cannot connect to the configured local MySQL service.');
    }
}

function ccp_mysql_name(string $name): string
{
    if (!preg_match('/^[a-z][a-z0-9_]{0,59}$/D',$name)) {
        throw new RuntimeException('Use 1–60 lowercase letters, digits or underscores, starting with a letter.');
    }
    return 'ccp_'.$name;
}

function ccp_mysql_identity(array $item): array
{
    $name = $item['name'] ?? '';
    $token = $item['db_token'] ?? '';
    if (($item['kind']??'')!=='mysql_databases' || !preg_match('/^ccp_[a-z][a-z0-9_]{0,59}$/D',$name)
        || !preg_match('/^[0-9a-f]{32}$/D',$token)) {
        throw new RuntimeException('Invalid panel database reference.');
    }
    return [$name, '_ccp_owner_'.$token];
}

function ccp_mysql_create(PDO $db, array $item): void
{
    [$name,$marker] = ccp_mysql_identity($item);
    try {
        // Never adopt an existing database. An exact CREATE must succeed first.
        $db->exec("CREATE DATABASE `$name` CHARACTER SET utf8mb4");
    } catch (PDOException) {
        throw new RuntimeException('Database creation failed. Check the name and the MySQL account permissions.');
    }
    try {
        $db->exec("CREATE TABLE `$name`.`$marker` (id TINYINT PRIMARY KEY) ENGINE=InnoDB");
    } catch (PDOException) {
        throw new RuntimeException("Created $name but ownership could not be recorded. Inspect it on the host before retrying.");
    }
}

function ccp_mysql_table_sql(string $schema, array $data): string
{
    if (!preg_match('/^ccp_[a-z][a-z0-9_]{0,59}$/D',$schema)) throw new RuntimeException('Invalid schema.');
    $table = strtolower(hosting_string($data,'table',63));
    $valid = static fn($s) => preg_match('/^[a-z][a-z0-9_]{0,62}$/D',$s);
    if (!$valid($table)) throw new RuntimeException('Provide a table name beginning with a letter.');
    $types = ['INTEGER'=>'INT','REAL'=>'DOUBLE','TEXT'=>'TEXT','BLOB'=>'BLOB','NUMERIC'=>'DECIMAL(20,6)'];
    $columns = $data['columns'] ?? [];
    if (!is_array($columns) || !count($columns) || count($columns)>20) throw new RuntimeException('Provide 1–20 columns.');
    $definitions = ['id'=>'id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY'];
    foreach ($columns as $col) {
        if (!is_array($col)) throw new RuntimeException('Invalid column.');
        $name = strtolower(hosting_string($col,'name',63));
        $type = $types[hosting_string($col,'type',12)]??null;
        if (!$valid($name) || isset($definitions[$name]) || !$type) throw new RuntimeException('Use unique column names and supported types.');
        $definitions[$name] = "`$name` $type";
    }
    return "CREATE TABLE `$schema`.`$table` (".implode(', ',$definitions).') ENGINE=InnoDB';
}

function ccp_mysql_tables(PDO $db, array $item, string $action, array $data): array
{
    [$schema,$marker] = ccp_mysql_identity($item);
    if (!in_array($action,['hosting.database','hosting.table'],true)) {
        throw new RuntimeException('Please use a MySQL backup utility for this database.');
    }
    $create = $action==='hosting.table' ? ccp_mysql_table_sql($schema,$data) : null;
    try {
        $check = $db->prepare("SELECT TABLE_NAME FROM information_schema.TABLES
            WHERE TABLE_SCHEMA=? AND TABLE_NAME=? AND TABLE_TYPE='BASE TABLE'");
        $check->execute([$schema,$marker]);
        if ($check->fetchColumn() !== $marker) throw new RuntimeException('The database ownership marker is missing. Check the configured host.');
        $check->closeCursor();
        if ($create!==null) {
            $db->exec($create);
            audit('hosting.table',$schema.' / '.hosting_string($data,'table',63));
        }
        $stmt = $db->prepare("SELECT TABLE_NAME, COLUMN_NAME, COLUMN_TYPE, COLUMN_KEY
            FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=? AND TABLE_NAME<>?
            ORDER BY TABLE_NAME, ORDINAL_POSITION LIMIT 5001");
        $stmt->execute([$schema,$marker]);
        $tables = [];
        $count = 0;
        foreach ($stmt as $row) {
            if (++$count > 5000) throw new RuntimeException('Schema too large for the panel. Check MySQL directly.');
            $table = $row['TABLE_NAME'];
            $tables[$table]['name'] = $table;
            $tables[$table]['columns'][] = ['name'=>$row['COLUMN_NAME'],'type'=>$row['COLUMN_TYPE'],'pk'=>(int)($row['COLUMN_KEY']==='PRI')];
        }
        return ['tables'=>array_values($tables)];
    } catch (PDOException) {
        throw new RuntimeException('MySQL operation failed. Refresh the schema and check service permissions.');
    }
}
