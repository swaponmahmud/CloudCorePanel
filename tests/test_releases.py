"""No systemd, live databases or hosted paths are used by these tests."""
import importlib.util
import io
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import shutil
import unittest
from unittest.mock import patch
import zipfile


def load(name):
    path=Path(__file__).resolve().parents[1]/'agent'/(name+'.py')
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


apps=load('ccp_apps')
backup=load('ccp_live_backup')


def bundle(items):
    output=io.BytesIO()
    with zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED) as z:
        for name,data in items:
            z.writestr(name,data)
    output.seek(0)
    return output


class AppTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(tempfile.gettempdir())/('ccp-release-qa-'+os.urandom(12).hex())
        self.root.mkdir(mode=0o755)
        self.addCleanup(shutil.rmtree,self.root)
        self.payload=dict(op='install',domain='demo.test',mode='node',token='b'*32)

    def unpack(self,items,mode='node'):
        with patch.object(apps.os,'chown',create=True), patch.object(apps.os,'chmod'):
            apps.unpack(bundle(items),self.root,mode,501)

    def test_launchers(self):
        name,_,key=apps.validate(self.payload)
        self.assertEqual(len(key),16)
        for mode,exe in [('node','/usr/bin/node server.js'),('python','/usr/bin/gunicorn'),('go','/var/www/cloud-core-panel/demo.test/application/app')]:
            unit=apps.unit_content(name,key,mode)
            for directive in ['User=ccs'+key,'NoNewPrivileges=yes','ExecStart='+exe,'CCP_SOCKET=/run/ccp-app-'+key+'/app.sock','ProtectSystem=strict']:
                self.assertIn(directive,unit)

    def test_reject_payload(self):
        for change in [dict(mode='sh'),dict(domain='test/path.com'),dict(token='../'),dict(extra='arg'),dict(domain='example.com\n'),dict(mode=[]) ]:
            with self.assertRaises(apps.ProvisionError):
                apps.validate(self.payload|change)

    def test_entry_points(self):
        self.unpack([('server.js','// test'),('node_modules/@test/lib.js','// dependency')])
        self.assertTrue((self.root/'node_modules/@test/lib.js').is_file())
        self.unpack([('wsgi.py','application = None')],'python')
        self.unpack([('app',b'\x7fELFtest')],'go')

    def test_go_format(self):
        with self.assertRaises(apps.ProvisionError):
            self.unpack([('app','bad')],'go')

    def test_invalid_paths(self):
        for name in ['../outside','/absolute','a//b','C:/control','x/../../test']:
            with self.assertRaises(apps.ProvisionError):
                self.unpack([(name,'bad')])
        # zipfile normalizes a Windows backslash when creating the test ZIP.
        malformed=bundle([('a-b','bad')]).getvalue().replace(b'a-b',b'a\\b')
        with self.assertRaises(apps.ProvisionError):
            apps.unpack(io.BytesIO(malformed),self.root,'node',501)
        sym=zipfile.ZipInfo('server.js')
        sym.create_system=3
        sym.external_attr=(stat.S_IFLNK|0o777)<<16
        with self.assertRaises(apps.ProvisionError):
            self.unpack([(sym,'example')])
        self.assertEqual([],list(self.root.iterdir()))

    def test_size_cap(self):
        with patch.object(apps,'MAX_UNPACKED',20), self.assertRaises(apps.ProvisionError):
            self.unpack([('server.js','x'*21)])


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(tempfile.gettempdir())/('ccp-backup-qa-'+os.urandom(12).hex())
        self.root.mkdir(mode=0o755)
        self.addCleanup(shutil.rmtree,self.root)

    def test_inventory(self):
        db=self.root/'test.sqlite'
        with sqlite3.connect(db) as conn:
            conn.execute('CREATE TABLE hosting_items (kind TEXT, name TEXT, db_token TEXT)')
            conn.executemany('INSERT INTO hosting_items VALUES(?,?,?)',[
                ('websites','example.test',None),('mysql_databases','ccp_billing','c'*32),('users','other',None)])
        conn.close()
        with patch.object(backup,'SQL',db):
            self.assertEqual(backup.checked(backup.inventory()),(['example.test'],{'ccp_billing':'_ccp_owner_'+'c'*32}))

    def test_names(self):
        for row in [('websites','../etc/passwd',None),('websites','demo.test/../',None),('mysql_databases','mysql','b'*32),
                    ('mysql_databases','ccp_billing','invalid'),('mysql_databases','ccp_bill;','c'*32)]:
            with self.assertRaises(ValueError):
                backup.checked([row])

    def test_snapshot_names(self):
        with patch.object(backup,'OUTPUT',self.root):
            for name in ['20261201T034001Z-01234567','20261202T034001Z-12345678','other','.tmp']:
                d=self.root/name
                d.mkdir()
                (d/'manifest.json').write_text('{}')
            rows=backup.copies()
            self.assertEqual([r.name for r in rows],['20261202T034001Z-12345678','20261201T034001Z-01234567'])

    def test_database_guard(self):
        with patch.object(backup.subprocess,'run') as run:
            run.return_value.stdout=b'0\n'
            with self.assertRaises(ValueError):
                backup.dump_database('ccp_billing','_ccp_owner_'+'f'*32,self.root/'export.sql')
            self.assertEqual(run.call_count,1)
            self.assertFalse((self.root/'export.sql').exists())

    @unittest.skipUnless(hasattr(os,'fwalk'),'requires openat on Unix')
    def test_web_archive(self):
        root=self.root/'public'
        root.mkdir()
        (root/'index.php').write_text('<?php echo 1;')
        out=self.root/'release.tar.gz'
        backup.web_archive(root,out)
        with backup.tarfile.open(out) as arc:
            self.assertEqual(arc.getnames(),['index.php'])
        (root/'ln').symlink_to(root/'index.php')
        with self.assertRaises(ValueError):
            backup.web_archive(root,self.root/'bad.tar.gz')


if __name__=='__main__':
    unittest.main()
