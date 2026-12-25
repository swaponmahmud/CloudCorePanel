<?php
declare(strict_types=1);

if (PHP_SAPI!=='cli') {
    http_response_code(404);
    exit;
}
if ($argc!==2 || $argv[1]!=='--due') {
    fwrite(STDERR,"Usage: php auto-ssl-worker.php --due\n");
    exit(2);
}
require_once __DIR__.'/modules/core.php';
require_once __DIR__.'/modules/ssl.php';

try {
    if (!panel_can_manage()) throw new RuntimeException('Auto SSL requires the installed Ubuntu agent.');
    $database=panel_storage().'/panel.sqlite';
    if (!is_file($database) || is_link($database) || !panel_admin()) exit(0);
    $lock=fopen(panel_storage().'/auto-ssl.lock','c');
    if (!$lock) throw new RuntimeException('Cannot open the Auto SSL worker lock.');
    if (!flock($lock,LOCK_EX|LOCK_NB)) exit(0);
    $count=auto_ssl_work();
    ssl_alerts($count>0);
    if ($count) fwrite(STDOUT,"Processed $count Auto SSL job(s). Check SSL Certificates for results.\n");
} catch (Throwable $e) {
    fwrite(STDERR,($e::class===RuntimeException::class?$e->getMessage():'Auto SSL worker failed. Check panel storage and service configuration.')."\n");
    exit(1);
}
