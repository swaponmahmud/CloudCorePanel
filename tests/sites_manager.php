<?php
declare(strict_types=1);
if (PHP_SAPI !== 'cli') { http_response_code(404); exit; }

function check_site(bool $ok, string $message): void
{
    if (!$ok) throw new RuntimeException($message);
}

function reject_site(string $action, array $input, string $reason): void
{
    try {
        sites_manager_api('sites.' . $action, $input);
    } catch (RuntimeException $error) {
        check_site(str_contains($error->getMessage(), $reason), 'Unexpected rejection of ' . $action . ' — ' . $error->getMessage());
        return;
    }
    throw new RuntimeException('Expected rejection of ' . $action);
}

function sites_fixture(string $dir): void
{
    putenv('CCP_MANAGE=0');
    require_once dirname(__DIR__) . '/modules/core.php';
    require_once dirname(__DIR__) . '/modules/sites_manager.php';
    check_site(panel_storage() === $dir, 'Unexpected private storage.');
    $legacy = hosting_create(['section' => 'websites', 'name' => 'legacy.test']);
    $defaults = sites_manager_api('sites.defaults', [
        'runtime' => '8.3', 'category' => 'Client sites', 'template' => '<h1>{{domain}}</h1>',
    ]);
    check_site($defaults['starter'] === true, 'Default starter was lost.');
    reject_site('defaults', ['template' => str_repeat('x', 65537)], '64 KiB');
    reject_site('create', ['domains' => ['bad.test'], 'expires' => '2027-02-29'], 'valid date');
    reject_site('create', ['domains' => array_fill(0, 51, 'bad.test')], '50');
    reject_site('create', ['domains' => ['../bad.test']], 'qualified');
    $batch = sites_manager_api('sites.create', [
        'domains' => ['First.test.', 'first.test', 'other.first.test', 'invalid'],
        'expires' => '2028-02-29', 'label' => 'Draft',
    ]);
    check_site(count($batch['items']) === 2 && count($batch['errors']) === 2, 'Incorrect batch behavior.');
    $site = ['id' => $batch['items'][0]['id']];
    $other = ['id' => $batch['items'][1]['id']];
    $folder = 'sites/first.test';
    $index = ['path' => $folder . '/index.html'];
    $original = files_api('files.read', $index);
    check_site($original['content'] === '<h1>first.test</h1>', 'Starter template mismatch.');
    $list = sites_manager_api('sites.list', []);
    $items = array_column($list['items'], null, 'name');
    check_site($items['legacy.test']['runtime'] === 'Static' && $items['legacy.test']['category'] === 'Default', 'Legacy data changed.');
    $first = $items['first.test'];
    check_site($first['runtime'] === '8.3' && $first['category'] === 'Client sites'
        && $first['expires'] === '2028-02-29' && $first['path'] === $folder
        && !isset($first['db_token']) && !isset($first[0]), 'Incorrect site details.');
    reject_site('edit', $site + ['project' => 'unknown'], 'project type');
    reject_site('edit', $site + ['runtime' => 'custom'], 'version');
    reject_site('edit', ['id' => true], 'valid item');
    sites_manager_api('sites.edit', $site + ['project' => 'node', 'category' => 'Backend']);
    $updated = sites_manager_api('sites.list', []);
    $first = array_column($updated['items'], null, 'name')['first.test'];
    check_site($first['project'] === 'node' && $first['runtime'] === 'Static' && $first['label'] === 'Draft'
        && in_array('Backend', $updated['categories'], true), 'Partial edit lost fields.');
    $blank = sites_manager_api('sites.create', ['domains' => ['blank.test'], 'starter' => false])['items'][0];
    check_site(files_api('files.list', ['path' => 'sites/blank.test'])['items'] === [], 'Unexpected starter.');
    files_ensure_dir('sites/existing.test');
    files_api('files.create', ['path' => 'sites/existing.test', 'name' => 'index.html', 'content' => 'Preserved']);
    $existing = sites_manager_api('sites.create', ['domains' => ['existing.test']]);
    check_site(count($existing['errors']) === 1 &&
        files_api('files.read', ['path' => 'sites/existing.test/index.html'])['content'] === 'Preserved', 'Overwrote an existing file.');
    audit('files.create', 'sites/other.first.test/first.test');
    $logs = sites_manager_api('sites.logs', $site)['items'];
    check_site(in_array('sites.edit', array_column($logs, 'event'), true)
        && !str_contains(json_encode($logs), 'other.first.test'), 'Audit log mixed up domains.');
    if (!class_exists(ZipArchive::class)) {
        check_site(!sites_manager_api('sites.backups', $site)['available'], 'ZIP support incorrectly reported.');
        reject_site('backup', $site, 'ZIP extension');
        echo "ZIP extension unavailable. Backup tests skipped.\n";
        return;
    }

    files_ensure_dir($folder . '/empty');
    files_ensure_dir($folder . '/nested');
    files_api('files.create', ['path' => $folder . '/nested', 'name' => 'test.txt', 'content' => 'sample']);
    $fixtureFile = panel_files_root() . DIRECTORY_SEPARATOR . str_replace('/', DIRECTORY_SEPARATOR, $folder)
        . DIRECTORY_SEPARATOR . 'oversized.txt';
    $file = fopen($fixtureFile, 'xb');
    check_site(ftruncate($file, 8 * 1024 * 1024 + 1), 'Could not prepare limit check.');
    fclose($file);
    reject_site('backup', $site, '8 MiB');
    unlink($fixtureFile);
    check_site(sites_manager_api('sites.backups', $site)['items'] === [], 'Rejected archive produced a backup record.');
    $backup = sites_manager_api('sites.backup', $site);
    check_site(!$backup['automatic'] && $backup['files'] === 2 && !isset($backup['token']), 'Invalid site backup metadata.');
    $which = ['backupId' => $backup['id']];
    $download = sites_manager_api('sites.download', $site + $which);
    check_site(str_starts_with(base64_decode($download['base64']), 'PK') && $download['name'] === $backup['name'], 'Invalid ZIP.');
    reject_site('download', $other + $which, 'No matching');
    reject_site('restore', $other + $which + ['confirm' => true], 'No matching');
    reject_site('restore', $site + $which, 'Confirm');
    reject_site('deleteBackup', $site + $which + ['confirm' => 'true'], 'Confirm');
    reject_site('deleteBackup', $other + $which + ['confirm' => true], 'No matching');
    files_api('files.save', $index + ['version' => $original['version'], 'content' => 'Changed']);
    files_api('files.create', ['path' => $folder, 'name' => 'new.txt', 'content' => 'new']);
    $swap = sites_manager_api('sites.restore', $site + $which + ['confirm' => true]);
    check_site($swap['previous']['automatic'] && $swap['previous']['files'] === 3, 'Missing rollback backup.');
    check_site(files_api('files.read', $index) === $original, 'Restore did not return original files.');
    check_site(files_api('files.list', ['path' => $folder . '/empty'])['items'] === [], 'Empty directory lost.');
    check_site(files_api('files.read', ['path' => $folder . '/nested/test.txt'])['content'] === 'sample', 'Nested file lost.');
    check_site(count(sites_manager_api('sites.backups', $site)['items']) === 2, 'Wrong backup count.');
    sites_manager_api('sites.restore', $site + ['backupId' => $swap['previous']['id'], 'confirm' => true]);
    check_site(files_api('files.read', $index)['content'] === 'Changed', 'Rollback did not recover draft.');
    $token = sql('SELECT token FROM site_backups WHERE id=?', [$backup['id']])->fetchColumn();
    $archive = $dir . DIRECTORY_SEPARATOR . 'site-backups' . DIRECTORY_SEPARATOR . $token . '.zip';
    file_put_contents($archive, 'tampered');
    reject_site('restore', $site + $which + ['confirm' => true], 'verification');
    reject_site('download', $site + $which, 'verification');
    // Exercise the member checks independently of the stored digest.
    $zip = new ZipArchive();
    check_site($zip->open($archive, ZipArchive::CREATE | ZipArchive::OVERWRITE) === true
        && $zip->addEmptyDir('site') && $zip->addFromString('site/../escape.txt', 'outside') && $zip->close(),
        'Could not prepare an archive for the path check.');
    clearstatcache(true, $archive);
    sql('UPDATE site_backups SET bytes=?,digest=? WHERE token=?', [filesize($archive), hash_file('sha256', $archive), $token]);
    reject_site('restore', $site + $which + ['confirm' => true], 'unsupported file name');
    check_site(!file_exists(dirname($archive) . DIRECTORY_SEPARATOR . 'escape.txt'), 'Restore left its staging directory.');
    check_site(files_api('files.read', $index)['content'] === 'Changed', 'Failed restore affected the draft.');
    sites_manager_api('sites.deleteBackup', $site + $which + ['confirm' => true]);
    check_site(!file_exists($archive), 'Archive was not removed.');
    $blankBackup = sites_manager_api('sites.backup', $blank);
    files_api('files.trash', ['path' => 'sites/blank.test']);
    $recovered = sites_manager_api('sites.restore', $blank + ['backupId' => $blankBackup['id'], 'confirm' => true]);
    check_site($recovered['previous'] === null && files_api('files.list', ['path' => 'sites/blank.test'])['items'] === [],
        'Could not recover a missing draft.');
    hosting_update('hosting.archive', $site);
    reject_site('edit', $site, 'unavailable');
    reject_site('backup', $site, 'unavailable');
    reject_site('restore', $site + ['backupId' => $swap['previous']['id'], 'confirm' => true], 'unavailable');
    check_site(count(sites_manager_api('sites.backups', $site)['items']) === 2, 'Archived backups missing.');
    sites_manager_api('sites.download', $site + ['backupId' => $swap['previous']['id']]);
}

// The child releases SQLite handles before Windows removes the fixture.
$temp = realpath(sys_get_temp_dir());
if (!$temp) throw new RuntimeException('A temporary directory is required.');
if (($argv[1] ?? '') === '--fixture') {
    $path = getenv('CCP_DATA');
    if (!$path || dirname($path) !== $temp || !preg_match('/^ccp-sites-test-[a-f0-9]{24}$/D', basename($path))
        || realpath($path) !== $path || !is_dir($path) || count(scandir($path)) !== 2) exit(2);
    sites_fixture($path);
    exit;
}
$path = $temp . DIRECTORY_SEPARATOR . 'ccp-sites-test-' . bin2hex(random_bytes(12));
if (!mkdir($path, 0700)) throw new RuntimeException('Cannot create a temporary directory.');
try {
    putenv('CCP_DATA=' . $path);
    $process = proc_open([PHP_BINARY, __FILE__, '--fixture'], [STDIN, STDOUT, STDERR], $pipes, dirname(__DIR__), null, ['bypass_shell' => true]);
    check_site(is_resource($process) && proc_close($process) === 0, 'Website tests failed.');
    echo "Website tests passed.\n";
} finally {
    check_site(realpath($path) === $path && dirname($path) === $temp && !is_link($path), 'Unexpected test path.');
    $files = new RecursiveIteratorIterator(new RecursiveDirectoryIterator($path, FilesystemIterator::SKIP_DOTS),
        RecursiveIteratorIterator::CHILD_FIRST);
    foreach ($files as $entry) {
        $entry->isDir() && !$entry->isLink() ? rmdir($entry->getPathname()) : unlink($entry->getPathname());
    }
    rmdir($path);
}
