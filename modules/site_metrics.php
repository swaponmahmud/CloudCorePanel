<?php
declare(strict_types=1);

require_once __DIR__ . '/sites_manager.php';

// Aggregate only the bounded tail of a dedicated, administrator-configured log.
function site_log_counts(string $directory, string $domain, int $now): ?array
{
    if (hosting_domain($domain) !== $domain) return null;
    $path = $directory . DIRECTORY_SEPARATOR . $domain . '.access.log';
    if (is_link($path) || !is_file($path) || realpath($path) !== $path) return null;
    $fp = @fopen($path, 'rb');
    if (!$fp) return null;
    try {
        $stat = fstat($fp);
        if (!$stat || ($stat['mode'] & 0170000) !== 0100000) return null;
        $offset = max(0, $stat['size'] - 524288);
        if (fseek($fp, $offset) !== 0) return null;
        $text = stream_get_contents($fp, 524288);
        if ($text === false) return null;
    } finally {
        fclose($fp);
    }
    $hours = array_fill(0, 24, 0);
    $partial = $offset > 0;
    $seen = false;
    // Only accept Common or Combined access log prefixes, never quoted request contents.
    foreach (explode("\n", $text) as $i => $line) {
        if ($i === 0 && $partial) continue;
        if (!preg_match('~^\S+ \S+ \S+ \[(\d{2}/[a-zA-Z]{3}/\d{4}:\d\d:\d\d:\d\d [+-]\d{4})\] "[^"]*" [1-5]\d{2} ~D', $line, $m)) continue;
        $stamp = DateTimeImmutable::createFromFormat('!d/M/Y:H:i:s O', $m[1]);
        if (!$stamp || $stamp->format('d/M/Y:H:i:s O') !== $m[1]) continue;
        $seen = true;
        $age = $now - $stamp->getTimestamp();
        if ($age >= 0 && $age < 86400) $hours[23 - intdiv($age, 3600)]++;
    }
    if (!$seen && trim($text) !== '') return null;
    return ['hours' => $hours, 'count' => array_sum($hours), 'partial' => $partial];
}

function site_metrics(array $data): array
{
    $ids = $data['ids'] ?? null;
    if (!is_array($ids) || !array_is_list($ids) || count($ids) > 50) {
        throw new RuntimeException('Select up to 50 websites.');
    }
    $path = getenv('CCP_SITE_LOGS') ?: '';
    if (!preg_match('~^(?:[a-z]:[\\\\/]|/)~i', $path) || is_link($path)
        || !($directory = realpath($path)) || !is_dir($directory) || !is_readable($directory)
        || is_writable($directory)) {
        return ['available' => false, 'items' => []];
    }
    $now = time();
    $items = [];
    $seen = [];
    foreach ($ids as $raw) {
        $id = sites_id(['id' => $raw]);
        if (isset($seen[$id])) continue;
        $seen[$id] = true;
        $site = hosting_item($id, 'websites');
        $row = site_log_counts($directory, $site['name'], $now);
        if ($row !== null) $items[] = ['id' => $id] + $row;
    }
    return ['available' => true, 'items' => $items];
}
