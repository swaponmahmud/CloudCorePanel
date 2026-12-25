<?php
declare(strict_types=1);

/** Only the server process can select a token, account or zone. */
final class CcpCloudflare
{
    private string $account;
    private string $zoneId;
    private string $token;
    private bool $write;
    private const EDITABLE = ['A','AAAA','CNAME','MX','TXT'];
    private const PAGE_SIZE = 20;

    public function __construct(private readonly ?Closure $transport = null)
    {
        $this->account = strtolower(trim((string)getenv('CCP_CF_ACCOUNT_ID',true)));
        $this->zoneId = strtolower(trim((string)getenv('CCP_CF_ZONE_ID',true)));
        $this->token = trim((string)getenv('CCP_CF_API_TOKEN',true));
        $this->write = getenv('CCP_CF_WRITE',true)==='1';
    }

    private static function validId(string $id): bool
    {
        return (bool)preg_match('/^[a-f0-9]{32}$/D',$id);
    }

    private function setup(): array
    {
        $missing = [];
        if (!self::validId($this->account)) $missing[]='CCP_CF_ACCOUNT_ID';
        if (!self::validId($this->zoneId)) $missing[]='CCP_CF_ZONE_ID';
        if (!preg_match('/^[a-zA-Z0-9_.~+\/=-]{20,512}$/D',$this->token)) $missing[]='CCP_CF_API_TOKEN';
        if (!$this->transport && !function_exists('curl_init')) $missing[]='PHP cURL';
        return $missing;
    }

    /** Fixed API origin, no redirects, bounded input and no raw API messages in errors. */
    private function send(string $verb, string $path, ?array $payload): array
    {
        $ch = curl_init('https://api.cloudflare.com/client/v4'.$path);
        if (!$ch) throw new RuntimeException('Could not open a Cloudflare connection.');
        $bytes = '';
        $opts = [
            CURLOPT_CUSTOMREQUEST=>$verb, CURLOPT_FOLLOWLOCATION=>false,
            CURLOPT_SSL_VERIFYPEER=>true, CURLOPT_SSL_VERIFYHOST=>2,
            CURLOPT_CONNECTTIMEOUT=>3, CURLOPT_TIMEOUT=>5,
            CURLOPT_HTTPHEADER=>['Authorization: Bearer '.$this->token, 'Accept: application/json', 'Content-Type: application/json'],
            CURLOPT_WRITEFUNCTION=>static function ($curl,string $chunk) use (&$bytes): int {
                if (strlen($bytes)+strlen($chunk)>2097152) return 0;
                $bytes.=$chunk;
                return strlen($chunk);
            }
        ];
        if ($payload!==null) $opts[CURLOPT_POSTFIELDS]=json_encode($payload,JSON_THROW_ON_ERROR);
        if (!curl_setopt_array($ch,$opts) || curl_exec($ch)===false) {
            throw new RuntimeException('Cloudflare connection failed. Check TLS and connectivity, then refresh before retrying.');
        }
        return [(int)curl_getinfo($ch,CURLINFO_RESPONSE_CODE),json_decode($bytes,true,32)];
    }

    private function request(string $verb,string $path,?array $payload=null): array
    {
        [$http,$json]=$this->transport ? ($this->transport)($verb,$path,$payload) : $this->send($verb,$path,$payload);
        if ($http<200 || $http>=300 || ($json['success']??false)!==true || !is_array($json['result']??null)) {
            $code=$json['errors'][0]['code']??null;
            $help=match ($http) {
                401,403=>'Check your API token, resource scope and permissions.',
                404=>'Check your account, zone and record, then refresh.',
                409=>'Refresh and check for conflicting names.',
                429=>'Rate limit reached. Try again later.',
                default=>'Check Cloudflare before retrying.'
            };
            throw new RuntimeException('Cloudflare request failed (HTTP '.(int)$http.(is_int($code)?', code '.$code:'').'). '.$help);
        }
        return $json;
    }

    private function zone(): array
    {
        $z=$this->request('GET','/zones/'.$this->zoneId)['result'];
        if (($z['id']??'')!==$this->zoneId || ($z['account']['id']??'')!==$this->account ||
            !filter_var($z['name']??'',FILTER_VALIDATE_DOMAIN,FILTER_FLAG_HOSTNAME)) {
            throw new RuntimeException('The configured zone does not match the selected account.');
        }
        return ['name'=>strtolower($z['name']),'status'=>(string)($z['status']??'unknown')];
    }

    private function dnsPath():string {return '/zones/'.$this->zoneId.'/dns_records';}
    private function tunnelPath():string {return '/accounts/'.$this->account.'/cfd_tunnel';}

    private function record(array $r): array
    {
        $row=array_intersect_key($r,array_flip(['id','name','type','content','ttl','priority','proxied','modified_on']));
        $row['editable']=$this->write && self::validId($row['id']??'') && !empty($row['modified_on'])
            && in_array($row['type']??'',self::EDITABLE,true) && !str_contains($row['name']??'','*')
            && !$this->panelHost($row['name']??'');
        return $row;
    }

    private function listing(bool $dns,array $data): array
    {
        $page=filter_var($data['page']??1,FILTER_VALIDATE_INT,['options'=>['min_range'=>1,'max_range'=>100000]]);
        if (!$page) throw new RuntimeException('Invalid page.');
        $query=['page'=>$page,'per_page'=>self::PAGE_SIZE];
        if ($dns) {
            $search=trim((string)($data['search']??''));
            if ($search!=='' && !preg_match('/^[a-zA-Z0-9*._-]{1,253}$/D',$search)) throw new RuntimeException('Enter part of a DNS name.');
            if ($search!=='') $query['name.contains']=$search;
        } else $query['is_deleted']='false';
        $json=$this->request('GET',($dns?$this->dnsPath():$this->tunnelPath()).'?'.http_build_query($query));
        $items=[];
        foreach ($json['result'] as $r) {
            if (!is_array($r)) throw new RuntimeException('Unexpected Cloudflare response.');
            $items[]=$dns ? $this->record($r) : array_intersect_key($r,array_flip(['id','name','status','remote_config']));
        }
        $total=$json['result_info']['total_count']??null;
        $more=$total===null ? count($items)===self::PAGE_SIZE : $page*self::PAGE_SIZE<(int)$total;
        return ['items'=>$items,'page'=>$page,'more'=>$more,'total'=>$total===null?null:(int)$total];
    }

    private function panelHost(string $name): bool
    {
        $host=explode(':',strtolower((string)getenv('CCP_HOST')),2)[0];
        return $host!=='' && strtolower($name)===rtrim($host,'.');
    }

    private function hostname(string $name,string $zone,bool $txt=false): string
    {
        $name=strtolower(trim($name));
        if ($name==='@') $name=$zone;
        if ($name!==$zone && !str_ends_with($name,'.'.$zone)) throw new RuntimeException('Use @ or a full hostname in '.$zone.'.');
        if (!filter_var($txt?str_replace('_','a',$name):$name,FILTER_VALIDATE_DOMAIN,FILTER_FLAG_HOSTNAME) ||
            strlen($name)>253 || $this->panelHost($name)) throw new RuntimeException('Use a valid hostname other than the panel address.');
        return $name;
    }

    private function sameName(string $name): array
    {
        $json=$this->request('GET',$this->dnsPath().'?'.http_build_query(['name'=>$name,'per_page'=>100]));
        $rows=$json['result'];
        if (!array_is_list($rows) || ($json['result_info']['total_count']??count($rows))!=count($rows) || count($rows)>=100)
            throw new RuntimeException('Could not verify every record for this name. Review it in Cloudflare.');
        foreach ($rows as $r) if (strtolower($r['name']??'')!==$name)
            throw new RuntimeException('Cloudflare did not return an exact name match.');
        return $rows;
    }

    private function saveRecord(array $data,string $zone,bool $edit): array
    {
        $type=$data['type']??'';
        if (!in_array($type,self::EDITABLE,true)) throw new RuntimeException('Unsupported record type.');
        $name=$this->hostname((string)($data['name']??''),$zone,$type==='TXT');
        $value=(string)($data['content']??'');
        if ($type!=='TXT') $value=trim($value);
        if (in_array($type,['MX','CNAME'],true)) $value=strtolower(rtrim($value,'.'));
        $valid=match ($type) {
            'A'=>filter_var($value,FILTER_VALIDATE_IP,FILTER_FLAG_IPV4),
            'AAAA'=>filter_var($value,FILTER_VALIDATE_IP,FILTER_FLAG_IPV6),
            'CNAME','MX'=>filter_var($value,FILTER_VALIDATE_DOMAIN,FILTER_FLAG_HOSTNAME) && str_contains($value,'.')
                && !filter_var($value,FILTER_VALIDATE_IP) && ($type!=='CNAME' || $value!==$name),
            'TXT'=>trim($value)!=='' && strlen($value)<=2048 && !preg_match('/[\x00-\x1f\x7f]/',$value)
        };
        if (!$valid) throw new RuntimeException("Invalid $type value.");
        $ttl=filter_var($data['ttl']??1,FILTER_VALIDATE_INT);
        if ($ttl!==1 && ($ttl<60 || $ttl>86400)) throw new RuntimeException('Use 1 for auto TTL or 60 to 86400 seconds.');
        $body=['type'=>$type,'name'=>$name,'content'=>$value,'ttl'=>$ttl];
        if ($type==='MX') {
            $priority=filter_var($data['priority']??null,FILTER_VALIDATE_INT);
            if ($priority===false || $priority<0 || $priority>65535) throw new RuntimeException('MX priority must be between 0 and 65535.');
            $body['priority']=$priority;
        }
        if (in_array($type,['A','AAAA','CNAME'],true)) {
            $body['proxied']=($data['proxied']??false)===true;
            if ($body['proxied']) $body['ttl']=1;
        }
        $id=$edit?(string)($data['id']??''):'';
        if ($edit && !self::validId($id)) throw new RuntimeException('Invalid record ID.');
        $matched=false;
        foreach ($this->sameName($name) as $r) {
            if ($edit && ($r['id']??null)===$id) {
                if (!$this->record($r)['editable'] || $r['type']!==$type || $r['modified_on']!==($data['modified_on']??null))
                    throw new RuntimeException('The record changed. Refresh and review it before editing.');
                $matched=true;
                continue;
            }
            $other=$r['type']??'';
            if ($other==='NS' || $other==='CNAME' || $type==='CNAME' ||
                ($other===$type && (($r['content']??null)===$value || $type==='AAAA' && @inet_pton($r['content'])===inet_pton($value))))
                throw new RuntimeException('A duplicate or conflicting record already exists at this name.');
            if (in_array($other,['A','AAAA'],true) && in_array($type,['A','AAAA'],true) && ($r['proxied']??false)!==$body['proxied'])
                throw new RuntimeException('Use the same proxy setting for all address records on this hostname.');
        }
        if ($edit && !$matched) throw new RuntimeException('This record was moved or removed. Refresh first.');
        $this->request($edit?'PATCH':'POST',$this->dnsPath().($edit?'/'.$id:''),$body);
        audit($edit?'Cloudflare DNS updated':'Cloudflare DNS created',"$type $name");
        return ['name'=>$name,'type'=>$type];
    }

    /** A configuration PUT is safe only for a brand new tunnel created by this request. */
    private function createTunnel(array $data,string $zone): array
    {
        $name=trim((string)($data['name']??''));
        if (!preg_match('/^[a-zA-Z][a-zA-Z0-9_-]{2,62}$/D',$name)) throw new RuntimeException('Choose a tunnel name with 3 to 63 letters, numbers, underscores or hyphens, starting with a letter.');
        $host=trim((string)($data['hostname']??''));
        if ($host!=='') {
            $host=$this->hostname($host,$zone);
            if (substr_count($host,'.')!==substr_count($zone,'.')+1) throw new RuntimeException('Use a single subdomain such as www.'.$zone.'.');
            if ($this->sameName($host)) throw new RuntimeException('Choose a hostname with no existing records.');
        }
        $base=$this->tunnelPath();
        $r=$this->request('POST',$base,['name'=>$name,'config_src'=>'cloudflare'])['result'];
        $id=$r['id']??'';
        if (!preg_match('/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/iD',$id) ||
            ($r['account_tag']??$this->account)!==$this->account || ($r['name']??'')!==$name)
            throw new RuntimeException('Check the new tunnel in Cloudflare. No hostname was configured.');
        audit('Cloudflare tunnel created',$name.' '.$id);
        $result=['name'=>$name,'id'=>$id,'hostname'=>null];
        if ($host==='') return $result;
        $stage='ingress';
        try {
            $this->request('PUT',$base.'/'.$id.'/configurations',['config'=>['ingress'=>[
                ['hostname'=>$host,'service'=>'http://127.0.0.1:80'], ['service'=>'http_status:404']
            ]]]);
            $stage='DNS';
            if ($this->sameName($host)) throw new RuntimeException('The selected name is now in use.');
            $this->request('POST',$this->dnsPath(),['type'=>'CNAME','name'=>$host,'content'=>$id.'.cfargotunnel.com','proxied'=>true,'ttl'=>1]);
        } catch (RuntimeException $e) {
            audit('Cloudflare route incomplete',"$name $host ($stage)");
            return $result+['warning'=>"Created $name. Could not confirm $stage. Inspect this tunnel and DNS before retrying. ".$e->getMessage()];
        }
        audit('Cloudflare route created',$name.' '.$host);
        $result['hostname']=$host;
        return $result;
    }

    public function run(string $action,array $data): array
    {
        $missing=$this->setup();
        if ($action==='cloudflare.status') {
            if ($missing) return ['configured'=>false,'missing'=>$missing,'write'=>false];
            return ['configured'=>true,'write'=>$this->write,'zone'=>$this->zone()];
        }
        if ($missing) throw new RuntimeException('Finish the Cloudflare setup first.');
        $list=in_array($action,['cloudflare.dns','cloudflare.tunnels'],true);
        if (!$list) {
            if (!in_array($action,['cloudflare.create','cloudflare.edit','cloudflare.tunnel'],true)) throw new RuntimeException('Unknown Cloudflare action.');
            if (!$this->write || ($data['confirm']??false)!==true) throw new RuntimeException('Cloudflare writes require CCP_CF_WRITE=1 and confirmation.');
        }
        $zone=$this->zone();
        if ($zone['name']!==($data['zone']??'')) throw new RuntimeException('The selected zone changed. Refresh the page.');
        if ($list) return $this->listing($action==='cloudflare.dns',$data);
        if ($zone['status']!=='active') throw new RuntimeException('The Cloudflare zone must be active to apply changes.');
        return $action==='cloudflare.tunnel' ? $this->createTunnel($data,$zone['name']) : $this->saveRecord($data,$zone['name'],$action==='cloudflare.edit');
    }
}

function cloudflare_api(string $action,array $data): array
{
    $cf=new CcpCloudflare();
    if (!in_array($action,['cloudflare.create','cloudflare.edit','cloudflare.tunnel'],true)) return $cf->run($action,$data);
    $lock=@fopen(panel_storage().'/cloudflare.lock','c');
    if (!$lock || !flock($lock,LOCK_EX|LOCK_NB)) throw new RuntimeException('Cloudflare changes are busy. Try again shortly.');
    try {return $cf->run($action,$data);}
    finally {fclose($lock);}
}
