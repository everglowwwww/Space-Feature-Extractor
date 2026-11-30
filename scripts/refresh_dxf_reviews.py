#!/usr/bin/env python3
"""Refresh only DXF review PNGs and their provenance in a completed dataset."""
import argparse
import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from aggregate_features import ROOT, collect, digest, load_dataset
from dxf_review_plot import VERSION, render


def encode(data):
    return (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)+'\n').encode('utf-8')


def atomic_write(path, content):
    fd, temp = tempfile.mkstemp(prefix='.'+path.name+'-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(content)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def refresh(root, apply=False):
    root = Path(root).resolve()
    if not root.is_relative_to(ROOT/'output') or not root.is_dir():
        raise ValueError('Expected an existing completed output dataset directory.')
    dataset_path = root/'dataset/features_all.json'
    original = load_dataset(dataset_path)
    units = [ROOT/row['features']['path'] for row in original['sources']]
    if not apply:
        return {'status':'preflight_only','unit_count':len(units),'renderer':VERSION}
    cache = ROOT.parents[1]/'.venv/cache/space-feature-extractor'
    cache.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='dxf-review-refresh-', dir=cache))
    backup = work/'before'; stage = work/'staged'
    backup.mkdir(); stage.mkdir()
    # Protect all existing output and source inputs, including raw observations,
    # features and photo assets. The operation changes only the explicit set.
    protected = {p:digest(p) for p in root.rglob('*') if p.is_file()}
    for unit in units:
        audit = json.loads(unit.with_name('features_provenance.json').read_text())
        protected.update({ROOT/ref:h for ref,h in audit['_meta']['input_hashes'].items()})
    renderer_hashes = {f'scripts/{name}':digest(ROOT/'scripts'/name)
                       for name in ('dxf_review_plot.py','refresh_dxf_reviews.py')}
    timestamp = datetime.now(timezone.utc).isoformat()
    changes = {}
    for unit in units:
        audit_path=unit.with_name('features_provenance.json')
        png=unit.parent/'processed_images/dxf_review.png'
        geometry=unit.parent/'process_data/dxf_geometry.json'
        payload=render(json.loads(geometry.read_text()))
        audit=json.loads(audit_path.read_text())
        png_ref=png.relative_to(ROOT).as_posix()
        new_hash=hashlib.sha256(payload).hexdigest()
        audit['_meta']['image_hashes'][png_ref]=new_hash
        # Preserve extraction-time code hashes. This is a separate render, not
        # a claim that features were recomputed by the current extraction code.
        audit['_meta'].setdefault('review_image_updates',[]).append({
            'renderer':VERSION,'updated_at_utc':timestamp,'scope':'dxf_review.png only',
            'previous_sha256':protected[png],'sha256':new_hash,
            'geometry_sha256':digest(geometry),'code_hashes':renderer_hashes})
        changes[png]=payload;changes[audit_path]=encode(audit)
        print('Rendered '+unit.parent.name,flush=True)
    for path,payload in changes.items():
        relative=path.relative_to(root)
        for folder,content in ((backup,path.read_bytes()),(stage,payload)):
            target=folder/relative;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(content)
    dataset_backup=backup/'dataset/features_all.json'
    dataset_backup.parent.mkdir(parents=True,exist_ok=True)
    dataset_backup.write_bytes(dataset_path.read_bytes())
    (work/'说明.txt').write_text('DXF复核图外观更新备份。before保存原图、原来源记录与原整合JSON；staged保存新图与来源记录。仅重绘，不改特征值、几何和照片结果。\n',encoding='utf-8')
    for path,h in protected.items():
        if digest(path)!=h:
            raise ValueError('Files changed while rendering; no formal outputs replaced: '+str(path))
    changed=[]
    try:
        for path,payload in changes.items():
            if digest(path)!=protected[path]:
                raise ValueError('Concurrent output edit: '+str(path))
            atomic_write(path,payload);changed.append(path)
        updated=collect(root)
        if updated['units']!=original['units']:
            raise ValueError('Feature values changed during image-only refresh.')
        if digest(dataset_path)!=protected[dataset_path]:
            raise ValueError('Concurrent dataset edit.')
        atomic_write(dataset_path,encode(updated));changed.append(dataset_path)
        load_dataset(dataset_path)
        untouched=[str(p) for p,h in protected.items() if p not in changed and digest(p)!=h]
        if untouched:
            raise ValueError('Unexpected protected-file changes: '+str(untouched))
    except Exception:
        for path in reversed(changed):
            atomic_write(path,(backup/path.relative_to(root)).read_bytes())
        raise
    result={'status':'completed','unit_count':len(units),'renderer':VERSION,
            'backup_directory':str(backup),'features_unchanged':True,
            'other_files_unchanged':True,'protected_files':len(protected)}
    (work/'result.json').write_bytes(encode(result))
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--features-root',required=True,type=Path)
    parser.add_argument('--apply',action='store_true',help='Explicitly replace review PNGs and update provenance; backups saved in project cache.')
    args=parser.parse_args()
    print(json.dumps(refresh(args.features_root,args.apply),ensure_ascii=False,indent=2))
