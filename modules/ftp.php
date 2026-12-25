<?php
declare(strict_types=1);

// The FTP directory supplies names, never filesystem paths, UIDs or shell options.
function ccp_ftps_inventory(): array
{
    $items = [];
    $query = hosting_query("SELECT f.name,f.archived,w.name AS domain,w.archived AS parent_archived
        FROM hosting_items f LEFT JOIN hosting_items w ON f.site_id=w.id AND w.kind='websites'
        WHERE f.kind='ftp' ORDER BY f.name");
    foreach ($query as $row) {
        $name = $row['name'];
        $active = !$row['archived'] && $row['domain'] && !$row['parent_archived']
            && str_ends_with($name, '@' . $row['domain']);
        $items[$name] = ['name'=>$name, 'current'=>(bool)$active, 'enabled'=>null,
            'eligible'=>$active && strlen($name) <= 127];
    }
    return $items;
}

function ftp_api(string $action, array $data): array
{
    if ($action === 'ftp.list') {
        $items = ccp_ftps_inventory();
        $ready = false;
        $message = 'Connect the managed Ubuntu agent and configure the FTPS service using FTP.md.';
        if (panel_can_manage()) {
            try {
                $result = panel_agent('ftp', ['payload'=>['op'=>'list']]);
                if (!is_array($result['accounts'] ?? null)) {
                    throw new RuntimeException('Update the installed FTPS helper.');
                }
                foreach ($result['accounts'] as $account) {
                    $name = $account['name'];
                    $items[$name] ??= ['name'=>$name, 'current'=>false, 'eligible'=>false];
                    $items[$name]['enabled'] = (bool)$account['enabled'];
                }
                $ready = true;
                $message = '';
            } catch (RuntimeException $e) {
                $message = $e->getMessage();
            }
        }
        return ['ready'=>$ready, 'message'=>$message, 'accounts'=>array_values($items)];
    }
    if (!in_array($action, ['ftp.create','ftp.reset','ftp.suspend','ftp.resume'], true)) {
        throw new RuntimeException('Unknown FTPS operation.');
    }
    if (!panel_can_manage()) {
        throw new RuntimeException('FTPS changes require the managed Ubuntu agent.');
    }
    $name = hosting_string($data, 'name', 127);
    $op = substr($action, 4);
    if (($data['confirmed'] ?? null) !== true || $name === '') {
        throw new RuntimeException('Confirm this FTPS change first.');
    }
    // Even an archived or orphaned account must remain suspendable.
    if ($op !== 'suspend' && !(ccp_ftps_inventory()[$name]['eligible'] ?? false)) {
        throw new RuntimeException('Choose a current FTP account linked to an active website.');
    }
    $request = ['op'=>$op, 'name'=>$name];
    if ($op === 'create' || $op === 'reset') {
        if (!is_string($data['password'] ?? null) || !preg_match('/^[!-~]{12,72}$/D', $data['password'])) {
            throw new RuntimeException('Use 12-72 printable ASCII characters without spaces.');
        }
        $request['password'] = $data['password'];
    }
    $result = panel_agent('ftp', ['payload'=>$request]);
    if (($result['name'] ?? null) !== $name || ($result['enabled'] ?? null) !== ($op !== 'suspend')) {
        throw new RuntimeException('Refresh to verify the FTPS account status.');
    }
    audit($action, $name);
    return ['name'=>$name, 'enabled'=>$result['enabled']];
}
