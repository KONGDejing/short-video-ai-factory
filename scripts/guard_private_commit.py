#!/usr/bin/env python3
"""Block private files and common credential formats without printing secrets."""
import argparse
from pathlib import PurePosixPath
import re
import subprocess
import sys

PRIVATE_PARTS = {'.runtime','storage','engines','.venv','node_modules','private-migrations',
                 'migration-credentials','.codex','.ssh','profile','profile-linux-backup'}
TOKEN_PATTERNS = [
    ('private key', re.compile(r'-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----')),
    ('API token', re.compile(r'\bsk-(?:proj-|ant-|svcacct-)?[A-Za-z0-9_-]{24,}\b')),
    ('GitHub token', re.compile(r'\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})\b')),
    ('access token', re.compile(r'\beyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{15,}')),
    ('credential in URL', re.compile(r'https?://[^\s/\"\'{}]+:[^\s/@\"\'{}]+@')),
]
ASSIGNMENT = re.compile(r'''(?im)^[ \t]*(?:export[ \t]+)?["']?([\w]*(?:password|passwd|api_key|auth_token|access_token|refresh_token|client_secret|app_secret|proxy_token))["']?[ \t]*[:=][ \t]*["']?([^\s"',#}]+)''')


def private_path(name):
    p=PurePosixPath(name); low=p.name.lower()
    if p.name.startswith(('short-video-ai-factory-Mac-M3-迁移包.zip',
                          'short-video-ai-factory-Mac-M3-配置包.zip')): return True
    if any(part in PRIVATE_PARTS for part in p.parts): return True
    if p.name.startswith('.env') and p.name!='.env.example': return True
    if low in {'auth.json','migration-manifest.json','configuration-manifest.json','database-settings.json',
               'history-ledger.json','work-metrics.json','cookies.json','storage-state.json'}: return True
    return (low.endswith(('.db','.db-wal','.db-shm','.sqlite','.sqlite3','.pem','.key','.p12','.pfx','.gpg','.age','.tar.zst'))
            or '解密密钥' in name or 'cookies' in low and low.endswith('.json'))


def findings(name,data):
    issues=[]
    if private_path(name): issues.append('private file')
    if b'\0' in data: return issues
    text=data.decode('utf-8',errors='replace')
    for label,pattern in TOKEN_PATTERNS:
        if pattern.search(text): issues.append(label)
    for match in ASSIGNMENT.finditer(text):
        value=match[2]
        # Short dummy values and explicit environment/code expressions aren't credentials.
        if len(value)<8 or any(x in value.lower() for x in ['example','placeholder','xxxx','os.getenv','os.environ','settings.','process.env','getenv','${','your_','your-']): continue
        if value in {'None','False','True'} or value.startswith(('re.','str(','dict(','dotenv_values')): continue
        if re.search('[A-Za-z]',value) and re.search('[0-9]',value):
            issues.append('credential assignment'); break
    return issues


def git(*args): return subprocess.check_output(['git',*args])


def scan(ref=None):
    if ref is None:
        names=git('diff','--cached','--name-only','--diff-filter=ACMR','-z').split(b'\0')
    else:
        names=git('diff-tree','--root','-m','--no-commit-id','--name-only','--diff-filter=ACMR','-r','-z',ref).split(b'\0')
    errors=[]
    for raw in names:
        if not raw:continue
        name=raw.decode()
        if private_path(name):
            errors.append((name,'private file'));continue
        blob=git('show',(ref or '')+':'+name)
        for issue in findings(name,blob):errors.append((name,issue))
    return errors


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--pre-push',action='store_true');a=p.parse_args();errors=[]
    if a.pre_push:
        for line in sys.stdin:
            fields=line.split()
            if len(fields)!=4:continue
            _,local,_,remote=fields
            if set(local)=={'0'}:continue
            if set(remote)=={'0'}:
                revs=git('rev-list',local,'--not','--remotes').decode().split()
            else:revs=git('rev-list',remote+'..'+local).decode().split()
            for rev in revs:errors.extend(scan(rev))
    else:errors=scan()
    if errors:
        print('拒绝上传：检测到私有文件或疑似凭据。请移出 Git 后重试。',file=sys.stderr)
        for name,kind in sorted(set(errors)):print(f'  {name}: {kind}',file=sys.stderr)
        return 1
    print('Git 私有文件与凭据检查通过。');return 0


if __name__=='__main__':raise SystemExit(main())
