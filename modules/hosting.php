<?php
declare(strict_types=1);
require_once __DIR__.'/mysql.php';

// Hosting inventory is independent of panel logins and operating-system accounts.
const HOSTING_SECTIONS = ['websites', 'databases', 'emails', 'ftp', 'users', 'resellers', 'dns'];

function hosting_db(): PDO
{
    static $connection = null;
    if ($connection instanceof PDO) {
        return $connection;
    }
    $db = panel_db();
    $db->exec(<<<'SQL'
        CREATE TABLE IF NOT EXISTS hosting_items (
            id INTEGER PRIMARY KEY,
            kind TEXT NOT NULL,
            name TEXT NOT NULL,
            label TEXT NOT NULL DEFAULT '',
            archived INTEGER NOT NULL DEFAULT 0,
            site_id INTEGER,
            db_token TEXT,
            nginx TEXT NOT NULL DEFAULT 'local',
            serial INTEGER NOT NULL DEFAULT 0,
            created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (kind, name)
        );
        CREATE TABLE IF NOT EXISTS hosting_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            site_id INTEGER NOT NULL REFERENCES hosting_items(id),
            owner TEXT NOT NULL,
            type TEXT NOT NULL,
            value TEXT NOT NULL,
            ttl INTEGER NOT NULL,
            priority INTEGER NOT NULL,
            UNIQUE (site_id, owner, type, value, priority)
        );
        SQL);
    return $connection = $db;
}

function hosting_query(string $sql, array $bind = []): PDOStatement
{
    $stmt = hosting_db()->prepare($sql);
    $stmt->execute($bind);
    return $stmt;
}

function hosting_counts(): array
{
    $counts = array_fill_keys(['websites', 'databases', 'emails', 'users', 'resellers'], 0);
    foreach (hosting_query('SELECT kind, count(*) AS total FROM hosting_items WHERE archived=0 GROUP BY kind') as $row) {
        $kind = $row['kind'] === 'mysql_databases' ? 'databases' : $row['kind'];
        if (isset($counts[$kind])) {
            $counts[$kind] += (int)$row['total'];
        }
    }
    return $counts;
}

function hosting_string(array $data, string $key, int $limit = 255): string
{
    $raw = $data[$key] ?? '';
    if (!is_string($raw) || strlen($raw) > $limit || preg_match('/[\x00-\x1f\x7f]/', $raw)) {
        throw new RuntimeException('Invalid text for ' . $key . '.');
    }
    return trim($raw);
}

function hosting_number(array $data, string $key, int $min = 1, int $max = PHP_INT_MAX): int
{
    $value = filter_var($data[$key] ?? null, FILTER_VALIDATE_INT, [
        'options' => ['min_range' => $min, 'max_range' => $max],
    ]);
    if ($value === false) {
        throw new RuntimeException("Enter a valid number for $key between $min and $max.");
    }
    return $value;
}

function hosting_domain(string $raw): string
{
    $domain = strtolower(preg_replace('/\.$/', '', $raw));
    if (strlen($domain) > 253 || !str_contains($domain, '.') ||
        !filter_var($domain, FILTER_VALIDATE_DOMAIN, FILTER_FLAG_HOSTNAME) ||
        preg_match('/(?:^|\.)(?:con|prn|aux|nul|com[1-9]|lpt[1-9])\./i', $domain) ||
        preg_match('/\.\d+$/', $domain) || str_ends_with($domain, '.')) {
        throw new RuntimeException('Enter a fully qualified domain such as example.com. Use Punycode for international names.');
    }
    return $domain;
}

function hosting_item(int $id, ?string $kind = null, bool $includeArchived = false): array
{
    $row = hosting_query('SELECT * FROM hosting_items WHERE id=?', [$id])->fetch(PDO::FETCH_ASSOC);
    if (!$row || ($kind !== null && $row['kind'] !== $kind) || (!$includeArchived && $row['archived'])) {
        throw new RuntimeException('This resource is unavailable. Refresh the list.');
    }
    return $row;
}

function hosting_db_path(string $token): string
{
    $base = realpath(panel_storage());
    if (!$base || !preg_match('/^[a-f0-9]{32}$/D', $token)) {
        throw new RuntimeException('Invalid database location.');
    }
    $dir = $base . DIRECTORY_SEPARATOR . 'hosting-databases';
    if (!is_dir($dir) && !@mkdir($dir, 0700) && !is_dir($dir)) {
        throw new RuntimeException('Could not create the private database directory.');
    }
    $path = $dir . DIRECTORY_SEPARATOR . $token . '.sqlite';
    if (is_link($dir) || realpath($dir) !== $dir || is_link($path) ||
        (file_exists($path) && (!is_file($path) || realpath($path) !== $path || (@lstat($path)['nlink'] ?? 2) !== 1))) {
        throw new RuntimeException('Invalid database location.');
    }
    return $path;
}

function hosting_open_db(array $item): PDO
{
    $path = hosting_db_path($item['db_token']);
    if (!is_file($path)) {
        throw new RuntimeException('Database file is missing. Restore it from backup.');
    }
    $db = new PDO('sqlite:' . $path, null, null, [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
    $db->exec('PRAGMA trusted_schema=OFF; PRAGMA busy_timeout=3000;');
    return $db;
}

function hosting_create(array $data, ?array $partner=null): array
{
    $auto = null;
    $kind = hosting_string($data, 'section');
    $name = strtolower(hosting_string($data, 'name'));
    $label = hosting_string($data, 'label', 180);
    $siteId = null;
    $token = null;
    if ($kind === 'websites') {
        if ($partner === null) {
            require_once __DIR__.'/auto_ssl.php';
            $auto = auto_ssl_options($data);
        }
        $name = hosting_domain($name);
        if (strlen($name) > 180) {
            throw new RuntimeException('Managed website names must be 180 characters or shorter.');
        }
    } elseif ($kind === 'databases') {
        if (!preg_match('/^[a-z][a-z0-9_]{0,62}$/D', $name)) {
            throw new RuntimeException('Use 1–63 letters, digits and underscores. Start with a letter.');
        }
        $token = bin2hex(random_bytes(16));
        $engine = hosting_string($data,'engine',12) ?: 'sqlite';
        if ($engine === 'mysql') {
            if (!ccp_mysql_enabled()) throw new RuntimeException('MySQL is not configured on this host.');
            $name = ccp_mysql_name($name);
            $kind = 'mysql_databases';
        } elseif ($engine !== 'sqlite') {
            throw new RuntimeException('Unsupported database engine.');
        }
    } elseif (in_array($kind, ['emails', 'ftp', 'users', 'resellers'], true)) {
        if (!preg_match('/^[a-z0-9][a-z0-9_.+-]{0,63}$/D', $name) ||
            str_contains($name, '..') || str_ends_with($name, '.')) {
            throw new RuntimeException('Use a valid account name with up to 64 characters.');
        }
        if ($kind === 'emails' || $kind === 'ftp') {
            $siteId = hosting_number($data, 'siteId');
            $site = hosting_item($siteId, 'websites');
            $name .= '@' . $site['name'];
            if (strlen($name) > 254) {
                throw new RuntimeException('This account name is too long.');
            }
        }
    } else {
        throw new RuntimeException('Unknown resource type.');
    }
    $db = hosting_db();
    $db->beginTransaction();
    $created = null;
    try {
        $insert = hosting_query(
            'INSERT INTO hosting_items(kind,name,label,site_id,db_token) VALUES(?,?,?,?,?) ON CONFLICT(kind,name) DO NOTHING',
            [$kind, $name, $label, $siteId, $token]
        );
        if (!$insert->rowCount()) {
            throw new RuntimeException('This name is already registered. Check archived items too.');
        }
        $id = (int)$db->lastInsertId();
        if ($kind === 'websites') {
            if ($partner) reseller_assign($id,$partner);
            if ($auto) auto_ssl_enqueue($id, $name, $auto, true);
            files_ensure_dir('sites/' . $name);
        } elseif ($kind === 'mysql_databases') {
            ccp_mysql_create(ccp_mysql_connect(), ['kind'=>$kind, 'name'=>$name, 'db_token'=>$token]);
        } elseif ($kind === 'databases') {
            $path = hosting_db_path($token);
            $handle = @fopen($path, 'xb');
            if (!$handle) {
                throw new RuntimeException('Could not create the database file.');
            }
            fclose($handle);
            $created = $path;
            @chmod($path, 0600);
            // Force SQLite to write a real database header, even before the first table.
            hosting_open_db(['db_token' => $token])->exec('PRAGMA user_version=0');
        }
        $db->commit();
    } catch (Throwable $e) {
        if ($db->inTransaction()) {
            $db->rollBack();
        }
        if ($created !== null && is_file($created)) {
            @unlink($created);
        }
        throw $e;
    }
    audit('hosting.create', "$kind / $name");
    return ['id' => $id, 'name' => $name] + ($auto ? ['autoQueued'=>1] : []);
}

function hosting_live_sites(): array
{
    $states = [];
    foreach (panel_agent('sites') as $site) {
        if (isset($site['domain'], $site['enabled'])) {
            $states[$site['domain']] = $site['enabled'] ? 'enabled' : 'disabled';
        }
    }
    return $states;
}

function hosting_list(string $kind): array
{
    if (!in_array($kind, HOSTING_SECTIONS, true)) {
        throw new RuntimeException('Unknown resource type.');
    }
    $canManage = panel_can_manage();
    $offline = false;
    $live = [];
    if ($kind === 'websites' && $canManage) {
        try {
            $live = hosting_live_sites();
        } catch (Throwable $e) {
            $canManage = false;
            $offline = true;
        }
    }
    $sites = hosting_query("SELECT id,name FROM hosting_items WHERE kind='websites' AND archived=0 ORDER BY name")->fetchAll(PDO::FETCH_ASSOC);
    $items = hosting_query(
        'SELECT i.id,i.kind,i.name,i.label,i.archived,i.site_id,i.nginx,i.created,i.db_token,p.archived AS parent_archived,
            (SELECT count(*) FROM hosting_records r WHERE r.site_id=i.id) AS records
         FROM hosting_items i LEFT JOIN hosting_items p ON i.site_id=p.id
         WHERE i.kind IN (?,?) ORDER BY i.id DESC', [$kind === 'dns' ? 'websites' : $kind, $kind === 'databases' ? 'mysql_databases' : null]
    )->fetchAll(PDO::FETCH_ASSOC);
    foreach ($items as &$item) {
        if ($kind === 'websites' && $canManage) {
            $item['nginx'] = $live[$item['name']] ?? 'local';
        }
        if ($item['kind'] === 'mysql_databases') {
            $item['engine'] = 'mysql';
        } elseif ($kind === 'databases') {
            $path = hosting_db_path($item['db_token']);
            $item['bytes'] = is_file($path) ? filesize($path) : null;
        }
        unset($item['db_token']);
    }
    unset($item);
    return ['items' => $items, 'sites' => $sites, 'canManage' => $canManage, 'offline' => $offline,
        'mysql' => in_array($kind, ['websites', 'databases'], true) && ccp_mysql_enabled()];
}

function hosting_update(string $action, array $data): array
{
    $item = hosting_item(hosting_number($data, 'id'), null, true);
    if ($action === 'hosting.edit') {
        hosting_query('UPDATE hosting_items SET label=? WHERE id=?', [hosting_string($data, 'label', 180), $item['id']]);
    } else {
        $archived = $action === 'hosting.archive' ? 1 : 0;
        if ($archived && $item['kind'] === 'websites') {
            require_once __DIR__.'/auto_ssl.php';
            auto_ssl_init();
            if (hosting_query("SELECT 1 FROM auto_ssl_jobs WHERE site_id=? AND state='running'",[$item['id']])->fetchColumn()) {
                throw new RuntimeException('Wait for Auto SSL to finish before archiving this site.');
            }
            $state = panel_can_manage() ? (hosting_live_sites()[$item['name']] ?? 'local') : $item['nginx'];
            if ($state === 'enabled') {
                throw new RuntimeException('Disable the Nginx site before archiving it.');
            }
        }
        if (!$archived && $item['site_id']) {
            hosting_item((int)$item['site_id'], 'websites');
        }
        if (!$archived && $item['kind'] === 'websites') {
            reseller_init();
            files_ensure_dir('sites/' . $item['name']);
        }
        if (!hosting_query('UPDATE hosting_items SET archived=? WHERE id=?', [$archived, $item['id']])->rowCount()) {
            throw new RuntimeException('Increase the reseller website limit before restoring this site.');
        }
    }
    audit($action, $item['kind'] . ' / ' . $item['name']);
    return ['id' => (int)$item['id']];
}

function hosting_nginx(array $data): array
{
    if (!panel_can_manage()) {
        throw new RuntimeException('Nginx management is disabled on this server.');
    }
    $item = hosting_item(hosting_number($data, 'id'), 'websites');
    $command = hosting_string($data, 'command');
    $expected = ['local' => 'create', 'enabled' => 'disable', 'disabled' => 'enable'];
    $current = hosting_live_sites()[$item['name']] ?? 'local';
    if (($expected[$current] ?? '') !== $command || !$command) {
        throw new RuntimeException('Site status changed. Refresh the list.');
    }
    $domain = hosting_domain($item['name']);
    $response=panel_agent('site.' . $command, ['domain' => $domain]);
    $status = $command === 'disable' ? 'disabled' : 'enabled';
    hosting_query('UPDATE hosting_items SET nginx=? WHERE id=?', [$status, $item['id']]);
    if ($command==='disable') {
        require_once __DIR__.'/auto_ssl.php';
        auto_ssl_pause((int)$item['id'],'Website disabled. Queue again after enabling.');
    }
    audit('nginx.site.' . $command, $domain);
    return ['status' => $status] + (isset($response['warning'])?['warning'=>$response['warning']]:[]);
}

// Only a single self-contained document is published. No user-supplied
// filesystem path, directory traversal or recursive deployment is accepted.
function hosting_public_index(string $domain): string
{
    if (PHP_OS_FAMILY !== 'Linux' || !panel_can_manage()) {
        throw new RuntimeException('Publishing requires the Linux management agent.');
    }
    $domain = hosting_domain($domain);
    $web = '/var/www/cloud-core-panel';
    $site = $web . '/' . $domain;
    $public = $site . '/public';
    $matched = false;
    foreach (panel_agent('sites') as $config) {
        if (($config['domain'] ?? '') !== $domain) continue;
        if (!in_array($config['mode']??'static',['static','php'],true)) {
            throw new RuntimeException('This site serves a separate application. Switch to static or PHP mode to publish HTML.');
        }
        if ($matched || ($config['root'] ?? '') !== $public || ($config['enabled'] ?? false) !== true) {
            throw new RuntimeException('The managed site is disabled or its configuration changed.');
        }
        $matched = true;
    }
    if (!$matched) {
        throw new RuntimeException('Enable the Nginx site before publishing.');
    }
    clearstatcache(true);
    foreach (['/var', '/var/www', $web, $site, $public] as $dir) {
        $info = @lstat($dir);
        if (!$info || ($info['mode'] & 0170000) !== 0040000 || ($info['mode'] & 0022)
            || realpath($dir) !== $dir || ($dir !== $public && $info['uid'] !== 0)) {
            throw new RuntimeException('Verify the ownership and permissions of the managed Nginx directories.');
        }
    }
    if (!is_writable($public) || $info['uid'] === 0 ||
        (function_exists('posix_geteuid') && (int)posix_geteuid() !== $info['uid'])) {
        throw new RuntimeException('Run the panel as the dedicated site owner to publish.');
    }
    return $public . '/index.html';
}

function hosting_regular_file(string $path, int $limit): array
{
    clearstatcache(true, $path);
    $info = @lstat($path);
    if (!$info || ($info['mode'] & 0170000) !== 0100000 || $info['nlink'] !== 1 ||
        $info['size'] > $limit || ($info['mode'] & 0022) || realpath($path) !== $path ||
        $info['uid'] !== fileowner(dirname($path))) {
        throw new RuntimeException('Expected a regular, owner-managed file within the size limit. Links are unsupported.');
    }
    return $info;
}

function hosting_atomic_write(string $file, string $text, int $mode): void
{
    // A dotfile is inaccessible to the managed Nginx vhost during staging.
    $stage = dirname($file) . '/.ccp-' . bin2hex(random_bytes(16));
    $handle = @fopen($stage, 'xb');
    if (!$handle) throw new RuntimeException('Unable to stage a new file.');
    try {
        if (fwrite($handle, $text) !== strlen($text) || !fflush($handle) || !fsync($handle) || !chmod($stage, $mode)) {
            throw new RuntimeException('The publication could not be staged. Check available disk space.');
        }
        fclose($handle);
        if (!@rename($stage, $file)) {
            throw new RuntimeException('Could not replace the file. The current page is unchanged.');
        }
    } finally {
        if (is_resource($handle)) fclose($handle);
        if (is_file($stage)) @unlink($stage);
    }
}

function hosting_revision(string $html): array
{
    if (strlen($html) > 524288 || str_contains($html, "\0") || !preg_match('//u', $html)) {
        throw new RuntimeException('Use a UTF-8 index.html of at most 512 KB.');
    }
    return ['content' => $html, 'version' => hash('sha256', $html)];
}

function hosting_publication(string $action, array $data): array
{
    $site = hosting_item(hosting_number($data, 'id'), 'websites');
    $domain = $site['name'];
    $index = hosting_public_index($domain);
    $directory = panel_storage() . '/publication-history';
    if (!is_dir($directory) && !@mkdir($directory, 0700) && !is_dir($directory)) {
        throw new RuntimeException('Could not prepare private revision storage.');
    }
    if (is_link($directory) || realpath($directory) !== $directory ||
        (fileperms($directory) & 0077) || str_starts_with($directory . '/', '/var/www/cloud-core-panel/')) {
        throw new RuntimeException('Private revision storage is unavailable.');
    }
    $backup = $directory . '/' . $site['id'] . '.json';
    hosting_regular_file($index, 524288);
    $handle = @fopen($index, 'rb');
    if (!$handle) throw new RuntimeException('Could not read the published index.html.');
    try {
        if (!flock($handle, ($action === 'hosting.live' ? LOCK_SH : LOCK_EX) | LOCK_NB)) {
            throw new RuntimeException('Another publication is in progress. Refresh the preview.');
        }
        $check = hosting_regular_file($index, 524288);
        $opened = fstat($handle);
        if (!$opened || $opened['ino'] !== $check['ino'] || $opened['dev'] !== $check['dev']) {
            throw new RuntimeException('The live file changed. Refresh the preview.');
        }
        $html = stream_get_contents($handle, 524289);
        if ($html === false || strlen($html) !== $check['size']) {
            throw new RuntimeException('Could not read the current page.');
        }
        $live = hosting_revision($html);
        $previous = null;
        if (file_exists($backup) || is_link($backup)) {
            hosting_regular_file($backup, 4194304);
            $saved = json_decode((string)file_get_contents($backup, false, null, 0, 4194305), true);
            if (($saved['domain'] ?? null) === $domain && ($saved['expected'] ?? null) === $live['version']
                && is_string($saved['html'] ?? null)) {
                $previous = hosting_revision($saved['html']);
            }
        }
        if ($action === 'hosting.live') return ['live' => $live, 'previous' => $previous];
        $source = $action === 'hosting.rollback' ? $previous :
            files_api('files.read', ['path' => 'sites/' . $domain . '/index.html']);
        if (!$source || ($data['version'] ?? null) !== $source['version'] ||
            ($data['liveVersion'] ?? null) !== $live['version']) {
            throw new RuntimeException('The draft or live page changed. Review the latest versions before publishing.');
        }
        if ($source['version'] === $live['version']) {
            throw new RuntimeException('This version is already published.');
        }
        if (trim($source['content']) === '' || preg_match('/<\?(?:php\b|=)/i', $source['content'])) {
            throw new RuntimeException('Only nonempty static HTML pages can be published.');
        }
        $newBackup = json_encode(['domain' => $domain, 'expected' => $source['version'], 'html' => $html],
            JSON_THROW_ON_ERROR | JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
        hosting_atomic_write($backup, $newBackup, 0600);
        hosting_atomic_write($index, $source['content'], 0644);
        audit($action, $domain . ' / index.html');
        return ['version' => $source['version']];
    } finally {
        fclose($handle);
    }
}

function hosting_database(string $action, array $data): array
{
    $item = hosting_item(hosting_number($data, 'id'));
    if ($item['kind'] === 'mysql_databases') {
        return ccp_mysql_tables(ccp_mysql_connect(),$item,$action,$data);
    }
    if ($item['kind'] !== 'databases') throw new RuntimeException('Database unavailable.');
    $db = hosting_open_db($item);
    if ($action === 'hosting.download') {
        $path = hosting_db_path($item['db_token']);
        // Hold a shared lock while reading the standalone SQLite file.
        $db->beginTransaction();
        try {
            $db->query('SELECT count(*) FROM sqlite_master')->fetchColumn();
            if ($db->query('PRAGMA journal_mode')->fetchColumn() === 'wal') {
                throw new RuntimeException('This database uses WAL mode. Use SQLite backup tools on the server.');
            }
            $bytes = file_get_contents($path, false, null, 0, 8388609);
            if ($bytes === false || strlen($bytes) > 8388608) {
                throw new RuntimeException('Use a server backup for databases larger than 8 MB.');
            }
        } finally {
            $db->rollBack();
        }
        audit('hosting.download', $item['name']);
        return ['name' => $item['name'] . '.sqlite', 'base64' => base64_encode($bytes)];
    }
    if ($action === 'hosting.table') {
        $table = strtolower(hosting_string($data, 'table', 63));
        $validIdentifier = static fn(string $v): bool =>
            preg_match('/^[a-z][a-z0-9_]{0,62}$/D', $v) && !str_starts_with($v, 'sqlite_');
        if (!$validIdentifier($table)) {
            throw new RuntimeException('Enter a table name using letters, digits and underscores. Start with a letter.');
        }
        $columns = $data['columns'] ?? null;
        if (!is_array($columns) || !count($columns) || count($columns) > 20) {
            throw new RuntimeException('Provide 1–20 columns.');
        }
        $definitions = ['id' => '"id" INTEGER PRIMARY KEY'];
        foreach ($columns as $column) {
            if (!is_array($column)) {
                throw new RuntimeException('Invalid column.');
            }
            $name = strtolower(hosting_string($column, 'name', 63));
            $type = hosting_string($column, 'type');
            if (!$validIdentifier($name) || isset($definitions[$name]) ||
                !in_array($type, ['TEXT', 'INTEGER', 'REAL', 'BLOB', 'NUMERIC'], true)) {
                throw new RuntimeException('Use unique column names and valid types. The id column is added automatically.');
            }
            $definitions[$name] = '"' . $name . '" ' . $type;
        }
        if ($db->query('SELECT 1 FROM sqlite_master WHERE lower(name)=' . $db->quote($table))->fetchColumn()) {
            throw new RuntimeException('That table already exists.');
        }
        $db->exec('CREATE TABLE "' . $table . '" (' . implode(', ', $definitions) . ')');
        audit('hosting.table', $item['name'] . ' / ' . $table);
    }
    $tables = $db->query("SELECT name FROM sqlite_master WHERE type='table' AND name NOT GLOB 'sqlite_*' ORDER BY name")->fetchAll(PDO::FETCH_COLUMN);
    $columns = $db->prepare('SELECT name, type, pk FROM pragma_table_info(?) ORDER BY cid');
    $result = [];
    foreach ($tables as $table) {
        $columns->execute([$table]);
        $result[] = ['name' => $table, 'columns' => $columns->fetchAll(PDO::FETCH_ASSOC)];
    }
    return ['tables' => $result];
}

function hosting_dns_fields(array $data, string $zone): array
{
    $owner = strtolower(hosting_string($data, 'owner'));
    $type = strtoupper(hosting_string($data, 'type'));
    $value = hosting_string($data, 'value', 2048);
    $ttl = hosting_number($data, 'ttl', 0, 2147483647);
    $priority = $type === 'MX' ? hosting_number($data, 'priority', 0, 65535) : 0;
    if ($owner !== '@') {
        if (strlen($owner . '.' . $zone) > 253 || $owner === $zone || str_ends_with($owner, '.' . $zone)) {
            throw new RuntimeException('Enter a relative record name, or @ for the zone root.');
        }
        foreach (explode('.', $owner) as $n => $part) {
            if ($n === 0 && $part === '*') {
                continue;
            }
            if (!preg_match('/^[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?$/D', $part)) {
                throw new RuntimeException('Use a relative record name such as www, _dmarc, * or @.');
            }
        }
    }
    if ($type === 'A' || $type === 'AAAA') {
        if (!filter_var($value, FILTER_VALIDATE_IP, $type === 'A' ? FILTER_FLAG_IPV4 : FILTER_FLAG_IPV6)) {
            throw new RuntimeException($type === 'A' ? 'Enter a valid IPv4 address.' : 'Enter a valid IPv6 address.');
        }
        $value = inet_ntop(inet_pton($value));
    } elseif (in_array($type, ['CNAME', 'MX', 'NS'], true)) {
        $value = hosting_domain($value);
        if ($type === 'CNAME' && ($owner === '@' || $value === $owner . '.' . $zone)) {
            throw new RuntimeException('A CNAME cannot replace the zone root or point to itself.');
        }
    } elseif ($type !== 'TXT' || $value === '' || !preg_match('/^[\x20-\x7e]+$/D', $value)) {
        throw new RuntimeException('Choose a supported record type and provide a printable ASCII value.');
    }
    return [$owner, $type, $value, $ttl, $priority];
}

function hosting_dns_export(array $site, array $records): array
{
    $primary = null;
    $lines = [];
    foreach ($records as $record) {
        if ($record['type'] === 'NS' && $record['owner'] === '@') {
            $primary ??= $record['value'];
        }
        $value = $record['value'];
        if ($record['type'] === 'TXT') {
            $chunks = array_map(static fn($s) => '"' . addcslashes($s, "\\\"") . '"', str_split($value, 255));
            $value = implode(' ', $chunks);
        } elseif (in_array($record['type'], ['MX', 'NS', 'CNAME'], true)) {
            $value = ($record['type'] === 'MX' ? $record['priority'] . ' ' : '') . $value . '.';
        }
        $lines[] = implode("\t", [$record['owner'], $record['ttl'], 'IN', $record['type'], $value]);
    }
    if (!$primary) {
        throw new RuntimeException('Add an NS record at @ for the primary nameserver before exporting.');
    }
    $zone = $site['name'];
    if (strlen('hostmaster.' . $zone) > 253) {
        throw new RuntimeException('The DNS zone is too long to generate a hostmaster contact.');
    }
    $header = '$ORIGIN ' . $zone . ".\n" . '$TTL 3600' . "\n" .
        "@ 3600 IN SOA $primary. hostmaster.$zone. (" . $site['serial'] . " 3600 900 1209600 300)\n";
    return ['name' => $zone . '.zone', 'text' => $header . implode("\n", $lines) . "\n"];
}

function hosting_dns(string $action, array $data, ?array $partner=null): array
{
    $siteId = hosting_number($data, 'id');
    $site = hosting_item($siteId, 'websites');
    $db = hosting_db();
    $mutating = in_array($action, ['hosting.saveRecord', 'hosting.deleteRecord'], true);
    if ($mutating) {
        $id = isset($data['recordId']) ? hosting_number($data, 'recordId') : 0;
        $db->beginTransaction();
        try {
            // Acquire the write lock before checking for conflicts in this zone.
            hosting_query('UPDATE hosting_items SET serial=max(serial+1,CAST(? AS INTEGER)) WHERE id=?', [time(), $siteId]);
            if ($partner) {
                if (!reseller_session()) throw new RuntimeException('Sign in again.');
                reseller_draft($siteId,(int)$partner['id']);
                if (!$id && (int)hosting_query('SELECT count(*) FROM hosting_records WHERE site_id=?',[$siteId])->fetchColumn()>=100) {
                    throw new RuntimeException('The reseller limit is 100 DNS records per website.');
                }
            }
            if ($id && !hosting_query('SELECT 1 FROM hosting_records WHERE site_id=? AND id=?', [$siteId, $id])->fetchColumn()) {
                throw new RuntimeException('This record is unavailable. Refresh the zone.');
            }
            if ($action === 'hosting.deleteRecord') {
                if (!$id) {
                    throw new RuntimeException('Select an existing record.');
                }
                hosting_query('DELETE FROM hosting_records WHERE site_id=? AND id=?', [$siteId, $id]);
            } else {
                [$owner, $type, $value, $ttl, $priority] = hosting_dns_fields($data, $site['name']);
                $others = hosting_query('SELECT * FROM hosting_records WHERE site_id=? AND owner=? AND id<>?', [$siteId, $owner, $id]);
                foreach ($others as $row) {
                    if ($type === 'CNAME' || $row['type'] === 'CNAME') {
                        throw new RuntimeException('A CNAME cannot share its name with another record.');
                    }
                    if ($row['type'] === $type && $row['value'] === $value && (int)$row['priority'] === $priority) {
                        throw new RuntimeException('This record already exists.');
                    }
                    if ($row['type'] === $type && (int)$row['ttl'] !== $ttl) {
                        throw new RuntimeException('Records with the same name and type must have the same TTL.');
                    }
                }
                if ($id) {
                    hosting_query('UPDATE hosting_records SET owner=?,type=?,value=?,ttl=?,priority=? WHERE site_id=? AND id=?',
                        [$owner, $type, $value, $ttl, $priority, $siteId, $id]);
                } else {
                    hosting_query('INSERT INTO hosting_records(owner,type,value,ttl,priority,site_id) VALUES(?,?,?,?,?,?)',
                        [$owner, $type, $value, $ttl, $priority, $siteId]);
                    $id = (int)$db->lastInsertId();
                }
            }
            $db->commit();
        } catch (Throwable $e) {
            if ($db->inTransaction()) {
                $db->rollBack();
            }
            throw $e;
        }
        audit($action, ($partner?$partner['username'].' / ':'') . $site['name'] . ' / #' . $id);
    }
    $db->beginTransaction();
    try {
        $site = hosting_item($siteId, 'websites');
        $rows = hosting_query('SELECT * FROM hosting_records WHERE site_id=? ORDER BY owner,type,priority,id', [$siteId])->fetchAll(PDO::FETCH_ASSOC);
    } finally {
        $db->rollBack();
    }
    if ($action === 'hosting.export') {
        return hosting_dns_export($site, $rows);
    }
    return ['records' => $rows, 'serial' => (int)$site['serial']];
}

function hosting_api(string $action, array $data): array
{
    return match ($action) {
        'hosting.list' => hosting_list(hosting_string($data, 'section')),
        'hosting.create' => hosting_create($data),
        'hosting.edit', 'hosting.archive', 'hosting.restore' => hosting_update($action, $data),
        'hosting.site' => hosting_nginx($data),
        'hosting.live', 'hosting.publish', 'hosting.rollback' => hosting_publication($action, $data),
        'hosting.database', 'hosting.table', 'hosting.download' => hosting_database($action, $data),
        'hosting.records', 'hosting.saveRecord', 'hosting.deleteRecord', 'hosting.export' => hosting_dns($action, $data),
        default => throw new RuntimeException('Unknown hosting operation.'),
    };
}
