#!/usr/bin/env python3
"""Keep complete workflow-owned PQ source equal to reviewed repository files."""
import argparse
import base64
from pathlib import Path
import re

ROOT=Path(__file__).resolve().parent.parent
FILES=('release.py','policy.json','provider-lock.json','build-provider.sh')
EXPECTED_COPIES=9
def block(name):
    raw=(ROOT/'scripts/pqc-release-authenticity'/name).read_bytes()
    if name=='policy.json':
        return "python3 -c \"import base64,os,pathlib;pathlib.Path(os.environ['RUNNER_TEMP'],'pqc-tools','policy.json').write_bytes(base64.b64decode('"+base64.b64encode(raw).decode()+"'))\""
    text=raw.decode();assert text.endswith('\n')
    delimiter='PQC_SOURCE_'+name.replace('.','_').replace('-','_').upper()
    assert delimiter not in text.splitlines()
    return 'cat >"$RUNNER_TEMP/pqc-tools/'+name+'" <<\''+delimiter+"'\n"+text+delimiter
def synchronize(text,check=False):
    for name in FILES:
        pattern=re.compile(r'(?m)^( *)# BEGIN PQC-EMBED '+re.escape(name)+r'\n.*?^\1# END PQC-EMBED '+re.escape(name)+r'$',re.S)
        matches=list(pattern.finditer(text));assert len(matches)==EXPECTED_COPIES,'unexpected embedded source count: '+name
        def replacement(m):
            indent=m.group(1);return indent+'# BEGIN PQC-EMBED '+name+'\n'+'\n'.join(indent+x if x else ''for x in block(name).splitlines())+'\n'+indent+'# END PQC-EMBED '+name
        updated=pattern.sub(replacement,text)
        if check:assert updated==text,'stale embedded source: '+name
        text=updated
    return text
def main():
    p=argparse.ArgumentParser();p.add_argument('--check',action='store_true');a=p.parse_args();path=ROOT/'.github/workflows/release-sparkle-app-v2.yml';old=path.read_text();new=synchronize(old,a.check)
    if not a.check and new!=old:path.write_text(new)
if __name__=='__main__':main()
