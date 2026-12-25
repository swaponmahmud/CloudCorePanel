"""Read-only Windows host statistics. No PowerShell, WMI or third-party packages."""
import ctypes as C
from ctypes import wintypes as W
import json
import os
import platform
import shutil
import socket
import string
import subprocess
import sys
import time
import winreg

kernel = C.WinDLL('kernel32', use_last_error=True)
net = C.WinDLL('iphlpapi')
qword = C.c_ulonglong
kernel.GetTickCount64.restype = qword


class Memory(C.Structure):
    _fields_ = [('length', W.DWORD), ('load', W.DWORD)] + [(f, qword) for f in
        ('total', 'avail', 'commitLimit', 'commitFree', 'virtual', 'availVirtual', 'extra')]


class Interface(C.Structure):
    _fields_ = [('luid', qword), ('index', W.ULONG), ('guid', C.c_byte*16),
                ('alias', W.WCHAR*257), ('description', W.WCHAR*257),
                ('maclen', W.ULONG), ('mac', C.c_byte*32), ('perm', C.c_byte*32),
                ('mtu', W.ULONG), ('type', W.ULONG), ('tunnel', W.ULONG),
                ('media', W.ULONG), ('physical', W.ULONG), ('access', W.ULONG),
                ('direction', W.ULONG), ('flags', C.c_ubyte), ('status', W.ULONG),
                ('admin', W.ULONG), ('connect', W.ULONG), ('network', C.c_byte*16),
                ('connectionType', W.ULONG)] + [(x, qword) for x in (
                   'txSpeed','rxSpeed','rx','rxU','rxN','rxD','rxE','rxUnknown','rxUBytes',
                   'rxMBytes','rxBBytes','tx','txU','txN','txD','txE','txUBytes','txMBytes',
                   'txBBytes','queue')]


def interfaces():
    class Table(C.Structure):
        _fields_ = [('count', W.DWORD), ('items', Interface*1)]
    buf = C.POINTER(Table)()
    if net.GetIfTable2(C.byref(buf)) != 0:
        return []
    try:
        entries = C.cast(buf.contents.items, C.POINTER(Interface))
        result = []
        for i in range(buf.contents.count):
            row = entries[i]
            if row.type == 24 or not row.alias or row.flags & 2:
                continue
            result.append(dict(name=row.alias, state='up' if row.status == 1 else 'down',
                               rxBytes=row.rx, txBytes=row.tx, physical=bool(row.flags & 1)))
        return result
    finally:
        net.FreeMibTable(buf)


def cpu_times():
    idle, system, user = qword(), qword(), qword()
    if not kernel.GetSystemTimes(C.byref(idle), C.byref(system), C.byref(user)):
        raise OSError('CPU counters unavailable')
    return idle.value, system.value + user.value


def disks():
    mask = kernel.GetLogicalDrives()
    rows = []
    for idx, letter in enumerate(string.ascii_uppercase):
        path = letter + ':\\'
        if not (mask & (1 << idx)) or kernel.GetDriveTypeW(path) != 3:
            continue
        try:
            total, used, free = shutil.disk_usage(path)
            volume = C.create_unicode_buffer(260)
            fmt = C.create_unicode_buffer(64)
            kernel.GetVolumeInformationW(path, volume, 260, None, None, None, fmt, 64)
            rows.append(dict(device=volume.value or 'Local disk', mount=path, filesystem=fmt.value,
                             used=used, total=total, free=free))
        except OSError:
            pass
    return rows


def disk_bytes():
    # Per-volume Windows disk performance counters. Do not substitute process I/O.
    rows = []
    class Perf(C.Structure):
        _fields_ = [('read', qword), ('write', qword), ('rest', C.c_byte*128)]
    kernel.CreateFileW.restype = W.HANDLE
    for d in disks():
        handle = kernel.CreateFileW('\\\\.\\'+d['mount'][:2], 0, 3, None, 3, 0, None)
        if handle in (None, W.HANDLE(-1).value):
            continue
        try:
            data = Perf()
            length = W.DWORD()
            if kernel.DeviceIoControl(W.HANDLE(handle), 0x70020, None, 0, C.byref(data),
                                      C.sizeof(data), C.byref(length), None):
                rows.append((data.read, data.write))
        finally:
            kernel.CloseHandle(W.HANDLE(handle))
    return [sum(x) for x in zip(*rows)] if rows else [None, None]


def registry(path, key, default=''):
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as h:
            return winreg.QueryValueEx(h, key)[0]
    except OSError:
        return default


def metrics():
    mem = Memory()
    mem.length = C.sizeof(mem)
    if not kernel.GlobalMemoryStatusEx(C.byref(mem)):
        raise OSError('Memory counters unavailable')
    first, start = cpu_times(), time.monotonic()
    adapters = interfaces()
    active = [a for a in adapters if a['state'] == 'up']
    selected = [a for a in active if a['physical']] or active
    root = os.environ.get('SystemDrive', 'C:')+'\\'
    disk = shutil.disk_usage(root)
    read, write = disk_bytes()
    cpu = registry(r'HARDWARE\DESCRIPTION\System\CentralProcessor\0', 'ProcessorNameString', platform.machine())
    win = sys.getwindowsversion()
    title = 'Windows 11' if win.build >= 22000 else 'Windows '+str(win.major)
    time.sleep(max(0, .22 - (time.monotonic()-start)))
    last = cpu_times()
    busy = 100-100*(last[0]-first[0])/max(1, last[1]-first[1])
    return dict(hostname=socket.gethostname(), os=title, kernel=platform.version(),
                uptimeSeconds=kernel.GetTickCount64()//1000, cores=os.cpu_count(),
                cpuModel=cpu.strip(), cpuPercent=round(min(100,max(0,busy)),1), load=[],
                memoryTotal=mem.total, memoryUsed=mem.total-mem.avail, swapUsed=None, swapTotal=None,
                diskUsed=disk.used, diskTotal=disk.total, mount=root,
                rxBytes=sum(a['rxBytes'] for a in selected), txBytes=sum(a['txBytes'] for a in selected),
                diskReadBytes=read, diskWriteBytes=write, interfaces=adapters)


class Process(C.Structure):
    _fields_ = [('size',W.DWORD),('usage',W.DWORD),('pid',W.DWORD),('heap',C.c_size_t),
                ('module',W.DWORD),('threads',W.DWORD),('ppid',W.DWORD),('priority',W.LONG),
                ('flags',W.DWORD),('name',W.WCHAR*260)]


class Counters(C.Structure):
    _fields_ = [('size',W.DWORD),('faults',W.DWORD),('peak',C.c_size_t),('working',C.c_size_t),
                ('rest',C.c_size_t*6)]


def processes():
    kernel.CreateToolhelp32Snapshot.restype = W.HANDLE
    kernel.OpenProcess.restype = W.HANDLE
    snap = W.HANDLE(kernel.CreateToolhelp32Snapshot(2,0))
    rows = []
    item = Process()
    item.size = C.sizeof(item)
    try:
        ok = kernel.Process32FirstW(snap, C.byref(item))
        while ok:
            handle = kernel.OpenProcess(0x1000, False, item.pid)
            value = None
            if handle:
                counters = Counters()
                counters.size = C.sizeof(counters)
                if C.windll.psapi.GetProcessMemoryInfo(W.HANDLE(handle), C.byref(counters), counters.size):
                    value = counters.working
                kernel.CloseHandle(W.HANDLE(handle))
            if item.pid:
                rows.append(dict(pid=item.pid, name=item.name, threads=item.threads, memoryBytes=value))
            ok = kernel.Process32NextW(snap, C.byref(item))
    finally:
        kernel.CloseHandle(snap)
    return sorted(rows, key=lambda d:d['memoryBytes'] or 0, reverse=True)


def services():
    import re
    result = subprocess.run([os.path.join(os.environ['SystemRoot'],'System32','sc.exe'),
                            'query','type=', 'service','state=', 'all','bufsize=', '262144'],
                            capture_output=True, timeout=5)
    raw = result.stdout.decode('mbcs', 'replace')
    items = []
    for block in raw.split('SERVICE_NAME: ')[1:]:
        m = re.search(r'STATE\s*:\s*(\d+)\s+(\w+)',block)
        if m:
            items.append(dict(name=block.splitlines()[0].strip(), status='active' if m[1]=='4'
                              else m[2].lower(), restartable=False))
    # Include the web stack even when it runs as standalone programs (e.g. Laragon).
    names = {p['name'].lower() for p in processes()}
    for key in ('nginx','httpd','mysqld','mariadbd','php','php-cgi','redis-server','cloudflared','docker'):
        if key+'.exe' in names and not any(s['name'].lower()==key for s in items):
            items.append(dict(name=key,status='active',restartable=False,kind='Process'))
    return sorted(items,key=lambda x:('kind' not in x,x['status']!='active',x['name'].lower()))


if __name__ == '__main__':
    try:
        action = json.load(sys.stdin)['action']
        data = dict(metrics=metrics,network=interfaces,storage=disks,
                    processes=processes,services=services)[action]()
        print(json.dumps(dict(ok=True, data=data)))
    except Exception as exc:
        print(json.dumps(dict(ok=False, error='Windows counters unavailable: '+str(exc)[:150])))

