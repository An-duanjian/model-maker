"""Strict UnityFS loading, including complete LZMA streams with broken end markers.

Never pads, guesses, or accepts a partial resource. Normalization is in memory;
the original input bytes remain the no-edit writeback source.
"""
from __future__ import annotations

import lzma
import struct
import sys
from .common import ROOT, require, BridgeError

sys.path.insert(0, str(ROOT/"analysis/unity-deps"))
import UnityPy
from UnityPy.helpers.CompressionHelper import decompress_lz4, compress_lz4


def _cstring(raw, at):
    end = raw.index(b"\0", at)
    return raw[at:end], end+1


def _decode(block, flags, expected):
    kind = flags & 63
    if kind == 0:
        result, special = block, False
    elif kind in (2, 3):
        result, special = decompress_lz4(block, expected), False
    elif kind == 1:
        require(len(block) >= 5, "Truncated LZMA properties")
        props, dictionary = struct.unpack_from("<BI", block)
        require(props < 225 and dictionary <= 1 << 29, "Invalid or oversized LZMA properties")
        config = [{"id": lzma.FILTER_LZMA1, "dict_size": dictionary,
                   "lc": props % 9, "lp": props//9 % 5, "pb": props//45}]
        decoder = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=config)
        try:
            result, special = decoder.decompress(block[5:]), False
        except lzma.LZMAError:
            decoder = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=config)
            # Only recover a malformed final marker, never an error in the body.
            split = max(5, len(block)-8192)
            chunks = [decoder.decompress(block[5:split])]
            total = len(chunks[0])
            require(total <= expected, "LZMA output exceeds declared block size")
            for at in range(split, len(block)):
                if total == expected:
                    break
                try:
                    piece = decoder.decompress(block[at:at+1])
                except (lzma.LZMAError, EOFError) as exc:
                    raise BridgeError("Incomplete LZMA payload: %d/%d bytes; refusing repair" % (total, expected)) from exc
                chunks.append(piece)
                total += len(piece)
            result, special = b"".join(chunks), True
    else:
        raise BridgeError("Unsupported UnityFS compression: %d" % kind)
    require(len(result) == expected, "Decompressed block size mismatch: %d/%d" % (len(result), expected))
    return result, special


def normalize(raw):
    require(raw.startswith(b"UnityFS\0"), "Expected a decrypted UnityFS resource bundle")
    version = struct.unpack_from(">I", raw, 8)[0]
    require(6 <= version <= 8, "Unsupported UnityFS version")
    unity, p = _cstring(raw, 12)
    revision, p = _cstring(raw, p)
    declared, compressed, uncompressed, flags = struct.unpack_from(">QIII", raw, p)
    require(declared <= len(raw), "Truncated UnityFS file")
    require(flags & 0x40 and not flags & 0x400, "Unsupported/encrypted UnityFS directory")
    p += 20
    if version >= 7:
        p = (p+15)//16*16
    info_at = declared-compressed if flags & 0x80 else p
    info, _ = _decode(raw[info_at:info_at+compressed], flags, uncompressed)
    at, n = 20, struct.unpack_from(">I", info, 16)[0]
    require(n <= 100000, "Unreasonable UnityFS block count")
    blocks = []
    for _ in range(n):
        blocks.append(struct.unpack_from(">IIH", info, at))
        at += 10
    count = struct.unpack_from(">I", info, at)[0]
    at += 4
    nodes = []
    for _ in range(count):
        offset, length, node_flags = struct.unpack_from(">QQI", info, at)
        name, at = _cstring(info, at+20)
        nodes.append((offset, length, node_flags, name))
    require(at == len(info), "Unexpected UnityFS directory bytes")
    data_at = p if flags & 0x80 else p+compressed
    if flags & 0x200:
        data_at = (data_at+15)//16*16
    chunks, normalized_blocks = [], []
    require(sum(b[0] for b in blocks) <= 1 << 30, "Bundle exceeds the 1 GiB decoded limit")
    for i, (us, cs, fl) in enumerate(blocks):
        require(data_at+cs <= declared, "Truncated compressed block")
        part, special = _decode(raw[data_at:data_at+cs], fl, us)
        data_at += cs
        chunks.append(part)
        if special:
            normalized_blocks.append(i)
    data = b"".join(chunks)
    require(all(off+length <= len(data) for off, length, _, _ in nodes), "UnityFS directory exceeds decoded bytes")
    require(len({name for _, _, _, name in nodes}) == len(nodes), "Duplicate UnityFS file names")
    packed = compress_lz4(data)
    directory = info[:16]+struct.pack(">I I I H I", 1, len(data), len(packed), 0x42, len(nodes))
    for offset, length, node_flags, name in nodes:
        directory += struct.pack(">QQI", offset, length, node_flags)+name+b"\0"
    compressed_directory = compress_lz4(directory)
    header = b"UnityFS\0"+struct.pack(">I", 8)+unity+b"\0"+revision+b"\0"
    size_at = len(header)
    header += struct.pack(">QIII", 0, len(compressed_directory), len(directory), 0x242)
    header += b"\0"*((-len(header)) % 16)
    header += compressed_directory
    header += b"\0"*((-len(header)) % 16)
    blob = bytearray(header+packed)
    struct.pack_into(">Q", blob, size_at, len(blob))
    return bytes(blob), {"inputBytes": len(raw), "declaredBytes": declared,
                         "trailingBytes": len(raw)-declared, "decodedBytes": len(data),
                         "lzmaEndMarkerCompatibilityBlocks": normalized_blocks,
                         "directoryRangesComplete": True}


def load_bundle(raw):
    normalized, report = normalize(raw)
    # Loading normalized blocks also checks full block lengths on ordinary inputs.
    env = UnityPy.load(normalized)
    assets = list(env.assets)
    require(len(assets) == 1, "Exactly one serialized asset file per bundle is currently supported")
    objects = list(env.objects)
    require(objects, "Bundle contains no Unity objects")
    require(len({o.path_id for o in objects}) == len(objects), "Ambiguous object IDs")
    resources = {}
    for top in env.files.values():
        for name, child in getattr(top, "files", {}).items():
            if hasattr(child, "bytes"):
                resources[name] = child.bytes
    for obj in objects:
        tree = obj.read_typetree(check_read=True)
        stream = tree.get("m_StreamData") or {}
        size = int(stream.get("size", 0))
        if size:
            name = stream.get("path", "").replace("\\", "/").split("/")[-1]
            offset = int(stream.get("offset", 0))
            require(name in resources and offset >= 0 and offset+size <= len(resources[name]),
                    "Missing/truncated external resource for %s %s" % (obj.type.name, obj.path_id))
    report["objectsStrictlyParsed"] = len(objects)
    report["externalResourceRangesComplete"] = True
    return env, report
