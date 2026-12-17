#!/usr/bin/env python3
"""Construye la imagen de arranque (boot.img) del hub a partir del boot ORIGINAL de fabrica.

Uso:  python build_boot.py [boot_original] [salida]
      (por defecto: ../base/boot_part.img  ->  ../dist/boot.img)

Aplica boot/overlay.json sobre el ramdisk original, sea cual sea la version del firmware:
  - default.prop e init.rc se PARCHEAN (adb sin autenticacion, servicios Viva desactivados, Dropbear quitado) y se anade
    boot/homix.rc (servicios Homix, adb solo por USB).
  - archivos nuevos de boot/ramdisk/: sbin/homix-zigbee.sh, sbin/homix-io.sh, sbin/homix-alexa.sh.
El kernel y la cabecera no se tocan (solo tamano y SHA1 del ramdisk). Ademas se anade adb_keys con la clave publica de adb
de este PC, asi que la salida es reproducible (gzip sin fecha) en un mismo PC, pero su SHA1 cambia de un PC a otro.
"""
import sys, os, re, struct, gzip, hashlib, json

HERE = os.path.dirname(os.path.abspath(__file__))
src = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, '..', 'base', 'boot_part.img')
out = sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, '..', 'dist', 'boot.img')
P = lambda n, a: (n + a - 1) // a * a

d = open(src, 'rb').read(); assert d[:8] == b'ANDROID!', 'no es un boot.img'
ks, ka, rs, ra, ss, sa, ta, ps = struct.unpack_from('<8I', d, 8)
o = ps; kernel = d[o:o+ks]; o += P(ks, ps); rd = d[o:o+rs]; o += P(rs, ps); second = d[o:o+ss] if ss else b''

buf = gzip.decompress(rd); ents = []; pos = 0
while True:
    f = [int(buf[pos+6+i*8:pos+14+i*8], 16) for i in range(13)]
    ino, mode, uid, gid, nl, mt, fs, dmj, dmn, rmj, rmn, ns, ck = f
    name = buf[pos+110:pos+110+ns-1].decode().rstrip('\0'); ds = P(pos+110+ns, 4)
    ents.append(dict(ino=ino, mode=mode, uid=uid, gid=gid, nl=nl, mt=mt, dmj=dmj, dmn=dmn, rmj=rmj, rmn=rmn, ck=ck, name=name, data=buf[ds:ds+fs]))
    pos = ds + P(fs, 4)
    if name == 'TRAILER!!!': break

ov = json.load(open(os.path.join(HERE, 'overlay.json')))
RD = os.path.join(HERE, 'ramdisk')
rd_file = lambda n: open(os.path.join(RD, n), 'rb').read().replace(b'\r\n', b'\n')
names = [e['name'] for e in ents]

# default.prop and init.rc are PATCHED, not replaced, so each firmware keeps its own files.
def get(n):
    assert names.count(n) == 1, 'falta en el ramdisk original: ' + n
    return ents[names.index(n)]['data']


def patch_props(data, props):
    for key, value in props.items():
        line = ('%s=%s' % (key, value)).encode()
        data, n = re.subn(rb'(?m)^' + re.escape(key.encode()) + rb'=.*$', line, data)
        if not n:
            data = data.rstrip(b'\n') + b'\n' + line + b'\n'
    return data


def patch_rc(data, ov, extra):
    assert b'service Homix' not in data, 'este boot ya tiene Homix: usa el boot original de tu backup'
    out, lines, i, seen = [], data.split(b'\n'), 0, []
    while i < len(lines):
        m = re.match(rb'service\s+(\S+)', lines[i])
        if not m:
            if not any(t.encode() in lines[i] for t in ov['drop_lines']):
                out.append(lines[i])
            i += 1
            continue
        name, j = m.group(1).decode(), i + 1
        while j < len(lines) and lines[j][:1] in (b' ', b'\t'):
            j += 1
        block = lines[i:j]
        i = j
        if name in ov['remove_services']:
            seen.append(name)
            continue
        if name in ov['disable_services']:
            seen.append(name)
            block = block + [b'    disabled']
        out += block
    print('  init.rc: servicios del fabricante desactivados o quitados: %s' % (', '.join(seen) or 'ninguno'))
    assert 'VivaZigbeeHost' in seen, 'init.rc sin el servicio Zigbee del fabricante: firmware no reconocido'
    return b'\n'.join(out).rstrip(b'\n') + b'\n' + extra


extra = open(os.path.join(HERE, 'homix.rc'), 'rb').read().replace(b'\r\n', b'\n')
if hashlib.sha1(d).hexdigest() != ov['tested_boot_sha1']:
    # Android init refuses to start a service for which the policy gives no domain. The tested firmware does not need
    # this; on any other one the domain is stated (SELinux is permissive on this hub, set by its bootloader).
    extra = re.sub(rb'(?m)^(service Homix.*)$', rb'\1\n    seclabel u:r:shell:s0', extra)
ents_i = names.index
ents[ents_i('default.prop')]['data'] = patch_props(get('default.prop'), ov['props'])
ents[ents_i('init.rc')]['data'] = patch_rc(get('init.rc'), ov, extra)
# The adb public key of THIS PC goes into the ramdisk (never into the repository): the adbd of the 2019 firmware asks for a
# known key even with ro.adb.secure=0.
key_path = os.path.join(os.environ.get('ANDROID_USER_HOME') or os.path.join(os.path.expanduser('~'), '.android'), 'adbkey.pub')
if not os.path.isfile(key_path):
    sys.exit('falta %s: ejecuta "adb start-server" una vez para crear la clave de este PC' % key_path)
trailer = ents.pop()
assert 'adb_keys' not in names, 'ya existe: adb_keys'
ents.append(dict(ino=0, mode=0o100644, uid=0, gid=0, nl=1, mt=ents[0]['mt'], dmj=0, dmn=0, rmj=0, rmn=0, ck=0, name='adb_keys', data=open(key_path, 'rb').read()))
for a in ov['add']:
    assert a['name'] not in names, 'ya existe: ' + a['name']
    ents.append(dict(ino=a['ino'], mode=int(a['mode'], 8), uid=0, gid=0, nl=1, mt=ents[0]['mt'], dmj=0, dmn=0, rmj=0, rmn=0, ck=0, name=a['name'], data=rd_file(a['name'])))
ents.append(trailer)

o2 = bytearray()
for e in ents:
    nb = e['name'].encode() + b'\0'
    h = b'070701' + b''.join(b'%08X' % v for v in (e['ino'], e['mode'], e['uid'], e['gid'], e['nl'], e['mt'], len(e['data']), e['dmj'], e['dmn'], e['rmj'], e['rmn'], len(nb), e['ck']))
    c = h + nb; c += b'\0' * (P(len(c), 4) - len(c)); c += e['data']; c += b'\0' * (P(len(e['data']), 4) - len(e['data']))
    o2 += c
gz = gzip.compress(bytes(o2), 9, mtime=0)
sha = hashlib.sha1(kernel + gz + second).digest()
hdr = bytearray(d[:ps]); struct.pack_into('<8I', hdr, 8, ks, ka, len(gz), ra, ss, sa, ta, ps); hdr[576:608] = sha + b'\0' * 12
img = bytes(hdr) + kernel + b'\0' * (P(ks, ps) - ks) + gz + b'\0' * (P(len(gz), ps) - len(gz)) + second
assert len(img) <= 16 * 1024 * 1024, 'no cabe en la particion BOOTIMG (16 MB)'
os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
open(out, 'wb').write(img); print('escrito', os.path.normpath(out), len(img), 'bytes; sha1', hashlib.sha1(img).hexdigest())
