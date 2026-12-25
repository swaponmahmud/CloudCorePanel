<?php
declare(strict_types=1);

function tools_api(string $action,array $data): array
{
    if ($action==='tools.docker') return panel_agent('docker.list');
    if ($action==='tools.sites') return hosting_query("SELECT id,name FROM hosting_items WHERE kind='websites' AND archived=0 ORDER BY name")->fetchAll();
    $site=hosting_item(hosting_number($data,'id'),'websites');
    $file='sites/'.$site['name'].'/index.html';
    $args=['site'=>$site['id']];
    $lock=fopen(panel_storage().'/git.lock','c+b');
    if (!$lock || !flock($lock,LOCK_EX|LOCK_NB)) throw new RuntimeException('Git is busy. Try again shortly.');
    try {
        if ($action==='tools.history') return panel_agent('git.history',$args);
        if ($action==='tools.commit') {
            $message=hosting_string($data,'message',150);
            if (!$message) throw new RuntimeException('Enter a short commit message.');
            $page=files_api('files.read',['path'=>$file]);
            $result=panel_agent('git.commit',$args+['message'=>$message,'content'=>$page['content']]);
            audit('Git commit',$site['name'].' · '.$message);
            return $result;
        }
        if ($action==='tools.read') {
            $sha=hosting_string($data,'sha',64);
            return panel_agent('git.read',$args+['sha'=>$sha]);
        }
        throw new RuntimeException('Unknown operation.');
    } finally { fclose($lock); }
}
