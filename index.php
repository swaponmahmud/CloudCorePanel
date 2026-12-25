<?php
declare(strict_types=1);
ini_set('display_errors','0');
header('Cache-Control: no-store');
header('X-Content-Type-Options: nosniff');
header('X-Frame-Options: DENY');
header('Referrer-Policy: no-referrer');
header("Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self' data: blob:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'");
header('Permissions-Policy: microphone=(), camera=(), geolocation=()');
require_once __DIR__.'/modules/core.php';
$isApi=isset($_GET['api']);
if ($isApi) header('Content-Type: application/json; charset=UTF-8');
try {
    panel_session();
    if ($isApi) {
        if ($_SERVER['REQUEST_METHOD']!=='POST' || !hash_equals($_SESSION['csrf'],$_SERVER['HTTP_X_CSRF_TOKEN']??'')
            || ($_SERVER['HTTP_SEC_FETCH_SITE']??'same-origin')==='cross-site') {
            http_response_code(403);
            throw new RuntimeException('Refresh the page to renew your session.');
        }
        $type=strtolower(explode(';',$_SERVER['CONTENT_TYPE']??'')[0]);
        if ($type==='application/json') {
            $data=json_decode(file_get_contents('php://input',false,null,0,4194305),true,18);
        } elseif ($type==='multipart/form-data') $data=$_POST;
        else $data=null;
        if (!is_array($data)) throw new RuntimeException('Invalid or oversized request.');
        require_once __DIR__.'/modules/api.php';
        $payload=run_api((string)$_GET['api'],$data);
        echo json_encode(['ok'=>true,'data'=>$payload],JSON_THROW_ON_ERROR|JSON_INVALID_UTF8_SUBSTITUTE);
        exit;
    }
    $boot=panel_boot();
    session_write_close();
} catch (Throwable $error) {
    if (http_response_code()<400) http_response_code(400);
    $message=$error instanceof RuntimeException && !($error instanceof PDOException) ? $error->getMessage() : 'Operation failed. Check your panel configuration and PHP log.';
    if ($message!==$error->getMessage()) error_log('Cloud Core Panel: '.$error->getMessage());
    if ($isApi) echo json_encode(['ok'=>false,'error'=>$message],JSON_INVALID_UTF8_SUBSTITUTE);
    else echo htmlspecialchars($message,ENT_QUOTES,'UTF-8');
    exit;
}
function h(string $s):string {return htmlspecialchars($s,ENT_QUOTES,'UTF-8');}
function asset(string $s):string {return 'assets/'.$s.'?v='.(int)@filemtime(__DIR__.'/assets/'.$s);}
?><!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="color-scheme" content="light dark">
<title><?=h($boot['brand'])?> Panel</title>
<link rel="icon" href="assets/mark.svg" type="image/svg+xml">
<link rel="preload" as="font" href="assets/inter.woff2" crossorigin>
<?php foreach (['base','files','hosting','backups','tools','resellers','ssl','mail','ftp-provision','cloudflare','store','logstats','site-manager','db-manager','deploy'] as $file): ?>
<link rel="stylesheet" href="<?=asset($file.'.css')?>">
<?php endforeach; ?>
<?php foreach (['icons','panel','dashboard','system','files','hosting','backups','tools','resellers','ssl','mail','ftp-provision','cloudflare','store','logstats','site-manager','db-manager','deploy','start'] as $file): ?>
<script defer src="<?=asset($file.'.js')?>"></script>
<?php endforeach; ?>
</head>
<body data-boot="<?=h(json_encode($boot,JSON_THROW_ON_ERROR))?>">
<div id="app"></div>
<div id="overlay"></div>
<div id="messages" aria-live="polite"></div>
<noscript>Enable JavaScript to use Cloud Core Panel.</noscript>
</body>
</html>
