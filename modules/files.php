<?php
declare(strict_types=1);

/**
 * Private storage. Only relative names are accepted. No content is included as
 * PHP, served inline, or placed under a web root. All writers use the same lock.
 */
final class PanelFiles
{
    private const PRIVATE_DIR = '.panel-data';
    private const MAX_FILE = 8 * 1024 * 1024;
    private const MAX_TEXT = 512 * 1024;
    private const MAX_ITEMS = 1000;
    private string $root;
    private string $internal;

    public function __construct()
    {
        $root = rtrim(panel_files_root(), '/\\');
        if ($root === '' || dirname($root) === $root || !self::samePath(dirname($root), realpath(dirname($root)))) {
            throw new RuntimeException('The private storage location is unavailable.');
        }
        foreach ([dirname(__DIR__), $_SERVER['DOCUMENT_ROOT'] ?? ''] as $webRoot) {
            $webRoot = $webRoot === '' ? false : realpath($webRoot);
            if ($webRoot !== false) {
                $prefix = rtrim($webRoot, '/\\') . DIRECTORY_SEPARATOR;
                if (self::samePath(substr($root . DIRECTORY_SEPARATOR, 0, strlen($prefix)), $prefix)) {
                    throw new RuntimeException('File storage must be outside the web root.');
                }
            }
        }
        $this->root = self::directory($root, true);
        $this->internal = self::directory($this->root . DIRECTORY_SEPARATOR . self::PRIVATE_DIR, true);
    }

    private static function samePath(string $expected, string|false $real): bool
    {
        if ($real === false) return false;
        if (DIRECTORY_SEPARATOR === '\\') {
            return strcasecmp(str_replace('/', '\\', $expected), str_replace('/', '\\', $real)) === 0;
        }
        return $expected === $real;
    }

    /** Reject aliases (including Windows junctions), hard links, and device files. */
    private static function inspect(string $path): array
    {
        clearstatcache(true, $path);
        $stat = @lstat($path);
        if (!$stat || is_link($path) || !self::samePath($path, realpath($path))) {
            throw new RuntimeException('Item unavailable. Links are not supported.');
        }
        $type = $stat['mode'] & 0170000;
        if ($type !== 0040000 && ($type !== 0100000 || $stat['nlink'] > 1)) {
            throw new RuntimeException('Only regular files and folders are supported.');
        }
        return ['folder' => $type === 0040000, 'size' => $stat['size'], 'mtime' => $stat['mtime']];
    }

    private static function directory(string $path, bool $create = false): string
    {
        if ($create && !file_exists($path) && !is_link($path)) {
            @mkdir($path, 0700);
        }
        if (!self::inspect($path)['folder']) throw new RuntimeException('A folder is required.');
        return $path;
    }

    private static function name(mixed $name): string
    {
        if (!is_string($name) || $name === '' || strlen($name) > 180 || !preg_match('//u', $name)
            || preg_match('/[\x00-\x1f\x7f\\\\\/:*?"<>|\x{202A}-\x{202E}\x{2066}-\x{2069}]/u', $name)
            || $name[0] === ' ' || str_ends_with($name, '.') || str_ends_with($name, ' ')
            || strcasecmp($name, self::PRIVATE_DIR) === 0
            || preg_match('/^(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9¹²³]) *(?:\.|$)/iu', $name)) {
            throw new RuntimeException('Choose a valid name without reserved characters, trailing dots or spaces.');
        }
        return $name;
    }

    private static function parts(mixed $path): array
    {
        if (!is_string($path) || strlen($path) > 1500 || substr_count($path, '/') > 31) {
            throw new RuntimeException('Invalid workspace path or too many nested folders.');
        }
        return $path === '' ? [] : array_map([self::class, 'name'], explode('/', $path));
    }

    private static function join(string $folder, string $name): string
    {
        $path = $folder === '' ? $name : $folder . '/' . $name;
        self::parts($path);
        return $path;
    }

    private static function entries(string $dir): array
    {
        $names = @scandir($dir, SCANDIR_SORT_NONE);
        if ($names === false) throw new RuntimeException('Could not read the folder.');
        return array_values(array_diff($names, ['.', '..', self::PRIVATE_DIR]));
    }

    private function folder(mixed $path, bool $create = false): string
    {
        $dir = $this->root;
        foreach (self::parts($path) as $name) {
            $names = self::entries($dir);
            if (!in_array($name, $names, true)) {
                if (!$create) throw new RuntimeException('Folder not found. Return to Files and try again.');
                self::available($dir, $name, true);
            }
            $dir = self::directory($dir . DIRECTORY_SEPARATOR . $name, $create);
        }
        return $dir;
    }

    private static function available(string $dir, string $name, bool $new): string
    {
        $file = $dir . DIRECTORY_SEPARATOR . self::name($name);
        if (file_exists($file) || is_link($file) || @lstat($file) !== false) {
            throw new RuntimeException('An item with this name already exists. Rename it first.');
        }
        if ($new && count(self::entries($dir)) >= self::MAX_ITEMS) {
            throw new RuntimeException('This folder is full. Move files to another folder first.');
        }
        return $file;
    }

    private function item(mixed $path): array
    {
        $parts = self::parts($path);
        if (!$parts) throw new RuntimeException('Select a file or folder.');
        $name = array_pop($parts);
        $parent = implode('/', $parts);
        $dir = $this->folder($parent);
        if (!in_array($name, self::entries($dir), true)) throw new RuntimeException('Item no longer exists.');
        $file = $dir . DIRECTORY_SEPARATOR . $name;
        return compact('file', 'dir', 'parent', 'name') + self::inspect($file);
    }

    private static function iniBytes(string $key): int
    {
        $value = trim((string)ini_get($key));
        if (function_exists('ini_parse_quantity')) return ini_parse_quantity($value);
        // Ubuntu 22.04 ships PHP 8.1. Accept ordinary decimal sizes in php.ini.
        if (!preg_match('/^([0-9]+)\s*([kmg]?)$/iD', $value, $parts)) return 1;
        $factor = ['' => 1, 'K' => 1024, 'M' => 1048576, 'G' => 1073741824][strtoupper($parts[2])];
        return min((int)$parts[1], intdiv(PHP_INT_MAX, $factor)) * $factor;
    }

    private static function uploadLimit(): int
    {
        $file = self::iniBytes('upload_max_filesize');
        $post = self::iniBytes('post_max_size');
        return ini_get('file_uploads')
            ? min(self::MAX_FILE, $file > 0 ? $file : self::MAX_FILE, $post > 0 ? max(0, $post - 16384) : self::MAX_FILE)
            : 0;
    }

    private function listing(mixed $path): array
    {
        $dir = $this->folder($path);
        $items = [];
        $skipped = 0;
        foreach (self::entries($dir) as $name) {
            try {
                self::name($name);
                $info = self::inspect($dir . DIRECTORY_SEPARATOR . $name);
                $items[] = ['name' => $name, 'path' => self::join($path, $name)] + $info;
            } catch (RuntimeException) {
                ++$skipped;
            }
        }
        return compact('path', 'items', 'skipped') + [
            'uploadLimit' => self::uploadLimit(), 'downloadLimit' => self::MAX_FILE, 'editLimit' => self::MAX_TEXT
        ];
    }

    private static function bytes(string $file, int $limit): string
    {
        $info = self::inspect($file);
        if ($info['folder'] || $info['size'] > $limit) throw new RuntimeException('This item exceeds the file size limit.');
        $content = @file_get_contents($file, false, null, 0, $limit + 1);
        if ($content === false || strlen($content) !== $info['size']) throw new RuntimeException('Could not read the file.');
        return $content;
    }

    private static function text(mixed $content): string
    {
        if (!is_string($content) || strlen($content) > self::MAX_TEXT
            || str_contains($content, "\0") || !preg_match('//u', $content)) {
            throw new RuntimeException('The editor accepts UTF-8 text files up to 512 KB. Use Download for other files.');
        }
        return $content;
    }

    /** Stage first so a full disk or broken upload cannot truncate existing work. */
    private function write(string $file, string $content): void
    {
        $stage = $this->internal . DIRECTORY_SEPARATOR . bin2hex(random_bytes(16));
        $handle = @fopen($stage, 'xb');
        if (!$handle) throw new RuntimeException('Cannot create a temporary file.');
        try {
            @chmod($stage, 0600);
            $ok = @fwrite($handle, $content) === strlen($content) && @fflush($handle);
            fclose($handle);
            if (!$ok || !@rename($stage, $file)) throw new RuntimeException('Could not write file. Check free space and permissions.');
        } finally {
            if (is_resource($handle)) fclose($handle);
            if (file_exists($stage)) @unlink($stage);
        }
    }

    private function create(mixed $path, array $data, bool $upload): array
    {
        $dir = $this->folder($path);
        if ($upload) {
            $file = $_FILES['file'] ?? null;
            if (!is_array($file) || ($file['error'] ?? null) !== UPLOAD_ERR_OK
                || !is_string($file['tmp_name']) || !is_uploaded_file($file['tmp_name'])) {
                throw new RuntimeException('Upload failed. Check the file size and try again.');
            }
            $name = self::name($file['name']);
            $content = self::bytes($file['tmp_name'], self::uploadLimit());
            $kind = 'file';
        } else {
            $name = self::name($data['name'] ?? '');
            $kind = $data['kind'] ?? 'file';
            $content = self::text($data['content'] ?? '');
        }
        $relative = self::join($path, $name);
        $target = self::available($dir, $name, true);
        if ($kind === 'folder') {
            self::directory($target, true);
        } elseif ($kind === 'file') {
            $this->write($target, $content);
        } else {
            throw new RuntimeException('Unknown file type.');
        }
        audit($upload ? 'files.upload' : 'files.create', $relative);
        return ['path' => $relative];
    }

    private function trashDir(): string
    {
        return self::directory($this->internal . DIRECTORY_SEPARATOR . 'trash', true);
    }

    private function trash(array $item, string $path): array
    {
        $id = bin2hex(random_bytes(16));
        $record = self::directory($this->trashDir() . DIRECTORY_SEPARATOR . $id, true);
        $manifest = $record . DIRECTORY_SEPARATOR . 'origin.json';
        try {
            $this->write($manifest, json_encode(['path' => $path, 'mtime' => time()], JSON_THROW_ON_ERROR));
            if (!@rename($item['file'], $record . DIRECTORY_SEPARATOR . 'item')) {
                throw new RuntimeException('The item could not be moved to Trash.');
            }
        } catch (Throwable $e) {
            @unlink($manifest);
            @rmdir($record);
            throw $e;
        }
        audit('files.trash', $path);
        return compact('id');
    }

    private function record(mixed $id): array
    {
        if (!is_string($id) || !preg_match('/^[a-f0-9]{32}$/D', $id)) throw new RuntimeException('Unknown Trash item.');
        $record = self::directory($this->trashDir() . DIRECTORY_SEPARATOR . $id);
        $info = self::inspect($record . DIRECTORY_SEPARATOR . 'item');
        $meta = json_decode(self::bytes($record . DIRECTORY_SEPARATOR . 'origin.json', 16384), true);
        $path = $meta['path'] ?? '';
        $parts = self::parts($path);
        if (!$parts) throw new RuntimeException('Trash record unavailable.');
        return ['id' => $id, 'path' => $path, 'name' => end($parts), 'mtime' => (int)($meta['mtime'] ?? 0)] + $info;
    }

    private function restore(mixed $id): array
    {
        $meta = $this->record($id);
        $parts = self::parts($meta['path']);
        $name = array_pop($parts);
        $dir = $this->folder(implode('/', $parts));
        $target = self::available($dir, $name, true);
        $record = $this->trashDir() . DIRECTORY_SEPARATOR . $id;
        if (!@rename($record . DIRECTORY_SEPARATOR . 'item', $target)) throw new RuntimeException('Could not restore the item.');
        @unlink($record . DIRECTORY_SEPARATOR . 'origin.json');
        @rmdir($record);
        audit('files.restore', $meta['path']);
        return ['path' => $meta['path']];
    }

    private function dispatch(string $action, array $data): array
    {
        $path = $data['path'] ?? '';
        switch ($action) {
            case 'files.list': return $this->listing($path);
            case 'files.create':
            case 'files.upload': return $this->create($path, $data, $action === 'files.upload');
            case 'files.restore': return $this->restore($data['id'] ?? '');
            case 'files.trashed':
                $items = [];
                $skipped = 0;
                foreach (self::entries($this->trashDir()) as $id) {
                    try {
                        $items[] = $this->record($id);
                    } catch (RuntimeException) {
                        ++$skipped;
                    }
                }
                return compact('items', 'skipped');
        }
        $item = $this->item($path);
        switch ($action) {
            case 'files.trash': return $this->trash($item, $path);
            case 'files.rename':
                $name = self::name($data['name'] ?? '');
                $relative = self::join($item['parent'], $name);
                if ($relative !== $path) {
                    $target = self::available($item['dir'], $name, false);
                    if (!@rename($item['file'], $target)) throw new RuntimeException('Cannot rename this item.');
                    audit('files.rename', $path . ' → ' . $relative);
                }
                return ['path' => $relative];
            case 'files.download':
                return ['name' => $item['name'], 'base64' => base64_encode(self::bytes($item['file'], self::MAX_FILE))];
            case 'files.read':
                $content = self::text(self::bytes($item['file'], self::MAX_TEXT));
                return ['content' => $content, 'version' => hash('sha256', $content)];
            case 'files.save':
                $old = self::bytes($item['file'], self::MAX_TEXT);
                if (($data['version'] ?? null) !== hash('sha256', $old)) {
                    throw new RuntimeException('The file has changed. Copy your edits and reopen the latest version.');
                }
                $content = self::text($data['content'] ?? null);
                $this->write($item['file'], $content);
                audit('files.save', $path);
                return ['version' => hash('sha256', $content)];
            default: throw new RuntimeException('Unknown file action.');
        }
    }

    public function run(?string $action, array $data): array|string
    {
        $file = $this->internal . DIRECTORY_SEPARATOR . 'workspace.lock';
        if (file_exists($file) || is_link($file)) self::inspect($file);
        $lock = @fopen($file, 'c+b');
        if (!$lock || !flock($lock, LOCK_EX)) throw new RuntimeException('Workspace is busy. Please retry.');
        try {
            if ($action === null) return $this->folder($data['path'], true);
            return $this->dispatch($action, $data);
        } finally {
            flock($lock, LOCK_UN);
            fclose($lock);
        }
    }
}

function files_api(string $action, array $data): array
{
    return (new PanelFiles())->run($action, $data);
}

function files_ensure_dir(string $relative): string
{
    return (new PanelFiles())->run(null, ['path' => $relative]);
}
