<?php
declare(strict_types=1);

// Only the account session or an admin action can supply a tenant identity.
function reseller_init(): void
{
    static $ready=false;
    if ($ready) return;
    require_once __DIR__.'/hosting.php';
    hosting_db()->exec(<<<'SQL'
        CREATE TABLE IF NOT EXISTS reseller_logins (
            id INTEGER PRIMARY KEY REFERENCES hosting_items(id),
            username TEXT UNIQUE NOT NULL COLLATE NOCASE,
            password TEXT NOT NULL,
            quota INTEGER NOT NULL CHECK (quota BETWEEN 1 AND 500),
            active INTEGER NOT NULL DEFAULT 1,
            generation INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS reseller_sites (
            site INTEGER PRIMARY KEY REFERENCES hosting_items(id),
            owner INTEGER NOT NULL REFERENCES reseller_logins(id),
            draft TEXT NOT NULL DEFAULT '',
            revision INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS reseller_owner ON reseller_sites(owner);
        CREATE TRIGGER IF NOT EXISTS reseller_archive AFTER UPDATE OF archived ON hosting_items
        WHEN NEW.kind='resellers' AND NEW.archived=1
        BEGIN
            UPDATE reseller_logins SET active=0,generation=generation+1 WHERE id=NEW.id;
        END;
        CREATE TRIGGER IF NOT EXISTS reseller_restore BEFORE UPDATE OF archived ON hosting_items
        WHEN NEW.kind='websites' AND NEW.archived=0 AND OLD.archived=1 AND EXISTS (
            SELECT 1 FROM reseller_sites s JOIN reseller_logins r ON s.owner=r.id WHERE s.site=NEW.id
            AND r.quota <= (SELECT count(*) FROM reseller_sites t JOIN hosting_items i ON i.id=t.site
                           WHERE t.owner=s.owner AND i.archived=0)
        )
        BEGIN
            SELECT RAISE(IGNORE);
        END;
        SQL);
    $ready=true;
}

function reseller_login(string $name): ?array
{
    reseller_init();
    return sql('SELECT r.* FROM reseller_logins r JOIN hosting_items i ON i.id=r.id
        WHERE r.username=? AND r.active=1 AND i.archived=0 AND i.kind=?',[$name,'resellers'])->fetch() ?: null;
}

function reseller_session(): ?array
{
    if (!isset($_SESSION['reseller_id'])) return null;
    reseller_init();
    $account=sql('SELECT r.id,r.username,r.generation,r.quota FROM reseller_logins r JOIN hosting_items i ON i.id=r.id
        WHERE r.id=? AND r.generation=? AND r.active=1 AND i.archived=0 AND i.kind=?',
        [$_SESSION['reseller_id'],$_SESSION['reseller_generation']??0,'resellers'])->fetch();
    if (!$account) {
        $_SESSION=['csrf'=>bin2hex(random_bytes(32)),'seen'=>time()];
        session_regenerate_id(true);
        return null;
    }
    return $account;
}

function reseller_start(array $account): array
{
    session_regenerate_id(true);
    $_SESSION=['reseller_id'=>(int)$account['id'],'reseller_generation'=>(int)$account['generation'],
        'csrf'=>bin2hex(random_bytes(32)),'seen'=>time()];
    return panel_boot();
}

function reseller_usage(int $owner): int
{
    return (int)sql('SELECT count(*) FROM reseller_sites s JOIN hosting_items i ON i.id=s.site
        WHERE s.owner=? AND i.archived=0',[$owner])->fetchColumn();
}

// Called inside the website transaction, after the SQLite write lock has been acquired.
function reseller_assign(int $site,array $account): void
{
    $current=reseller_session();
    if (!$current || $current['id']!==$account['id'] || reseller_usage($current['id']) >= $current['quota']) {
        throw new RuntimeException('Website limit reached or access changed. Ask the administrator to review your plan.');
    }
    sql('INSERT INTO reseller_sites(site,owner) VALUES(?,?)',[$site,$account['id']]);
}

function reseller_draft(int $id,?int $owner): array
{
    $row=sql("SELECT s.site,s.owner,s.draft,s.revision,i.name FROM reseller_sites s
        JOIN hosting_items i ON i.id=s.site WHERE i.kind='websites' AND i.archived=0 AND s.site=?
        AND s.owner=coalesce(?,s.owner)",[$id,$owner])->fetch();
    if (!$row) throw new RuntimeException('This website is unavailable.');
    return $row;
}

function reseller_api(string $action,array $data): array
{
    reseller_init();
    if ($action==='reseller.list') {
        $items=sql("SELECT i.id,i.name,i.label,r.username,r.quota,r.active FROM hosting_items i
            LEFT JOIN reseller_logins r ON i.id=r.id WHERE i.kind='resellers' AND i.archived=0 ORDER BY i.name")->fetchAll();
        $sites=sql("SELECT s.owner,s.site,i.name,s.revision FROM reseller_sites s JOIN hosting_items i ON i.id=s.site
            WHERE i.archived=0 ORDER BY i.name")->fetchAll();
        return compact('items','sites');
    }
    $id=hosting_number($data,'id');
    if ($action==='reseller.review') return reseller_draft($id,null);
    if ($action==='reseller.import') {
        $draft=reseller_draft($id,null);
        if (hosting_number($data,'revision')!==(int)$draft['revision']) throw new RuntimeException('Draft changed. Review the new revision.');
        $path='sites/'.$draft['name'];
        files_ensure_dir($path);
        files_api('files.create',['path'=>$path,'name'=>'index.html','content'=>$draft['draft']]);
        audit('Reseller draft imported',$draft['name'].' / revision '.$draft['revision']);
        return ['path'=>$path];
    }
    $item=hosting_item($id,'resellers');
    $existing=sql('SELECT id,username,quota,active FROM reseller_logins WHERE id=?',[$id])->fetch();
    if ($action==='reseller.provision' && !$existing) {
        $username=strtolower(hosting_string($data,'username',32));
        if (!preg_match('/^[a-z0-9][a-z0-9_.-]{2,31}$/D',$username) ||
            strcasecmp($username,panel_admin()['username'])===0) {
            throw new RuntimeException('Choose a different login with 3–32 letters, numbers, dots, underscores or hyphens.');
        }
        $hash=password_for((string)($data['password']??''));
        if (!sql('INSERT INTO reseller_logins(id,username,password,quota) SELECT id,?,?,? FROM hosting_items
            WHERE id=? AND archived=0 ON CONFLICT DO NOTHING',[$username,$hash,hosting_number($data,'quota',1,500),$id])->rowCount()) {
            throw new RuntimeException('Account or login name unavailable. Refresh and try another login.');
        }
    } elseif ($existing && $action==='reseller.quota') {
        $quota=hosting_number($data,'quota',1,500);
        if (!sql('UPDATE reseller_logins SET quota=? WHERE id=? AND CAST(? AS INTEGER)>=(SELECT count(*) FROM reseller_sites s
            JOIN hosting_items i ON i.id=s.site WHERE i.archived=0 AND owner=?)',[$quota,$id,$quota,$id])->rowCount()) {
            throw new RuntimeException('Quota cannot be below the active website count.');
        }
    } elseif ($existing && $action==='reseller.reset') {
        sql('UPDATE reseller_logins SET password=?,generation=generation+1 WHERE id=?',[password_for((string)($data['password']??'')),$id]);
    } elseif ($existing && in_array($action,['reseller.suspend','reseller.resume'],true)) {
        $state=(int)($action==='reseller.resume');
        if (!sql('UPDATE reseller_logins SET active=?,generation=generation+1 WHERE id=? AND active<>? AND
            EXISTS (SELECT 1 FROM hosting_items WHERE id=? AND archived=0)',[$state,$id,$state,$id])->rowCount()) {
            throw new RuntimeException('Account status changed. Refresh and try again.');
        }
    } else throw new RuntimeException('This account operation is unavailable.');
    audit($action,$item['name'].' / '.($existing['username']??$username));
    return ['id'=>$id];
}

function partner_api(array $account,string $action,array $data): array
{
    $owner=(int)$account['id'];
    $name=$account['username'];
    if ($action==='partner.home') {
        $sites=sql("SELECT i.id,i.name,s.revision,(SELECT count(*) FROM hosting_records r WHERE r.site_id=i.id) AS records
            FROM reseller_sites s JOIN hosting_items i ON s.site=i.id WHERE s.owner=? AND i.archived=0 AND i.kind='websites'
            ORDER BY i.id DESC",[$owner])->fetchAll();
        return ['username'=>$name,'quota'=>$account['quota'],'sites'=>$sites];
    }
    if ($action==='partner.password') {
        $row=reseller_login($name);
        if (!$row || !password_verify((string)($data['password']??''),$row['password'])) throw new RuntimeException('Current password is incorrect.');
        $hash=password_for((string)($data['newPassword']??''));
        if (!sql('UPDATE reseller_logins SET password=?,generation=generation+1 WHERE id=? AND active=1 AND generation=?',
            [$hash,$owner,$account['generation']])->rowCount()) throw new RuntimeException('Sign in again.');
        audit('Reseller password changed',$name);
        $account['generation']++;
        return reseller_start($account);
    }
    if ($action==='partner.create') {
        $site=hosting_create(['section'=>'websites','name'=>$data['name']??'','label'=>'Reseller / '.$name],$account);
        audit('Reseller website created',$name.' / '.$site['name']);
        return $site;
    }
    $id=hosting_number($data,'id');
    $draft=reseller_draft($id,$owner);
    if ($action==='partner.draft') return $draft;
    if ($action==='partner.save') {
        $text=$data['draft']??null;
        if (!is_string($text) || strlen($text)>131072 || str_contains($text,"\0") || trim($text)==='') throw new RuntimeException('Enter an HTML document up to 128 KB.');
        $revision=hosting_number($data,'revision',0);
        if (!sql('UPDATE reseller_sites SET draft=?,revision=revision+1 WHERE owner=? AND site=? AND revision=?
                AND EXISTS (SELECT 1 FROM reseller_logins r JOIN hosting_items i ON r.id=i.id
                    WHERE r.id=reseller_sites.owner AND r.active=1 AND i.archived=0 AND r.generation=?)
                AND EXISTS (SELECT 1 FROM hosting_items w WHERE w.id=reseller_sites.site AND w.archived=0)',
                [$text,$owner,$id,$revision,$account['generation']])->rowCount()) throw new RuntimeException('Draft or access changed. Reopen this website.');
        audit('Reseller draft saved',$name.' / '.$draft['name']);
        return ['revision'=>$revision+1];
    }
    $operation=match($action) {
        'partner.records'=>'hosting.records','partner.saveRecord'=>'hosting.saveRecord',
        'partner.deleteRecord'=>'hosting.deleteRecord','partner.export'=>'hosting.export',
        default=>throw new RuntimeException('This operation is unavailable.'),
    };
    return hosting_dns($operation,$data,$account);
}
