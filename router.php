<?php
// The development server only serves the application and bundled static assets.
if (PHP_SAPI !== 'cli-server') { http_response_code(404); exit; }
$path = parse_url($_SERVER['REQUEST_URI'],PHP_URL_PATH);
if (is_string($path) && preg_match('~^/assets/[a-zA-Z0-9_.-]+\.(js|css|woff2|svg|txt)$~D',$path) && is_file(__DIR__.$path)) return false;
if (!in_array($path,['/','/index.php'],true)) { http_response_code(404); exit; }
$_SERVER['SCRIPT_NAME']='/index.php';
require __DIR__.'/index.php';
