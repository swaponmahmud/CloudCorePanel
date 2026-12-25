<?php
declare(strict_types=1);
if (PHP_SAPI !== 'cli') { http_response_code(404); exit; }

function expect_backup(bool $ok, string $message): void
{
    if (!$ok) throw new RuntimeException($message);
}

function expect_backup_error(callable $operation, string $reason): void
{
    try {
        $operation();
    } catch (RuntimeException $error) {
        expect_backup(str_contains($error->getMessage(), $reason), 'Unexpected failure: ' . $error->getMessage());
        return;
    }
    throw new RuntimeException('Expected rejection for ' . $reason);
}

function test_process(array $args): string
{
    $process = proc_open([PHP_BINARY, ...$args], [0 => ['pipe', 'r'], 1 => ['pipe', 'w'], 2 => ['pipe', 'w']],
        $pipes, dirname(__DIR__), null, ['bypass_shell' => true]);
    if (!is_resource($process)) throw new RuntimeException('Cannot start test child.');
    fclose($pipes[0]);
    $out = stream_get_contents($pipes[1]);
    $error = stream_get_contents($pipes[2]);
    fclose($pipes[1]);
    fclose($pipes[2]);
    expect_backup(proc_close($process) === 0, 'Child failed. ' . $error);
    return $out;
}

function backup_fixture(string $dir): void
{
    require_once dirname(__DIR__) . '/modules/core.php';
    require_once dirname(__DIR__) . '/modules/files.php';
    require_once dirname(__DIR__) . '/modules/hosting.php';
    require_once dirname(__DIR__) . '/modules/backups.php';
    expect_backup(panel_storage() === $dir, 'Unexpected test location.');
    $password = bin2hex(random_bytes(16));
    sql("INSERT INTO admin (id, username, password) VALUES(1,'tester',?)", [password_for($password)]);
    $_SESSION['generation'] = 1;
    hosting_create(['section' => 'databases', 'name' => 'demo']);
    $token = sql("SELECT db_token FROM hosting_items WHERE kind='databases'")->fetchColumn();
    $db = hosting_open_db(['db_token' => $token]);
    $db->exec('CREATE TABLE example(id INTEGER PRIMARY KEY); INSERT INTO example VALUES (42);');
    $workspace = files_ensure_dir('docs/empty');
    file_put_contents(dirname($workspace) . '/demo.txt', 'Example text');
    file_put_contents(panel_files_root() . '/.panel-data/hidden.txt', 'private');
    expect_backup(backups_api('backups.list', [])['items'] === [], 'Initial list is not empty.');
    $row = backups_api('backups.run', [])['items'][0];
    $file = $dir . '/backups/' . $row['name'];
    $zip = new ZipArchive();
    expect_backup($zip->open($file) === true, 'Archive unreadable.');
    expect_backup($zip->getFromName('workspace/docs/demo.txt') === 'Example text', 'Missing file.');
    expect_backup($zip->locateName('workspace/docs/empty/') !== false, 'Missing empty folder.');
    expect_backup($zip->locateName('workspace/.panel-data/hidden.txt') === false, 'Private workspace data leaked.');
    $manifest = json_decode($zip->getFromName('manifest.json'), true, flags: JSON_THROW_ON_ERROR);
    expect_backup($manifest['sqliteDatabases'] === 2 && $manifest['workspaceFiles'] === 1, 'Invalid manifest.');
    file_put_contents($dir . '/copy.sqlite', $zip->getFromName('panel.sqlite'));
    file_put_contents($dir . '/demo.sqlite', $zip->getFromName("hosting-databases/$token.sqlite"));
    $zip->close();
    $panel = new PDO('sqlite:' . $dir . '/copy.sqlite');
    $hosted = new PDO('sqlite:' . $dir . '/demo.sqlite');
    expect_backup($panel->query('PRAGMA integrity_check')->fetchColumn() === 'ok', 'Panel snapshot damaged.');
    expect_backup($panel->query('SELECT username FROM admin')->fetchColumn() === 'tester', 'Missing panel data.');
    expect_backup((int)$hosted->query('SELECT id FROM example')->fetchColumn() === 42, 'Missing database row.');
    expect_backup_error(fn() => backups_api('backups.download', ['name' => $row['name']]), 'password');
    expect_backup_error(fn() => backups_api('backups.delete', ['name' => '../panel.sqlite', 'password' => $password]), 'name');
    expect_backup_error(fn() => backups_api('backups.schedule', ['enabled' => true, 'time' => '25:10']), 'valid time');
    expect_backup_error(fn() => backups_api('backups.delete', ['name' => $row['name'], 'password' => 'wrong']), 'password');
    $lock = fopen(panel_files_root() . '/.panel-data/workspace.lock', 'c+b');
    flock($lock, LOCK_EX);
    expect_backup_error(fn() => backups_api('backups.run', []), 'busy');
    fclose($lock);
    $linked = panel_files_root() . '/alias.txt';
    if (@link(dirname($workspace) . '/demo.txt', $linked)) {
        expect_backup_error(fn() => backups_api('backups.run', []), 'links');
        unlink($linked);
    }
    if (@symlink($dir . '/copy.sqlite', $linked)) {
        expect_backup_error(fn() => backups_api('backups.run', []), 'links');
        unlink($linked);
    }
    expect_backup(glob($dir . '/backups/.part-*') === [], 'Unfinished work left on disk.');
    expect_backup(test_process(['backup-worker.php', '--due']) === '', 'Disabled schedule produced a backup.');
    backups_api('backups.schedule', ['enabled' => true, 'time' => '00:00']);
    expect_backup(str_contains(test_process(['backup-worker.php', '--due']), 'Daily backup created'), 'Worker did not create backup.');
    expect_backup(test_process(['backup-worker.php', '--due']) === '', 'Worker created two daily backups.');
    for ($i = 0; $i < 8; $i++) {
        save_pref('backup.lastDaily', '');
        backups_api('backups.worker', []);
    }
    expect_backup(count(backups_api('backups.list', [])['items']) === 8, 'Wrong daily retention.');
    expect_backup(is_file($file), 'Daily rotation removed a manual backup.');
    expect_backup(str_contains(test_process(['backup-worker.php', '--now']), 'Manual backup created'), 'CLI manual backup failed.');
    for ($i = 0; $i < 3; $i++) backups_api('backups.run', []);
    expect_backup_error(fn() => backups_api('backups.run', []), 'slots');
    backups_api('backups.delete', ['name' => $row['name'], 'password' => $password]);
    expect_backup(!is_file($file), 'Selected backup not removed.');
    expect_backup((int)sql("SELECT COUNT(*) FROM audit WHERE event='Backup created'")->fetchColumn() > 0, 'Audit record missing.');
}

// Keep DB handles inside a child so Windows can release every test file before cleanup.
if (($argv[1] ?? '') === '--fixture') {
    $path = getenv('CCP_DATA');
    if (!$path || !preg_match('/^ccp-backup-test-[a-f0-9]{24}$/D', basename($path))
        || dirname($path) !== realpath(sys_get_temp_dir()) || !is_dir($path)
        || realpath($path) !== $path || count(scandir($path)) !== 2) exit(2);
    backup_fixture($path);
    exit;
}
$temp = realpath(sys_get_temp_dir());
if (!$temp) throw new RuntimeException('A temporary directory is required.');
$path = $temp . DIRECTORY_SEPARATOR . 'ccp-backup-test-' . bin2hex(random_bytes(12));
if (!mkdir($path, 0700)) throw new RuntimeException('Cannot create test directory.');
try {
    putenv('CCP_DATA=' . $path);
    test_process([__FILE__, '--fixture']);
    echo "Backup tests passed. Contents, SQLite integrity, exclusions, access, worker, retention and audit verified.\n";
} finally {
    if (realpath($path) !== $path || dirname($path) !== $temp || is_link($path)) throw new RuntimeException('Unexpected test path.');
    $files = new RecursiveIteratorIterator(new RecursiveDirectoryIterator($path, FilesystemIterator::SKIP_DOTS),
        RecursiveIteratorIterator::CHILD_FIRST);
    foreach ($files as $entry) {
        $entry->isDir() && !$entry->isLink() ? rmdir($entry->getPathname()) : unlink($entry->getPathname());
    }
    rmdir($path);
}
