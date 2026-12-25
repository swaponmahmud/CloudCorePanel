<?php
declare(strict_types=1);

// An address in the inventory is a proposal. Only an explicit action provisions it.
function ccp_mail_status(): array
{
    $status = [
        'ready'=>false, 'accounts'=>[], 'domains'=>[], 'warning'=>'',
        'inventory'=>hosting_query("SELECT e.name FROM hosting_items e
            JOIN hosting_items s ON e.site_id=s.id AND s.kind='websites'
            WHERE e.kind='emails' AND e.archived=0 AND s.archived=0 ORDER BY e.name")
            ->fetchAll(PDO::FETCH_COLUMN),
    ];
    if (!panel_can_manage()) {
        $status['warning']='Connect the managed Ubuntu agent and set up Postfix and Dovecot to provision mailboxes.';
    } elseif (!defined('PASSWORD_ARGON2ID')) {
        $status['warning']='The PHP service needs Argon2id support to create mailbox credentials.';
    } else {
        try {
            $live=panel_agent('mail',['payload'=>['op'=>'status']]);
            $status['accounts']=$live['accounts'];
            $status['domains']=$live['domains'];
            $status['ready']=true;
        } catch (RuntimeException $error) {
            $status['warning']=$error->getMessage();
        }
    }
    return $status;
}

function mail_api(string $action, array $data): array
{
    if (in_array($action,['mail.list','mail.status'],true)) return ccp_mail_status();
    if (!in_array($action,['mail.create','mail.suspend','mail.resume','mail.reset'],true)) {
        throw new RuntimeException('Unknown mail operation.');
    }
    if (!panel_can_manage()) throw new RuntimeException('Mailbox changes need the managed Ubuntu agent.');
    if (($data['confirm']??false)!==true) throw new RuntimeException('Confirm the live mailbox change.');
    $email=strtolower(hosting_string($data,'email',254));
    if (!filter_var($email,FILTER_VALIDATE_EMAIL) ||
        !preg_match('/^[a-z0-9][a-z0-9_.-]{0,63}(?<!\.)@/D',$email)) {
        throw new RuntimeException('Use an email address without plus tags or consecutive dots.');
    }
    if ($action==='mail.create' && !hosting_query("SELECT e.id FROM hosting_items e
        JOIN hosting_items s ON e.site_id=s.id AND s.kind='websites'
        WHERE e.kind='emails' AND e.archived=0 AND s.archived=0 AND e.name=?",
        [$email])->fetchColumn()) {
        throw new RuntimeException('Add the address to Email Accounts on an active website first.');
    }

    $payload=['op'=>substr($action,5),'email'=>$email];
    if ($action!=='mail.suspend') {
        $password=$data['password']??null;
        if (!is_string($password) || strlen($password)<12 || strlen($password)>128 ||
            preg_match('/[\x00-\x1f\x7f]/',$password)) {
            throw new RuntimeException('Choose 12–128 bytes without control characters.');
        }
        if (!defined('PASSWORD_ARGON2ID')) throw new RuntimeException('PHP Argon2id support is required.');
        $payload['digest']=password_hash($password,PASSWORD_ARGON2ID,[
            'memory_cost'=>65536,'time_cost'=>4,'threads'=>1,
        ]);
    }
    $result=panel_agent('mail',['payload'=>$payload]);
    audit($action,$email);
    return $result;
}

