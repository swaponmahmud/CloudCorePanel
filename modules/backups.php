<?php
declare(strict_types=1);

/** Private, bounded snapshots. This module never extracts or executes archive contents. */
final class PanelBackups
{
    private const MAX_BYTES = 96 * 1024 * 1024;
    private const MAX_ENTRIES = 2000;
    private const MAX_MANUAL = 5;
    private const MAX_DAILY = 7;
    private const NAME = '/^ccp-[0-9]{8}-[0-9]{6}-(manual|daily)-[a-f0-9]{16}\.zip$/D';
    private const TIME = '/^(?:[01][0-9]|2[0-3]):[0-5][0-9]$/D';
    private string $dir;
    private int $bytes = 0;
    private int $entries = 0;
    private int $files = 0;
    private int $databases = 0;
    private array $staged = [];

    public function __construct()
    {
        $this->dir = panel_storage() . DIRECTORY_SEPARATOR . 'backups';
        self::directory($this->dir);
    }

    private static function inspect(string $path, bool $folder = false): array
    {
        clearstatcache(true, $path);
        $stat = @lstat($path);
        $resolved = realpath($path);
        if (!$stat || !$resolved || is_link($path)
            || (PANEL_WIN ? strcasecmp($resolved, $path) !== 0 : $resolved !== $path)
            || ($stat['mode'] & 0170000) !== ($folder ? 0040000 : 0100000)
            || (!$folder && $stat['nlink'] > 1)) {
            throw new RuntimeException('Backup stopped. Check for links, missing files or special files.');
        }
        return $stat;
    }

    private static function directory(string $path): void
    {
        if (!file_exists($path) && !is_link($path)) @mkdir($path, 0700);
        self::inspect($path, true);
    }

    private static function lock(string $path)
    {
        if (file_exists($path) || is_link($path)) self::inspect($path);
        $lock = @fopen($path, 'c+b');
        if (!$lock || !flock($lock, LOCK_EX | LOCK_NB)) {
            if ($lock) fclose($lock);
            throw new RuntimeException('The workspace or backup store is busy. Try again shortly.');
        }
        return $lock;
    }

    private function snapshots(): array
    {
        $rows = [];
        foreach (new DirectoryIterator($this->dir) as $item) {
            $name = $item->getFilename();
            if (!preg_match(self::NAME, $name, $match)) continue;
            $stat = self::inspect($item->getPathname());
            $rows[] = ['name' => $name, 'mode' => $match[1], 'size' => $stat['size'], 'created' => $stat['mtime']];
        }
        usort($rows, static fn($a, $b) => $b['created'] <=> $a['created']);
        return $rows;
    }

    private static function schedule(): array
    {
        return [
            'enabled' => pref('backup.enabled') === '1',
            'time' => pref('backup.time', '02:00'),
            'timezone' => pref('tz', 'Asia/Dhaka'),
            'checked' => (int)pref('backup.checked', '0'),
            'lastDaily' => pref('backup.lastDaily'),
        ];
    }

    private function overview(): array
    {
        $list = $this->snapshots();
        return [
            'items' => $list, 'schedule' => self::schedule(), 'available' => class_exists(ZipArchive::class),
            'manualLimit' => self::MAX_MANUAL, 'dailyLimit' => self::MAX_DAILY,
            'maxBytes' => self::MAX_BYTES, 'maxEntries' => self::MAX_ENTRIES,
            'worker' => dirname(__DIR__) . DIRECTORY_SEPARATOR . 'backup-worker.php',
            'windows' => PANEL_WIN,
        ];
    }

    private function reserve(int $bytes): void
    {
        $this->bytes += $bytes;
        if ($bytes < 0 || $this->bytes > self::MAX_BYTES || ++$this->entries > self::MAX_ENTRIES) {
            throw new RuntimeException('Backup exceeds 96 MiB of input or 2,000 items. Use a host-level backup.');
        }
    }

    private function temp(string $extension): string
    {
        $path = $this->dir . DIRECTORY_SEPARATOR . '.part-' . bin2hex(random_bytes(12)) . $extension;
        if (file_exists($path) || is_link($path)) throw new RuntimeException('Could not stage a backup.');
        $this->staged[] = $path;
        return $path;
    }

    private function snapshotDb(ZipArchive $zip, PDO $db, string $name): string
    {
        if (++$this->databases > 65) throw new RuntimeException('Use a host backup for more than 64 hosting databases.');
        $size = (int)$db->query('PRAGMA page_count')->fetchColumn() * (int)$db->query('PRAGMA page_size')->fetchColumn();
        if ($size + $this->bytes > self::MAX_BYTES) throw new RuntimeException('Databases exceed the 96 MiB backup limit.');
        $copy = $this->temp('.sqlite');
        $db->exec('VACUUM INTO ' . $db->quote($copy));
        $this->reserve(self::inspect($copy)['size']);
        if (!$zip->addFile($copy, $name)) throw new RuntimeException('Could not archive a database.');
        return $copy;
    }

    private function databases(ZipArchive $zip): void
    {
        self::inspect(panel_storage() . DIRECTORY_SEPARATOR . 'panel.sqlite');
        $panelFile = $this->snapshotDb($zip, panel_db(), 'panel.sqlite');
        $copy = new PDO('sqlite:' . $panelFile);
        if (!$copy->query("SELECT 1 FROM sqlite_master WHERE type='table' AND name='hosting_items'")->fetchColumn()) return;
        $tokens = $copy->query("SELECT DISTINCT db_token FROM hosting_items WHERE kind='databases' LIMIT 65");
        foreach ($tokens as $row) {
            $token = (string)$row['db_token'];
            if (!preg_match('/^[a-f0-9]{32}$/D', $token)) throw new RuntimeException('Invalid hosting database reference.');
            $base = panel_storage() . DIRECTORY_SEPARATOR . 'hosting-databases';
            self::inspect($base, true);
            $path = $base . DIRECTORY_SEPARATOR . $token . '.sqlite';
            self::inspect($path);
            $db = new PDO('sqlite:' . $path);
            $db->exec('PRAGMA trusted_schema=OFF; PRAGMA busy_timeout=1500;');
            $this->snapshotDb($zip, $db, 'hosting-databases/' . $token . '.sqlite');
        }
    }

    private function workspace(ZipArchive $zip, string $dir, string $relative = 'workspace', int $depth = 0): void
    {
        if ($depth > 32) throw new RuntimeException('The workspace exceeds 32 folder levels.');
        self::inspect($dir, true);
        $this->reserve(0);
        if (!$zip->addEmptyDir($relative)) throw new RuntimeException('Could not archive a folder.');
        foreach (new DirectoryIterator($dir) as $item) {
            $name = $item->getFilename();
            if ($item->isDot() || strcasecmp($name, '.panel-data') === 0) continue;
            if (!preg_match('//u', $name) || preg_match('/[\\\\:\x00-\x1f]/', $name)) {
                throw new RuntimeException('Unsupported filename in workspace.');
            }
            $source = $item->getPathname();
            $entry = $relative . '/' . $name;
            if ($item->isDir()) {
                $this->workspace($zip, $source, $entry, $depth + 1);
                continue;
            }
            $stat = self::inspect($source);
            $this->reserve($stat['size']);
            // ZipArchive reads addFile sources at close. Stage from an inspected regular file first.
            $input = @fopen($source, 'rb');
            $temp = $this->temp('.file');
            $output = @fopen($temp, 'xb');
            try {
                $opened = $input ? fstat($input) : false;
                if (!$opened || !$output || $opened['ino'] !== $stat['ino'] || $opened['dev'] !== $stat['dev']
                    || ($opened['mode'] & 0170000) !== 0100000 || $opened['nlink'] > 1
                    || stream_copy_to_stream($input, $output, $stat['size'] + 1) !== $stat['size']) {
                    throw new RuntimeException('Could not copy a workspace file. Check its permissions and try again.');
                }
            } finally {
                if ($input) fclose($input);
                if ($output) fclose($output);
            }
            if (!$zip->addFile($temp, $entry)) throw new RuntimeException('Could not archive a workspace file.');
            $this->files++;
        }
    }

    private function create(string $mode): string
    {
        if (!class_exists(ZipArchive::class)) throw new RuntimeException('Enable PHP ZipArchive before creating backups.');
        $existing = array_values(array_filter($this->snapshots(), static fn($row) => $row['mode'] === $mode));
        if ($mode === 'manual' && count($existing) >= self::MAX_MANUAL) {
            throw new RuntimeException('All five manual slots are full. Download and remove an older manual backup first.');
        }
        $root = panel_files_root();
        self::inspect($root, true);
        $internal = $root . DIRECTORY_SEPARATOR . '.panel-data';
        self::directory($internal);
        $workspaceLock = self::lock($internal . DIRECTORY_SEPARATOR . 'workspace.lock');
        $name = 'ccp-' . gmdate('Ymd-His') . '-' . $mode . '-' . bin2hex(random_bytes(8)) . '.zip';
        $destination = $this->dir . DIRECTORY_SEPARATOR . $name;
        try {
            $temp = $this->temp('.zip');
            $zip = new ZipArchive();
            if ($zip->open($temp, ZipArchive::CREATE | ZipArchive::EXCL) !== true) {
                throw new RuntimeException('Cannot open the archive for writing.');
            }
            $this->databases($zip);
            $this->workspace($zip, $root);
            $manifest = ['version' => PANEL_VERSION, 'createdUtc' => gmdate('c'), 'mode' => $mode,
                'workspaceFiles' => $this->files, 'sqliteDatabases' => $this->databases, 'bytes' => $this->bytes];
            if (!$zip->addFromString('manifest.json', json_encode($manifest, JSON_PRETTY_PRINT | JSON_THROW_ON_ERROR))
                || !@$zip->close()) throw new RuntimeException('Archive write failed. Check disk space.');
            if ($zip->open($temp, ZipArchive::CHECKCONS | ZipArchive::RDONLY) !== true
                || $zip->locateName('panel.sqlite') === false || $zip->locateName('manifest.json') === false
                || $zip->numFiles !== $this->entries + 1 || !$zip->close()) {
                throw new RuntimeException('The generated archive failed its consistency check.');
            }
            if (file_exists($destination) || is_link($destination) || !@rename($temp, $destination)) {
                throw new RuntimeException('Could not publish a complete backup.');
            }
        } catch (PDOException $error) {
            throw new RuntimeException('Database snapshot failed. Check free space, SQLite version and active writes.', 0, $error);
        } finally {
            unset($zip);
            foreach ($this->staged as $path) {
                if (is_file($path) && !is_link($path)) @unlink($path);
            }
            fclose($workspaceLock);
        }
        audit('Backup created', $name . ' · ' . $this->files . ' files · ' . $this->databases . ' SQLite databases');
        if ($mode === 'daily') {
            foreach (array_slice($existing, self::MAX_DAILY - 1) as $old) {
                $path = $this->dir . DIRECTORY_SEPARATOR . $old['name'];
                self::inspect($path);
                audit(@unlink($path) ? 'Daily backup rotated' : 'Daily backup retention failed', $old['name']);
            }
        }
        return $name;
    }

    private function protectedAction(string $action, array $data): array
    {
        $name = $data['name'] ?? null;
        $pass = $data['password'] ?? null;
        if (!is_string($name) || !preg_match(self::NAME, $name)) throw new RuntimeException('Invalid backup name.');
        $admin = panel_admin();
        if (!$admin || !authenticated($admin) || !is_string($pass) || !password_verify($pass, $admin['password'])) {
            audit('Backup access denied', $action);
            throw new RuntimeException('Enter the current administrator password.');
        }
        $path = $this->dir . DIRECTORY_SEPARATOR . $name;
        $stat = self::inspect($path);
        if ($action === 'backups.delete') {
            if (!@unlink($path)) throw new RuntimeException('Could not remove the selected backup.');
            audit('Backup removed', $name);
            return $this->overview();
        }
        if ($stat['size'] > self::MAX_BYTES + 8 * 1024 * 1024) throw new RuntimeException('Archive exceeds the download limit.');
        $stream = @fopen($path, 'rb');
        if (!$stream) throw new RuntimeException('The archive is unavailable.');
        audit('Backup download started', $name);
        header('Cache-Control: no-store');
        header('X-Content-Type-Options: nosniff');
        header('Content-Type: application/zip');
        header('Content-Disposition: attachment; filename="' . $name . '"');
        header('Content-Length: ' . $stat['size']);
        fpassthru($stream);
        fclose($stream);
        exit;
    }

    public function run(string $action, array $data): array
    {
        if ($action === 'backups.list') return $this->overview();
        $lock = self::lock($this->dir . DIRECTORY_SEPARATOR . 'backup.lock');
        try {
            if ($action === 'backups.schedule') {
                $enabled = $data['enabled'] ?? null;
                $time = $data['time'] ?? null;
                if (!is_bool($enabled) || !is_string($time) || !preg_match(self::TIME, $time)) {
                    throw new RuntimeException('Choose a valid time of day.');
                }
                save_pref('backup.time', $time);
                save_pref('backup.enabled', $enabled ? '1' : '0');
                audit('Backup schedule changed', $enabled ? 'Daily at ' . $time . ' ' . pref('tz', 'Asia/Dhaka') : 'Disabled');
            } elseif ($action === 'backups.run') {
                $this->create('manual');
            } elseif ($action === 'backups.worker' && PHP_SAPI === 'cli') {
                $schedule = self::schedule();
                $now = new DateTimeImmutable('now', new DateTimeZone($schedule['timezone']));
                $day = $now->format('Y-m-d');
                save_pref('backup.checked', (string)time());
                if (!$schedule['enabled'] || $schedule['lastDaily'] === $day || $now->format('H:i') < $schedule['time']) {
                    return ['created' => false];
                }
                $name = $this->create('daily');
                save_pref('backup.lastDaily', $day);
                return ['created' => true, 'name' => $name];
            } elseif (in_array($action, ['backups.download', 'backups.delete'], true)) {
                return $this->protectedAction($action, $data);
            } else {
                throw new RuntimeException('Unknown backup action.');
            }
            return $this->overview();
        } finally {
            fclose($lock);
        }
    }
}

function backups_api(string $action, array $data): array
{
    if (PHP_SAPI !== 'cli' && !authenticated(panel_admin())) throw new RuntimeException('Sign in to manage backups.');
    try {
        return (new PanelBackups())->run($action, $data);
    } catch (Throwable $error) {
        if ($action === 'backups.run' || $action === 'backups.worker') {
            audit('Backup failed', $action === 'backups.run' ? 'Manual snapshot' : 'Daily worker');
        }
        if ($error::class === RuntimeException::class) throw $error;
        throw new RuntimeException('Backup operation failed. Check private storage and PHP extensions.', 0, $error);
    }
}
