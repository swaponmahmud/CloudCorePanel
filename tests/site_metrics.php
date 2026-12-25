<?php
declare(strict_types=1);
if (PHP_SAPI !== 'cli') { http_response_code(404); exit; }
require_once dirname(__DIR__) . '/modules/core.php';
require_once dirname(__DIR__) . '/modules/site_metrics.php';
$dir = realpath(sys_get_temp_dir()) . DIRECTORY_SEPARATOR . 'ccp-metrics-' . bin2hex(random_bytes(8));
if (!mkdir($dir, 0700)) throw new RuntimeException('Temp directory failed.');
$file = $dir . DIRECTORY_SEPARATOR . 'local.test.access.log';
try {
    $now = time();
    $line = static fn(int $age) => '192.0.2.10 - - [' . gmdate('d/M/Y:H:i:s O', $now-$age) . '] "GET /secret HTTP/1.1" 200 3' . "\n";
    file_put_contents($file, $line(4).$line(86399).$line(86400).$line(7200).$line(-1).'invalid');
    $row = site_log_counts($dir, 'local.test', $now);
    if (!$row || $row['count'] !== 3 || !$row['hours'][0] || !$row['hours'][23] || !$row['hours'][21]
        || $row['partial'] || str_contains(json_encode($row),'secret')) throw new RuntimeException('Bad aggregate.');
    file_put_contents($file, str_repeat('x', 525000)."\n".$line(42));
    clearstatcache();
    $row = site_log_counts($dir, 'local.test', $now);
    if (!$row['partial'] || $row['count'] !== 1 || site_log_counts($dir,'other.test',$now) !== null) throw new RuntimeException('Bad sample.');
    putenv('CCP_SITE_LOGS');
    if (site_metrics(['ids'=>[1]])['available']) throw new RuntimeException('Unsafe log fallback.');
    echo "Website request aggregates passed.\n";
} finally {
    if (is_file($file)) unlink($file);
    rmdir($dir);
}
