<?php
declare(strict_types=1);

require_once __DIR__ . '/hosting.php';
require_once __DIR__ . '/files.php';
require_once __DIR__ . '/auto_ssl.php';

// Project, version and expiration describe a private draft. They do not change a server.
const SITE_RUNTIMES = ['Static', '8.6', '8.5', '8.4', '8.3', '8.2', '8.1'];
const SITE_OPTIONS = ['project' => 'php', 'runtime' => 'Static', 'category' => 'Default', 'expires' => ''];

function sites_schema(): void
{
    static $ready = false;
    if ($ready) return;
    hosting_db()->exec(<<<'SQL'
        CREATE TABLE IF NOT EXISTS site_options (
            site_id INTEGER PRIMARY KEY REFERENCES hosting_items(id) ON DELETE CASCADE,
            project TEXT NOT NULL, runtime TEXT NOT NULL, category TEXT NOT NULL, expires TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS site_backups (
            id INTEGER PRIMARY KEY AUTOINCREMENT, site_id INTEGER NOT NULL REFERENCES hosting_items(id),
            token TEXT UNIQUE NOT NULL, digest TEXT NOT NULL, created INTEGER NOT NULL,
            bytes INTEGER NOT NULL, files INTEGER NOT NULL, automatic INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS site_backups_by_site ON site_backups(site_id,id);
        SQL);
    $ready = true;
}

function sites_id(array $data, string $key = 'id'): int
{
    if (!is_string($data[$key] ?? null) && !is_int($data[$key] ?? null)) {
        throw new RuntimeException('Select a valid item.');
    }
    return hosting_number($data, $key);
}

function sites_options(array $data): array
{
    $data += SITE_OPTIONS;
    $project = hosting_string($data, 'project', 10);
    $runtime = hosting_string($data, 'runtime', 12);
    $category = hosting_string($data, 'category', 80);
    $expires = hosting_string($data, 'expires', 10);
    if (!in_array($project, ['php', 'node', 'proxy', 'go', 'python'], true)) {
        throw new RuntimeException('Select a supported project type.');
    }
    if ($project !== 'php') $runtime = 'Static';
    if (!in_array($runtime, SITE_RUNTIMES, true)) throw new RuntimeException('Choose a listed PHP version or Static.');
    if ($category === '') $category = 'Default';
    if ($expires !== '' && (!preg_match('/^(\d{4})-(\d{2})-(\d{2})$/D', $expires, $parts)
        || !checkdate((int)$parts[2], (int)$parts[3], (int)$parts[1]))) {
        throw new RuntimeException('Use a valid date in YYYY-MM-DD format.');
    }
    return compact('project', 'runtime', 'category', 'expires');
}

function sites_defaults(?array $changes = null): array
{
    $defaults = json_decode(pref('sites.defaults', '{}'), true, 8, JSON_THROW_ON_ERROR) + [
        'runtime' => 'Static', 'category' => 'Default', 'starter' => true,
        'template' => <<<'HTML'
            <!doctype html>
            <html lang="en">
            <meta charset="utf-8">
            <meta name="viewport" content="width=device-width, initial-scale=1">
            <title>{{domain}}</title>
            <main><h1>{{domain}}</h1><p>This site is under construction.</p></main>
            </html>
            HTML,
    ];
    if ($changes === null) return $defaults;
    $defaults = array_intersect_key($changes, $defaults) + $defaults;
    $options = sites_options($defaults);
    $defaults['runtime'] = $options['runtime'];
    $defaults['category'] = $options['category'];
    if (!is_bool($defaults['starter']) || !is_string($defaults['template'])
        || strlen($defaults['template']) > 65536 || str_contains($defaults['template'], "\0")) {
        throw new RuntimeException('Use a valid starter setting and a text template up to 64 KiB.');
    }
    save_pref('sites.defaults', json_encode($defaults, JSON_THROW_ON_ERROR));
    audit('sites.defaults', 'Updated website creation defaults');
    return $defaults;
}

function sites_inventory(): array
{
    $result = hosting_list('websites');
    $defaults = sites_defaults();
    $categories = ['Default', $defaults['category']];
    $options = sql('SELECT * FROM site_options')->fetchAll(PDO::FETCH_UNIQUE);
    $counts = sql('SELECT site_id,COUNT(*) FROM site_backups GROUP BY site_id')->fetchAll(PDO::FETCH_KEY_PAIR);
    foreach ($result['items'] as &$site) {
        $site += $options[$site['id']] ?? SITE_OPTIONS;
        $site['backups'] = (int)($counts[$site['id']] ?? 0);
        $site['path'] = 'sites/' . $site['name'];
        $categories[] = $site['category'];
    }
    unset($site);
    return $result + ['autoSSL'=>auto_ssl_settings(), 'defaults' => $defaults, 'runtimes' => SITE_RUNTIMES, 'categories' => array_values(array_unique($categories))];
}

function sites_write_options(int $id, array $options): void
{
    sql('INSERT INTO site_options(site_id,project,runtime,category,expires) VALUES(?,?,?,?,?)
         ON CONFLICT(site_id) DO UPDATE SET project=excluded.project,runtime=excluded.runtime,
         category=excluded.category,expires=excluded.expires',
        [$id, $options['project'], $options['runtime'], $options['category'], $options['expires']]);
}

function sites_create(array $data): array
{
    $domains = $data['domains'] ?? null;
    if (!is_array($domains) || !array_is_list($domains) || !$domains || count($domains) > 50) {
        throw new RuntimeException('Enter between 1 and 50 domains.');
    }
    $defaults = sites_defaults();
    $options = sites_options($data + $defaults);
    $label = hosting_string($data, 'label', 180);
    $starter = ($data + $defaults)['starter'];
    if (!is_bool($starter)) throw new RuntimeException('Invalid starter setting.');
    $auto = auto_ssl_options($data);
    $items = $errors = [];
    $db = hosting_db();
    foreach ($domains as $index => $raw) {
        $reference = 'Domain ' . ($index + 1);
        try {
            $name = hosting_domain(hosting_string(['name' => $raw], 'name'));
            if (strlen($name) > 180) throw new RuntimeException('Use a domain up to 180 characters.');
            $reference = $name;
            // Commit each domain separately so one duplicate cannot discard valid drafts.
            $db->beginTransaction();
            $created = sql("INSERT INTO hosting_items(kind,name,label) VALUES('websites',?,?)
                            ON CONFLICT(kind,name) DO NOTHING", [$name, $label]);
            if (!$created->rowCount()) throw new RuntimeException('Already registered. Check archived websites too.');
            $id = (int)$db->lastInsertId();
            sites_write_options($id, $options);
            if ($auto) auto_ssl_enqueue($id, $name, $auto, true);
            files_ensure_dir('sites/' . $name);
            audit('hosting.create', 'websites / ' . $name);
            $db->commit();
            $items[] = compact('id', 'name');
        } catch (Throwable $error) {
            if ($db->inTransaction()) $db->rollBack();
            $errors[] = $reference . ' — ' . (get_class($error) === RuntimeException::class
                ? $error->getMessage() : 'Could not create this website.');
            continue;
        }
        if ($starter) {
            try {
                files_api('files.create', ['path' => 'sites/' . $name, 'name' => 'index.html',
                    'content' => str_replace('{{domain}}', $name, $defaults['template'])]);
            } catch (RuntimeException) {
                $errors[] = $name . ' — Created without a new index.html. Check the draft in Files.';
            }
        }
    }
    if (!$items) throw new RuntimeException(implode("\n", $errors));
    return compact('items', 'errors') + ['autoQueued'=>$auto ? count($items) : 0];
}

function sites_edit(array $site, array $data): array
{
    $id = (int)$site['id'];
    $db = hosting_db();
    $db->beginTransaction();
    try {
        $stored = sql('SELECT * FROM site_options WHERE site_id=?', [$id])->fetch() ?: SITE_OPTIONS;
        $options = sites_options($data + $stored);
        $label = hosting_string($data + $site, 'label', 180);
        if (!sql("UPDATE hosting_items SET label=? WHERE id=? AND kind='websites' AND archived=0", [$label, $id])->rowCount()) {
            throw new RuntimeException('Website unavailable. Refresh the list.');
        }
        sites_write_options($id, $options);
        audit('sites.edit', 'websites / ' . $site['name']);
        $db->commit();
    } catch (Throwable $error) {
        $db->rollBack();
        throw $error;
    }
    return compact('id');
}

function sites_logs(string $domain): array
{
    $items = [];
    $pattern = '~(?<![a-z0-9.-])' . preg_quote($domain, '~') . '(?![a-z0-9.-])~i';
    foreach (sql('SELECT ts,event,detail FROM audit WHERE instr(detail,?)>0 ORDER BY id DESC LIMIT 3000', [$domain]) as $row) {
        $belongs = match (true) {
            str_starts_with($row['event'], 'files.') => $row['detail'] === 'sites/' . $domain
                || str_starts_with($row['detail'], 'sites/' . $domain . '/'),
            $row['event'] === 'Git commit' => str_starts_with($row['detail'], $domain . ' '),
            default => preg_match('/^(?:sites|hosting|nginx|ssl|dns)\./', $row['event']) && preg_match($pattern, $row['detail']),
        };
        if ($belongs) {
            $items[] = $row;
            if (count($items) === 100) break;
        }
    }
    return compact('items');
}

// Only server-generated ZIPs are accepted. Every operation is scoped to one hosting item.
final class SiteDraftBackups
{
    private const MAX_BYTES = 16 * 1024 * 1024;
    private const MAX_ARCHIVE = 18 * 1024 * 1024;
    private const MAX_ENTRIES = 1000;
    private string $storage;
    private string $draft;

    public function __construct(private readonly array $site)
    {
        $name = $site['name'];
        if (hosting_domain($name) !== $name || strlen($name) > 180) throw new RuntimeException('Invalid site folder.');
        $this->storage = panel_storage() . DIRECTORY_SEPARATOR . 'site-backups';
        $this->draft = panel_files_root() . DIRECTORY_SEPARATOR . 'sites' . DIRECTORY_SEPARATOR . $name;
    }

    // Resolve each parent before looking inside it, including on Windows hosts with junctions.
    private static function inspect(string $path, ?bool $folder = null): array
    {
        clearstatcache(true, $path);
        $stat = @lstat($path);
        $real = realpath($path);
        $type = $stat ? $stat['mode'] & 0170000 : 0;
        $directory = $type === 0040000;
        if (!$real || is_link($path) || (PANEL_WIN ? strcasecmp($real, $path) !== 0 : $real !== $path)
            || (!$directory && ($type !== 0100000 || $stat['nlink'] !== 1))
            || ($folder !== null && $directory !== $folder)) {
            throw new RuntimeException('A file or folder is unavailable. Links and special files are unsupported.');
        }
        return ['folder' => $directory, 'size' => $stat['size']];
    }

    private function member(string $path): string
    {
        $relative = 'sites/' . $this->site['name'] . '/' . $path;
        if (strlen($relative) > 1500 || substr_count($relative, '/') > 31) {
            throw new RuntimeException('A path exceeds the workspace depth or length limit.');
        }
        foreach (explode('/', $path) as $name) {
            if ($name === '' || strlen($name) > 180 || !preg_match('//u', $name)
                || preg_match('/[\x00-\x1f\x7f\\\\\/:*?"<>|\x{202A}-\x{202E}\x{2066}-\x{2069}]/u', $name)
                || trim($name) !== $name || str_ends_with($name, '.') || strcasecmp($name, '.panel-data') === 0
                || preg_match('/^(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9¹²³]) *(?:\.|$)/iu', $name)) {
                throw new RuntimeException('The draft contains an unsupported file name.');
            }
        }
        return str_replace('/', DIRECTORY_SEPARATOR, $path);
    }

    private function describe(array $row): array
    {
        return [
            'id' => (int)$row['id'],
            'name' => $this->site['name'] . '-' . gmdate('Ymd-His', (int)$row['created']) . '-' . $row['id'] . '.zip',
            'created' => (int)$row['created'], 'bytes' => (int)$row['bytes'],
            'files' => (int)$row['files'], 'automatic' => (bool)$row['automatic'],
        ];
    }

    private function archivePath(string $token): string
    {
        if (!preg_match('/^[a-f0-9]{32}$/D', $token)) throw new RuntimeException('Invalid backup identifier.');
        return $this->storage . DIRECTORY_SEPARATOR . $token . '.zip';
    }

    private function capture(ZipArchive $zip, string $folder, string $prefix, array &$stats): void
    {
        $names = @scandir($folder, SCANDIR_SORT_NONE);
        if ($names === false) throw new RuntimeException('Cannot read a draft folder.');
        foreach ($names as $name) {
            if ($name === '.' || $name === '..') continue;
            $member = $prefix . $name;
            $this->member($member);
            $path = $folder . DIRECTORY_SEPARATOR . $name;
            $info = self::inspect($path);
            if (++$stats['entries'] > self::MAX_ENTRIES) throw new RuntimeException('A draft may have up to 1,000 entries.');
            if ($info['folder']) {
                if (!$zip->addEmptyDir('site/' . $member)) throw new RuntimeException('Could not archive a draft folder.');
                $this->capture($zip, $path, $member . '/', $stats);
            } else {
                $stats['bytes'] += $info['size'];
                ++$stats['files'];
                if ($info['size'] > 8 * 1024 * 1024 || $stats['bytes'] > self::MAX_BYTES) {
                    throw new RuntimeException('A site backup supports 8 MiB per file and 16 MiB in total.');
                }
                if (!$zip->addFile($path, 'site/' . $member)) throw new RuntimeException('Could not archive a draft file.');
            }
        }
    }

    private function snapshot(bool $automatic): array
    {
        self::inspect($this->draft, true);
        $token = bin2hex(random_bytes(16));
        $path = $this->archivePath($token);
        $zip = new ZipArchive();
        if ($zip->open($path, ZipArchive::CREATE | ZipArchive::EXCL) !== true) {
            throw new RuntimeException('Cannot start a site backup.');
        }
        try {
            $stats = ['entries' => 0, 'files' => 0, 'bytes' => 0];
            if (!$zip->addEmptyDir('site')) throw new RuntimeException('Cannot create the archive root.');
            $this->capture($zip, $this->draft, '', $stats);
            if (!@$zip->close()) throw new RuntimeException('Could not finish writing this backup.');
            if ($zip->open($path, ZipArchive::RDONLY | ZipArchive::CHECKCONS) !== true
                || $zip->numFiles !== $stats['entries'] + 1 || $zip->getNameIndex(0) !== 'site/' || !$zip->close()) {
                throw new RuntimeException('The generated archive failed its consistency check.');
            }
            $bytes = self::inspect($path, false)['size'];
            $digest = hash_file('sha256', $path);
            if (!$digest || $bytes > self::MAX_ARCHIVE) throw new RuntimeException('Cannot verify this backup within the size limit.');
            $created = time();
            $files = $stats['files'];
            sql('INSERT INTO site_backups(site_id,token,digest,created,bytes,files,automatic) VALUES(?,?,?,?,?,?,?)',
                [$this->site['id'], $token, $digest, $created, $bytes, $files, (int)$automatic]);
        } catch (Throwable $error) {
            unset($zip);
            @unlink($path);
            throw $error;
        }
        $id = (int)panel_db()->lastInsertId();
        audit($automatic ? 'sites.rollbackBackup' : 'sites.backup', $this->site['name'] . ' / #' . $id);
        return $this->describe(compact('id', 'created', 'bytes', 'files', 'automatic'));
    }

    private function unpack(string $path, string $stage): void
    {
        $zip = new ZipArchive();
        if ($zip->open($path, ZipArchive::RDONLY | ZipArchive::CHECKCONS) !== true) {
            throw new RuntimeException('Cannot read this archive.');
        }
        try {
            if ($zip->numFiles > self::MAX_ENTRIES + 1 || $zip->getNameIndex(0) !== 'site/') {
                throw new RuntimeException('Invalid site archive.');
            }
            $bytes = 0;
            for ($i = 1; $i < $zip->numFiles; ++$i) {
                $entry = $zip->statIndex($i);
                if (!$entry || !str_starts_with($entry['name'], 'site/')) throw new RuntimeException('Invalid archive member.');
                $folder = str_ends_with($entry['name'], '/');
                $relative = substr($entry['name'], 5, $folder ? -1 : null);
                $target = $stage . DIRECTORY_SEPARATOR . $this->member($relative);
                self::inspect(dirname($target), true);
                if ($folder) {
                    if (!@mkdir($target, 0700)) throw new RuntimeException('Cannot stage a draft folder.');
                    continue;
                }
                $bytes += $entry['size'];
                if ($entry['size'] < 0 || $entry['size'] > 8 * 1024 * 1024 || $bytes > self::MAX_BYTES) {
                    throw new RuntimeException('The site archive exceeds the restore limit.');
                }
                $content = $zip->getFromIndex($i, $entry['size'] + 1);
                if ($content === false || strlen($content) !== $entry['size'] || !($stream = @fopen($target, 'xb'))) {
                    throw new RuntimeException('Invalid or duplicate file in the archive.');
                }
                try {
                    if (fwrite($stream, $content) !== $entry['size'] || !fflush($stream)) {
                        throw new RuntimeException('Cannot stage the entire draft.');
                    }
                } finally {
                    fclose($stream);
                }
            }
        } finally {
            $zip->close();
        }
    }

    private function clearFolder(string $root): void
    {
        self::inspect($root, true);
        foreach (new FilesystemIterator($root, FilesystemIterator::SKIP_DOTS) as $entry) {
            $path = $entry->getPathname();
            if (self::inspect($path)['folder']) $this->clearFolder($path);
            else @unlink($path);
        }
        @rmdir($root);
    }

    // Called only on private staging directories or a fully backed-up draft moved out of the workspace.
    private function cleanup(string $root): void
    {
        if (dirname($root) !== $this->storage || !preg_match('/^\.(stage|old)-[a-f0-9]{32}$/D', basename($root))) {
            throw new RuntimeException('Unknown staging directory.');
        }
        $this->clearFolder($root);
    }

    private function restore(string $path, int $id): array
    {
        $suffix = bin2hex(random_bytes(16));
        $stage = $this->storage . DIRECTORY_SEPARATOR . '.stage-' . $suffix;
        $old = $this->storage . DIRECTORY_SEPARATOR . '.old-' . $suffix;
        if (!@mkdir($stage, 0700)) throw new RuntimeException('Cannot stage the website restore.');
        $previous = null;
        try {
            $this->unpack($path, $stage);
            if (@lstat($this->draft) !== false || is_link($this->draft)) {
                $previous = $this->snapshot(true);
                if (!@rename($this->draft, $old)) throw new RuntimeException('Cannot move the current draft. Close open files first.');
            }
            if (!@rename($stage, $this->draft)) {
                if ($previous && !@rename($old, $this->draft)) {
                    throw new RuntimeException('The swap failed. Recover the previous draft from automatic backup #' . $previous['id'] . '.');
                }
                throw new RuntimeException('Could not switch drafts. The previous draft is unchanged.');
            }
        } finally {
            if (is_dir($stage)) $this->cleanup($stage);
        }
        audit('sites.restore', $this->site['name'] . ' / #' . $id);
        if ($previous) $this->cleanup($old);
        return compact('id', 'previous');
    }

    private function locked(string $action, array $data): array
    {
        if (!is_dir($this->storage) && !@mkdir($this->storage, 0700) && !is_dir($this->storage)) {
            throw new RuntimeException('Site backup storage is unavailable.');
        }
        self::inspect($this->storage, true);
        if (in_array($action, ['sites.backup', 'sites.restore'], true)) {
            if (!class_exists(ZipArchive::class)) throw new RuntimeException('Enable the PHP ZIP extension for site backups.');
            self::inspect(dirname($this->draft), true);
            if ($action === 'sites.backup') return $this->snapshot(false);
        }
        $id = sites_id($data, 'backupId');
        $row = sql('SELECT * FROM site_backups WHERE id=? AND site_id=?', [$id, $this->site['id']])->fetch();
        if (!$row) throw new RuntimeException('No matching site backup found.');
        $path = $this->archivePath($row['token']);
        if ($action === 'sites.deleteBackup') {
            if (@lstat($path) !== false || is_link($path)) {
                self::inspect($path, false);
                if (!@unlink($path)) throw new RuntimeException('Cannot remove this archive.');
            }
            sql('DELETE FROM site_backups WHERE id=? AND site_id=?', [$id, $this->site['id']]);
            audit($action, $this->site['name'] . ' / #' . $id);
            return compact('id');
        }
        $bytes = self::inspect($path, false)['size'];
        if ($bytes > self::MAX_ARCHIVE || $bytes !== (int)$row['bytes'] || hash_file('sha256', $path) !== $row['digest']) {
            throw new RuntimeException('Backup verification failed. The file has changed.');
        }
        if ($action === 'sites.restore') return $this->restore($path, $id);
        $content = @file_get_contents($path);
        if ($content === false || strlen($content) !== $bytes) throw new RuntimeException('Could not read the site backup.');
        audit($action, $this->site['name'] . ' / #' . $id);
        return ['name' => $this->describe($row)['name'], 'base64' => base64_encode($content)];
    }

    public function run(string $action, array $data): array
    {
        if ($action === 'sites.backups') {
            $rows = sql('SELECT * FROM site_backups WHERE site_id=? ORDER BY id DESC', [$this->site['id']])->fetchAll();
            return ['items' => array_map([$this, 'describe'], $rows), 'available' => class_exists(ZipArchive::class)];
        }
        if (!in_array($action, ['sites.backup', 'sites.download', 'sites.restore', 'sites.deleteBackup'], true)) {
            throw new RuntimeException('Unknown website action.');
        }
        if (in_array($action, ['sites.restore', 'sites.deleteBackup'], true) && ($data['confirm'] ?? null) !== true) {
            throw new RuntimeException('Confirm this operation first.');
        }
        if ($action === 'sites.restore') files_ensure_dir('sites');
        // The File Manager constructor validates both the workspace and the internal lock directory.
        new PanelFiles();
        $file = panel_files_root() . DIRECTORY_SEPARATOR . '.panel-data' . DIRECTORY_SEPARATOR . 'workspace.lock';
        if (@lstat($file) !== false || is_link($file)) self::inspect($file, false);
        $lock = @fopen($file, 'c+b');
        if (!$lock) throw new RuntimeException('Cannot lock the workspace.');
        try {
            if (!flock($lock, LOCK_EX | LOCK_NB)) throw new RuntimeException('Workspace is busy. Please retry.');
            return $this->locked($action, $data);
        } finally {
            flock($lock, LOCK_UN);
            fclose($lock);
        }
    }
}

function sites_manager_api(string $action, array $data): array
{
    sites_schema();
    if ($action === 'sites.list') return sites_inventory();
    if ($action === 'sites.defaults') return sites_defaults($data);
    if ($action === 'sites.create') return sites_create($data);
    $includeArchived = in_array($action, ['sites.logs', 'sites.backups', 'sites.download', 'sites.deleteBackup'], true);
    $site = hosting_item(sites_id($data), 'websites', $includeArchived);
    if ($action === 'sites.edit') return sites_edit($site, $data);
    if ($action === 'sites.logs') return sites_logs($site['name']);
    return (new SiteDraftBackups($site))->run($action, $data);
}
