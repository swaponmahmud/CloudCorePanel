<?php
declare(strict_types=1);

if (PHP_SAPI !== 'cli') {
    http_response_code(404);
    exit;
}

require_once __DIR__ . '/modules/core.php';
require_once __DIR__ . '/modules/backups.php';

if (count($argv) !== 2 || !in_array($argv[1], ['--now', '--due'], true)) {
    fwrite(STDERR, "Usage: php backup-worker.php --due | --now\n");
    exit(2);
}

try {
    $database = panel_storage() . DIRECTORY_SEPARATOR . 'panel.sqlite';
    if (!is_file($database) || is_link($database) || !panel_admin()) {
        throw new RuntimeException('Initialize the panel first and use the same CCP_DATA for the worker.');
    }
    $now = $argv[1] === '--now';
    $result = backups_api($now ? 'backups.run' : 'backups.worker', []);
    if ($now || $result['created']) {
        fwrite(STDOUT, ($now ? 'Manual' : 'Daily') . " backup created.\n");
    }
} catch (Throwable $error) {
    fwrite(STDERR, ($error::class === RuntimeException::class ? $error->getMessage() : 'Backup failed. Check configuration and disk space.') . "\n");
    exit(1);
}
