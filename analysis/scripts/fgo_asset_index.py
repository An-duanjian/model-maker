"""Read-only FGO CN 2.129.0 AssetStorage tools.

Only local copies are changed. Never connects to game servers or writes to Android.
The recovered default index cipher is Rijndael-256/CBC, NOT AES-256/CBC.
Windows PowerShell/.NET Framework provides the 256-bit-block implementation.
"""
from __future__ import annotations
import argparse, bz2, collections, csv, gzip, hashlib, io, json, os
from pathlib import Path
import subprocess, sys, uuid, zipfile, zlib

ROOT = Path(__file__).resolve().parents[1]
INDEX_DIR = ROOT / 'index'
# Static application data recovered from CatAndMouseGame..cctor (not an account key).
INDEX_SEED = b'd3b13d9093cc6b457fd89766bafa1626ee2ef76626d49ce0d424f4156231ce56'
MD5_OPTION = 'pN6ds2Bg'
ANDROID_CACHE = '/sdcard/Android/data/com.bilibili.fatego/files/d713/'


def derive_keys() -> tuple[bytes, bytes]:
    # 4-byte chunks alternate: static+0x28 (key), static+0x20 (IV).
    chunks = [INDEX_SEED[i:i+4] for i in range(0, len(INDEX_SEED), 4)]
    return b''.join(chunks[::2]), b''.join(chunks[1::2])


def index_filename(logical_name: str) -> str:
    return hashlib.md5((logical_name + MD5_OPTION).encode('utf-8')).hexdigest()


def cache_filename(logical_name: str) -> str:
    canonical = logical_name.replace('/', '@')
    if '.' not in logical_name:
        digest = hashlib.sha1((canonical + '.unity3d').encode('utf-8')).digest()
        return bytes(b ^ 0xAA for b in digest).hex() + '.bin'
    # These are ALL extension branches present in this catalog snapshot.
    # Do not silently generalize AndroidUtil's extension exemption to new types.
    ext = logical_name.rsplit('.', 1)[-1]
    if ext not in {'bytes', 'usm'}:
        raise ValueError(f'Extension branch not verified for this index tool: {ext}')
    return hashlib.md5((canonical + MD5_OPTION).encode('utf-8')).hexdigest()


def parse_index(data: bytes) -> tuple[dict, list[dict]]:
    first, sep, body = data.partition(b'\n')
    if not sep or not first.startswith(b'~'):
        raise ValueError('Missing AssetStorage CRC header')
    expected = int(first[1:])
    actual = zlib.crc32(body)
    if expected != actual:
        raise ValueError(f'CRC mismatch: expected={expected}, actual={actual}')
    lines = body.decode('utf-8').splitlines()
    if not lines or not lines[0].startswith('@'):
        raise ValueError('Missing AssetStorage version header')
    header = next(csv.reader([lines[0][1:]]))
    if len(header) != 3:
        raise ValueError(f'Unexpected version header: {header}')
    entries = []
    seen = set()
    for line_no, row in enumerate(csv.reader(lines[1:]), 3):
        if len(row) not in {5, 7}:
            raise ValueError(f'Unexpected field count at line {line_no}: {len(row)}')
        version, group, size, crc, name = row[:5]
        if not name or name in seen:
            raise ValueError(f'Empty/duplicate resource at line {line_no}: {name!r}')
        seen.add(name)
        record = {'version': version, 'group': group, 'size': int(size),
                  'crc32': int(crc), 'name': name, 'field_count': len(row)}
        if len(row) == 7:
            record.update(key_type=row[5], unload_true=row[6])
        entries.append(record)
    meta = dict(master_version=header[0], date_version=header[1],
                build_version=header[2], crc32=expected, crc_verified=True,
                records=len(entries), plaintext_bytes=len(data),
                plaintext_sha256=hashlib.sha256(data).hexdigest())
    return meta, entries


def decode_compressed(data: bytes) -> tuple[bytes, str]:
    if data.startswith(b'BZh'):
        plain, kind = bz2.decompress(data), 'bzip2'
    elif data.startswith(b'\x1f\x8b'):
        plain, kind = gzip.decompress(data), 'gzip'
    else:
        raise ValueError('Decrypted data is neither BZip2 nor GZip')
    return plain.translate(bytes(b ^ 0xFF for b in range(256))), kind


def decrypt_index(source: Path, output: Path) -> dict:
    source, output = source.resolve(), output.resolve()
    if source == output:
        raise ValueError('Refusing to overwrite the encrypted input')
    powershell = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    if not powershell.is_file():
        raise RuntimeError('Windows PowerShell/.NET Framework is required for 256-bit Rijndael blocks')
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.parent / ('.index-decrypt-' + uuid.uuid4().hex + '.tmp')
    key, iv = derive_keys()
    try:
        result = subprocess.run([str(powershell), '-NoProfile', '-File',
            str(Path(__file__).with_name('rijndael256_decrypt.ps1')),
            '-InputPath', str(source), '-OutputPath', str(temp),
            '-KeyHex', key.hex(), '-IvHex', iv.hex()], capture_output=True, timeout=120)
        if result.returncode:
            raise RuntimeError(result.stderr.decode(errors='replace').strip())
        plain, compression = decode_compressed(temp.read_bytes())
        metadata, _ = parse_index(plain)  # Validate BEFORE publishing output.
        output.write_bytes(plain)
        metadata.update(input_path=str(source), output_path=str(output),
                        encrypted_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                        compression=compression, cipher='Rijndael-256/CBC/PKCS7', post_xor='0xFF')
        output.with_suffix(output.suffix + '.meta.json').write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2), encoding='utf-8')
        return metadata
    finally:
        # Delete only this exact, freshly generated local temporary file.
        temp.unlink(missing_ok=True)


def export_mapping() -> dict:
    apk_meta, apk_rows = parse_index((INDEX_DIR/'AssetStorage.apk.decrypted.txt').read_bytes())
    dev_meta, rows = parse_index((INDEX_DIR/'AssetStorage.device.decrypted.txt').read_bytes())
    apk_by_name = {r['name']: r for r in apk_rows}
    names = set((ROOT/'evidence/cache_filenames_index_snapshot.txt').read_text(encoding='utf-8-sig').splitlines())
    with zipfile.ZipFile(ROOT/'apk/base.apk') as archive:
        packaged = set(archive.namelist())
    records = []
    for r in rows:
        filename = cache_filename(r['name'])
        apk = apk_by_name.get(r['name'])
        packaged_path = ('assets/AssetStorages/Android/' + r['version'][:2] + '/' + r['version'] + '.bin') if r['version'] else None
        records.append(dict(logical_name=r['name'], local_now_version=r['version'],
            group=r['group'], expected_bytes=r['size'], expected_crc32=r['crc32'],
            cache_filename=filename, android_cache_path=ANDROID_CACHE+filename,
            cache_file_present=filename in names,
            apk_path_for_local_version=packaged_path,
            apk_contains_local_version=packaged_path in packaged if packaged_path else False,
            apk_catalog_version=apk['version'] if apk else None,
            apk_key_type=apk.get('key_type') if apk else None,
            apk_metadata_is_current=None))
    for filename, subset in [('asset_file_map.jsonl', records),
            ('charafigure_file_map.jsonl', [r for r in records if r['logical_name'].startswith('CharaFigure/')])]:
        with (INDEX_DIR/filename).open('w', encoding='utf-8', newline='\n') as f:
            for record in subset:
                f.write(json.dumps(record, ensure_ascii=False, separators=(',', ':'))+'\n')
    new_names = {r['name'] for r in rows}
    changes = [dict(name=r['name'], fields=[k for k in ['group','size','crc32'] if r[k] != apk_by_name[r['name']][k]])
               for r in rows if r['name'] in apk_by_name and any(r[k] != apk_by_name[r['name']][k] for k in ['group','size','crc32'])]
    summary = dict(analysis_date='2026-11-14', package='com.bilibili.fatego', version='2.129.0',
        apk_index=apk_meta, device_index=dev_meta,
        device_and_backup_plaintext_identical=(INDEX_DIR/'AssetStorage.device.decrypted.txt').read_bytes()==(INDEX_DIR/'AssetStorageBack.device.decrypted.txt').read_bytes(),
        local_now_version_nonempty=sum(bool(r['local_now_version']) for r in records),
        local_now_version_empty=sum(not r['local_now_version'] for r in records),
        matched_cache_files=sum(r['cache_file_present'] for r in records),
        nonempty_version_missing_cache=sum(bool(r['local_now_version']) and not r['cache_file_present'] for r in records),
        empty_version_but_cache_present=sum(not r['local_now_version'] and r['cache_file_present'] for r in records),
        charafigure_entries=sum(r['logical_name'].startswith('CharaFigure/') for r in records),
        charafigure_cache_present=sum(r['logical_name'].startswith('CharaFigure/') and r['cache_file_present'] for r in records),
        cache_directory_snapshot_entries=len(names),
        added_names=sorted(new_names-set(apk_by_name)), removed_names=sorted(set(apk_by_name)-new_names),
        changed_group_size_crc_records=len(changes),
        notes=['Device index is a locally serialized cache catalog, not the original current server manifest.',
               'Its first column is AssetData.NowVersion; empty is not a parse failure.',
               'apk_key_type is historical APK metadata and must not be assumed valid for updated assets.',
               'File presence does not prove CRC-valid contents or runtime loadability.'])
    (INDEX_DIR/'index_summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    (INDEX_DIR/'apk_device_catalog_changes.json').write_text(json.dumps(changes,ensure_ascii=False,indent=2),encoding='utf-8')
    return summary


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    dec=sub.add_parser('decrypt');dec.add_argument('input',type=Path);dec.add_argument('output',type=Path)
    sub.add_parser('export')
    query=sub.add_parser('query');query.add_argument('text');query.add_argument('--limit',type=int,default=20)
    args=parser.parse_args()
    if args.command=='decrypt':result=decrypt_index(args.input,args.output)
    elif args.command=='export':result=export_mapping()
    else:
        if args.limit<1:parser.error('--limit must be positive')
        hits=[]
        with (INDEX_DIR/'asset_file_map.jsonl').open(encoding='utf-8') as f:
            for line in f:
                record=json.loads(line)
                if args.text.lower() in record['logical_name'].lower() or args.text.lower() in record['cache_filename'].lower():hits.append(record)
        result=dict(total_matches=len(hits),showing=min(args.limit,len(hits)),matches=hits[:args.limit])
    print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=='__main__':
    if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf-8')
    main()
