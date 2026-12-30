#!/usr/bin/env python3
"""Construye la imagen de sistema limpia (particion ANDROID, ext4 de 1 GB) a partir de la original.

Uso:  python system/build_system.py [imagen_original] [salida]
      (por defecto: base/android_part.img  ->  dist/android_clean.img)

Que hace (todo declarado en system/overlay.json):
  1. Copia la imagen original (la original no se toca).
  2. La monta en bucle y EXTRAE el payload de Alexa (viva-alexa, SDK, modelos, mosquitto) a dist/alexa_payload.tar.
  3. Borra el software de Viva y Dropbear.
  4. Instala SystemUI, Ajustes y Launcher3 de AOSP 6.0 y la app HomixBridge (system/apps/).
  5. Anade a build.prop las propiedades de adb por USB y de la barra de navegacion.
  6. Desmonta, comprueba el sistema de ficheros con e2fsck y verifica el resultado.

Requisitos: montar un ext4 en bucle necesita root. En Windows/macOS se hace dentro de un contenedor Docker
(imagen debian:stable-slim, con --privileged); en Linux como root se ejecuta directamente (USE_DOCKER=1 fuerza Docker).
"""
import argparse, hashlib, json, os, shutil, subprocess, sys, shlex

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LABEL = "u:object_r:system_file:s0"


def sha1(path):
    h = hashlib.sha1()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def make_script(ov, sums, tar_name):
    q = shlex.quote
    s = ["set -e", "export DEBIAN_FRONTEND=noninteractive",
         "command -v setfattr >/dev/null 2>&1 && command -v e2fsck >/dev/null 2>&1 || "
         "{ apt-get update -qq >/dev/null 2>&1; apt-get install -y -qq e2fsprogs attr >/dev/null 2>&1; }",
         "mkdir -p /mnt/s",
         # Inside a Docker container udev does not run, so a newly allocated /dev/loopN may not exist in /dev yet.
         "ld=$(losetup -f 2>/dev/null || true); "
         "case \"$ld\" in /dev/loop[0-9]*) [ -b \"$ld\" ] || mknod -m 660 \"$ld\" b 7 \"${ld#/dev/loop}\" 2>/dev/null || true ;; "
         "*) for i in 0 1 2 3 4 5 6 7; do [ -b /dev/loop$i ] || mknod -m 660 /dev/loop$i b 7 $i 2>/dev/null || true; done ;; esac",
         "mount -o loop /img/OUT /mnt/s", "cd /mnt/s",
         "label() { setfattr -n security.selinux -v 0s$(printf '%s\\0' %s | base64) \"$1\" 2>/dev/null || echo \"aviso: sin etiqueta SELinux en $1\"; }" % ('%s', q(LABEL)),
         "echo '== Extrayendo payload de Alexa'", "rm -rf /tmp/p; mkdir -p /tmp/p",
         "if [ -e bin/SampleApp ] && [ ! -e bin/viva-alexa ]; then sa=1; else sa=0; fi"]
    # The Alexa payload depends on the firmware: older versions use another program and have no broker. Only pack it whole.
    files = ov["alexa_payload"]["files"]
    sample = ov["sample_app"]
    s.append("if [ $sa = 1 ]; then")
    for n in sample["payload"]:
        s.append("tr -d '\\r' < /src/sampleapp/%s > /tmp/p/%s && chmod 755 /tmp/p/%s" % (n, n, n))
    s.append("touch /tmp/p/sampleapp")
    s.append("tar -C /tmp/p -cf /img/%s . && echo '  Alexa de este firmware (SampleApp): se queda en /system; payload: sus scripts'" % q(tar_name))
    s.append("elif %s; then" % " && ".join("[ -e %s ]" % q(it["src"]) for it in files))
    for it in files:
        s.append("cp -a %s /tmp/p/%s" % (q(it["src"]), q(it["dst"])))
    s.append("rm -f /tmp/p/models/D5P*")          # never ship an audio chip update
    s.append("tar -C /tmp/p -cf /img/%s . && echo \"  payload: %s\"" % (q(tar_name), tar_name))
    s.append("else echo '  este firmware no trae la Alexa compatible: se omite (el resto de Homix funciona igual)'; fi")
    s.append("echo '== Borrando Viva y Dropbear'")
    viva = {k: v for k, v in ov["viva_alexa_keep"].items() if k != "descripcion"}
    s.append("if [ -e bin/viva-alexa ]; then : > bin/viva-alexa.homix; fi")   # bin/viva-alexa itself is removed first
    for p in ov["remove"]:
        cmd = "if [ -e %s ] || [ -L %s ]; then rm -rf %s && echo \"  borrado %s\"; else echo \"  (no existia) %s\"; fi" % ((q(p),) * 3 + (p, p))
        if p in viva:
            cmd = ("if [ -e bin/viva-alexa.homix ] && [ -d %s ]; then find %s -type f ! -name %s -delete; find %s -mindepth 1 -type d -empty -delete; "
                   "echo \"  %s: solo queda %s\"; else %s; fi" % (q(p), q(p), q(viva[p]), q(p), p, viva[p], cmd))
        if p in sample["keep"]:
            cmd = "if [ $sa = 1 ]; then echo \"  conservado %s\"; else %s; fi" % (p, cmd)
        s.append(cmd)
    s.append("echo '== Instalando apps'")
    for it in ov["install"]:
        dst = it["dst"]; d = os.path.dirname(dst)
        # una app antigua puede traer oat/ (odex) que no casaria con el APK nuevo
        s += ["rm -rf %s/oat" % q(d), "mkdir -p %s" % q(d), "chown 0:0 %s && chmod 755 %s && label %s" % (q(d), q(d), q(d)),
              "cp /src/%s %s" % (q(it["src"]), q(dst)),
              "chown 0:0 %s && chmod 644 %s && label %s && echo \"  instalado %s\"" % (q(dst), q(dst), q(dst), dst)]
    s.append("echo '== build.prop'")
    for line in ov["build_prop_append"]:
        if line.strip() and not line.startswith('#'):
            s.append("grep -qxF %s build.prop || printf '%%s\\n' %s >> build.prop" % (q(line), q(line)))
        else:
            s.append("printf '%%s\\n' %s >> build.prop" % q(line))
    s += ["echo '== Verificacion'", "ok=1"]
    for p in ov["remove"]:
        cmd = "[ ! -e %s ] || { echo \"FALLO: sigue existiendo %s\"; ok=0; }" % (q(p), p)
        if p in viva:
            cmd = ("if [ -e bin/viva-alexa.homix ]; then [ -n \"$(find %s -type f -name %s)\" ] || { echo \"FALLO: falta %s/%s\"; ok=0; }; else %s; fi"
                   % (q(p), q(viva[p]), p, viva[p], cmd))
        if p in sample["keep"]:
            cmd = "if [ $sa = 1 ]; then [ -e %s ] || { echo \"FALLO: falta %s\"; ok=0; }; else %s; fi" % (q(p), p, cmd)
        s.append(cmd)
    for p in sample["needs"]:
        s.append("[ $sa = 0 ] || [ -e %s ] || { echo \"FALLO: falta %s\"; ok=0; }" % (q(p), p))
    for it in ov["install"]:
        s.append("[ \"$(sha1sum %s | cut -d' ' -f1)\" = %s ] || { echo \"FALLO: hash de %s\"; ok=0; }" % (q(it["dst"]), q(sums[it["src"]]), it["dst"]))
    for line in ov["build_prop_append"]:
        if line.strip() and not line.startswith('#'):
            s.append("grep -qxF %s build.prop || { echo \"FALLO: falta en build.prop: %s\"; ok=0; }" % (q(line), line))
    s += ["rm -f bin/viva-alexa.homix", "df -h /mnt/s | tail -1", "cd /", "sync", "umount /mnt/s",
          # La imagen original ya trae el aviso "Padding at end of inode bitmap is not set" (make_ext4fs): es inocuo y
          # se acepta; cualquier otro error de e2fsck invalida la imagen.
          "e2fsck -fn /img/OUT > /tmp/fsck.txt 2>&1 || true",
          "bad=$(grep -c 'Fix? no' /tmp/fsck.txt || true); pad=$(grep -c 'Padding at end of inode bitmap is not set' /tmp/fsck.txt || true)",
          "if [ \"$bad\" = \"$pad\" ]; then echo \"e2fsck: sin errores (solo el aviso de relleno del bitmap, que ya trae la imagen original)\"; "
          "else cat /tmp/fsck.txt; echo 'FALLO: e2fsck encontro errores'; ok=0; fi",
          "[ \"$ok\" = 1 ] && echo 'VERIFICACION OK' || { echo 'VERIFICACION CON ERRORES'; exit 1; }"]
    return "\n".join(s) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("base", nargs="?", default=os.path.join(ROOT, "base", "android_part.img"))
    ap.add_argument("out", nargs="?", default=os.path.join(ROOT, "dist", "android_clean.img"))
    a = ap.parse_args()
    base, out = os.path.abspath(a.base), os.path.abspath(a.out)

    if not os.path.isfile(base):
        sys.exit("No existe la imagen original: %s\nObtenla de tu backup con: python homix.py extract <backup>  (or run python homix.py)" % base)
    with open(base, 'rb') as f:
        f.seek(1024 + 56); magic = f.read(2)
    if magic != b'\x53\xef':
        sys.exit("%s no parece una imagen ext4" % base)
    ov = json.load(open(os.path.join(HERE, "overlay.json"), encoding="utf-8"))
    sums = {}
    for it in ov["install"]:
        p = os.path.join(HERE, it["src"])
        if not os.path.isfile(p):
            sys.exit("Falta %s (ver docs/IMAGEN_LIMPIA.md)" % p)
        sums[it["src"]] = sha1(p)

    os.makedirs(os.path.dirname(out), exist_ok=True)
    print("Copiando %s -> %s (%d MB)..." % (base, out, os.path.getsize(base) >> 20))
    shutil.copyfile(base, out)
    tar_name = "alexa_payload.tar"
    old = os.path.join(os.path.dirname(out), tar_name)
    if os.path.exists(old):
        os.remove(old)          # never keep the payload of a previous build from another firmware
    script = make_script(ov, sums, tar_name).replace("/img/OUT", "/img/" + os.path.basename(out))

    if sys.platform.startswith("linux") and hasattr(os, "geteuid") and os.geteuid() == 0 and not os.environ.get("USE_DOCKER"):
        d = os.path.dirname(out)
        script = script.replace("/img/" + os.path.basename(out), out).replace("/img/" + tar_name, d + "/" + tar_name).replace("/src/", HERE + "/")
        cmd = ["sh", "-s"]
    else:
        cmd = ["docker", "run", "--rm", "-i", "--privileged",
               "-v", "%s:/img" % os.path.dirname(out), "-v", "%s:/src:ro" % HERE, "debian:stable-slim", "sh", "-s"]
    r = subprocess.run(cmd, input=script.encode(), env=dict(os.environ, MSYS_NO_PATHCONV="1"))
    if r.returncode != 0:
        sys.exit("La construccion fallo (codigo %d). Imagen parcial en %s: no la flashees." % (r.returncode, out))
    print("\nListo: %s\n  sha1 %s\nPayload Alexa: %s" % (out, sha1(out), old if os.path.exists(old) else "no incluido en este firmware"))


if __name__ == "__main__":
    main()
