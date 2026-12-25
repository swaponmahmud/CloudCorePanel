<?php
declare(strict_types=1);

/**
 * Public software only. Keys stay stable for existing pins, private installation
 * receipts and jobs. They are never used as display labels or commands.
 */
function store_catalog(): array
{
    $apps=[];
    $add=static function(string $id,string $name,string $category,string $publisher,string $description,
        ?string $ubuntu,string $note='',?string $windows=null,?string $jammy=null) use (&$apps): void {
        $platforms=[];
        if ($windows!==null) $platforms[]='Windows';
        if ($ubuntu!==null || $jammy!==null) $platforms[]='Ubuntu';
        $releases=array_filter(['noble'=>$ubuntu,'jammy'=>$jammy??$ubuntu]);
        if (in_array($id,['php-83','nginx-firewall'],true)) unset($releases['jammy']);
        $apps[]=compact('id','name','category','publisher','description','note','platforms','releases','windows')
            + ['kind'=>'package'];
    };

    $add('nginx','Nginx','Web','NGINX','Serve websites, cache responses and proxy requests to applications.',
        'nginx','Review existing listeners on ports 80 and 443.',null,'nginx-core');
    $add('apache','Apache HTTP Server','Web','Apache Software Foundation','Host websites with virtual hosts and Apache modules.',
        'apache2','Review ports 80 and 443 before starting Apache.');
    $add('mariadb','MariaDB Server','Databases','MariaDB','Run a relational database server with MySQL-compatible clients.',
        'mariadb-server','Back up existing databases before upgrading.',null,'mariadb-server-10.6');
    $add('postgresql','PostgreSQL','Databases','PostgreSQL Global Development Group','Store relational data and run SQL queries.',
        'postgresql-16','Ubuntu 22.04 provides PostgreSQL 14 and Ubuntu 24.04 provides PostgreSQL 16.',null,'postgresql-14');
    $add('redis','Redis Server','Databases','Redis','Cache data and serve in-memory data structures.',
        'redis-server','Use a private listener and restrict client access.');
    $add('memcached','Memcached','Databases','Memcached','Cache application data in memory to reduce database traffic.',
        'memcached','Limit network access to trusted application hosts.');
    $add('rabbitmq','RabbitMQ','Databases','RabbitMQ','Queue messages between applications and background workers.',
        'rabbitmq-server','Set up access permissions before connecting clients.');
    $add('phpmyadmin','phpMyAdmin','Databases','phpMyAdmin','Manage MariaDB and MySQL from a browser.',
        'phpmyadmin','Configure private web access and a database login separately.');
    $add('nodejs','Node.js','Web','OpenJS Foundation','Run JavaScript applications and command-line utilities.',
        'nodejs','The Ubuntu package follows the host distribution. Windows uses a portable LTS release.','https://nodejs.org/en/download');
    $add('python-manager','Python','Tools','Python Software Foundation','Use Python for scripting and application development.',
        'python3.12-venv','Adds the standard virtual environment module for the system Python.',
        'https://www.python.org/downloads/windows/','python3.10-venv');
    $add('java','OpenJDK 17','Tools','OpenJDK','Run Java applications without a desktop environment.',
        'openjdk-17-jre-headless','This is the headless runtime. It does not include a compiler.');
    foreach (['8.6','8.5','8.4','8.3','8.2','8.1'] as $version) {
        $id='php-'.str_replace('.','',$version);
        $add($id,"PHP $version",'PHP','PHP','Run PHP scripts or process requests through FastCGI.',
            $version==='8.3'?'php8.3-fpm':null,
            match($version) {
                '8.1'=>'PHP-FPM for Ubuntu 22.04. Check distribution support for this older branch.',
                '8.3'=>'PHP-FPM for Ubuntu 24.04. Set up a pool and web server separately.',
                default=>'Portable Windows x64 thread-safe runtime.'
            },
            $version==='8.1'?null:'https://www.php.net/downloads.php',
            $version==='8.1'?'php8.1-fpm':null);
    }
    $add('google-drive','rclone','Backup','rclone','Copy or sync files between local folders and remote storage.',
        'rclone','Local copies work without an account. Remote storage can require separate credentials.','https://rclone.org/downloads/');
    $add('s3-storage','s3cmd','Backup','S3 Tools','Manage objects and buckets on an S3-compatible server.',
        's3cmd','Configure your own storage endpoint and credentials.');
    $add('migration','rsync','Backup','Samba Team','Synchronize changed files between directories or hosts.',
        'rsync','Review source and destination paths before syncing.');
    $add('ftp-storage','lftp','Backup','lftp','Transfer files between hosts using FTP, FTPS or SFTP.',
        'lftp','Use encrypted connections when transferring credentials.');
    $add('pure-ftpd','Pure-FTPd','Network','Pure-FTPd','Provide FTP and FTPS file transfers.',
        'pure-ftpd','Configure TLS and access policies separately.');
    $add('ddns','ddclient','Network','ddclient','Publish address changes to a dynamic DNS server.',
        'ddclient','Set the DNS endpoint and credentials for your zone.');
    $add('log-analyzer','GoAccess','Web','GoAccess','Analyze web server access logs and generate traffic reports.',
        'goaccess','Select the log format used by your server.');
    $add('log-cleanup','logrotate','Tools','logrotate','Rotate, compress and retain logs on a schedule.',
        'logrotate','Check existing policies before changing retention.');
    $add('ffmpeg','FFmpeg','Tools','FFmpeg','Convert, inspect and process audio and video files.','ffmpeg');
    $add('supervisor','Supervisor','Tools','Supervisor','Run and monitor background services.',
        'supervisor','Configure each application and its service account separately.');
    $add('php-guardian','Monit','Tools','Monit','Monitor processes, files and service availability.',
        'monit','Configure checks and notification rules separately.');
    $add('linux-tools','htop','Tools','htop','Inspect running processes and resource use in a terminal.','htop');
    $add('benchmark','sysbench','Tools','sysbench','Benchmark CPU, memory and database workloads.',
        'sysbench','Installation does not start a benchmark.');
    $add('server-benchmark','stress-ng','Tools','stress-ng','Test system behavior under controlled resource load.',
        'stress-ng','Installation does not start a stress test.');
    $add('webhook','webhook','Tools','adnanh','Receive HTTP events and dispatch configured actions.',
        'webhook','Set up authenticated hooks and restrict network access.');
    $add('fail2ban','Fail2ban','Security','Fail2ban','Detect repeated login failures and block offending addresses.',
        'fail2ban','Review exclusions and SSH access before enabling rules.');
    $add('intrusion-detection','AIDE','Security','AIDE','Check files for changes against a local integrity baseline.',
        'aide','Prepare a trusted baseline before running checks.');
    $add('clamav','ClamAV','Security','ClamAV','Scan files with the ClamAV command-line scanner.',
        'clamav','Update signatures before scanning.');
    $add('anti-spam','Apache SpamAssassin','Security','Apache Software Foundation','Classify unwanted mail using configurable rules.',
        'spamassassin','Connect the filter to your mail service separately.');
    $add('nginx-firewall','ModSecurity for Nginx','Security','OWASP','Inspect HTTP requests using the Nginx connector for ModSecurity.',
        'libnginx-mod-http-modsecurity','Ubuntu 24.04 requires a compatible Nginx installation. Review rules before enforcement.');
    return $apps;
}
