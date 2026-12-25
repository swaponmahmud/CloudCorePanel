<?php
declare(strict_types=1);
if (PHP_SAPI !== 'cli') { http_response_code(404); exit; }
require_once dirname(__DIR__).'/modules/store_catalog.php';

function catalog_expect(bool $ok, string $message): void
{
    if (!$ok) throw new LogicException('App catalog check failed for '.$message);
}

$rows=store_catalog();
catalog_expect(count($rows)===37 && array_is_list($rows),'distinct free software entries');
$ids=array_column($rows,'id');
catalog_expect(count(array_unique($ids))===count($rows),'unique ids');
catalog_expect(count(array_unique(array_column($rows,'name')))===count($rows),'unique app names');
$ubuntu=$win=$suites=[];
foreach ($rows as $app) {
    $id=$app['id'];
    catalog_expect((bool)preg_match('/^[a-z][a-z0-9-]*$/D',$id),$id);
    catalog_expect($app['kind']==='package' && !isset($app['route']) && !isset($app['source']),"$id package only");
    catalog_expect(!preg_match('/aapanel|aacloud|retired|manual setup/i',json_encode($app)),"$id public upstream only");
    foreach (['name','category','publisher','description'] as $key) {
        catalog_expect(trim($app[$key])!=='' && !preg_match('/[\x00-\x1f<>]/',$app[$key]),"$id $key");
    }
    $platforms=[];
    if ($app['windows']) {
        $platforms[]='Windows';
        $parts=parse_url($app['windows']);
        catalog_expect($parts['scheme']==='https' && in_array($parts['host'],['nodejs.org','www.php.net','www.python.org','rclone.org'],true),"$id vendor");
        $win[]=$id;
    }
    if ($app['releases']) {
        $platforms[]='Ubuntu';
        $ubuntu[]=$id;
        foreach ($app['releases'] as $suite=>$package) {
            catalog_expect(in_array($suite,['jammy','noble'],true) && (bool)preg_match('/^[a-z0-9][a-z0-9+.-]*$/D',$package),"$id package");
            $suites[$suite][]=$package;
        }
    }
    catalog_expect($platforms && $app['platforms']===$platforms,"$id platforms");
}
catalog_expect(count($ubuntu)===33 && count($win)===8,'platform coverage');
catalog_expect(count(array_unique($suites['jammy']))===31 && count(array_unique($suites['noble']))===32,'distribution coverage');
catalog_expect(!array_intersect($ids,['aacloud','website-stats','cloudflare-cdn','php-74','pm2','ai-assistant','docker-manager','mail-server']),'no legacy listings');
echo "Public package catalog passed. 37 apps, 33 Ubuntu mappings, 8 portable Windows builds.\n";
