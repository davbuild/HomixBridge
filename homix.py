#!/usr/bin/env python3
"""Homix Bridge installer: check the computer -> back up the hub -> build the images -> flash the hub.

Usage (this is the only thing you need to run; Windows and Linux):
  python homix.py                 automatic: checks, backup, build, flash, first boot
  python homix.py doctor          only check the computer
  python homix.py backup [DIR]    only back up the hub (whole eMMC + preloader) -> backup/
  python homix.py extract BACKUP  split a backup into base/boot_part.img + base/android_part.img
  python homix.py build [--apk]   build dist/boot.img, dist/android_clean.img, dist/alexa_payload.tar
  python homix.py flash           flash the built images (uses backup/)
  python homix.py data            copy the Alexa payload to /data/local/avs of the hub (adb)

The hub is read and written through the MediaTek preloader with mtkclient (open source, installed once into .tools/).
The flash starts after a 10 s countdown (Ctrl+C cancels); your backup is never modified.
"""
import argparse
import re
import threading
import glob
import hashlib
import os
import platform
import shutil
import struct
import tarfile
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.join(ROOT, "base")
DIST = os.path.join(ROOT, "dist")
WIN = os.name == "nt"
MiB = 1 << 20
GiB = 1 << 30

# Partition layout of the hub (MT7623N eMMC, user area)
BOOT_OFF, BOOT_SIZE = 0x1D00000, 16 * MiB              # mmcblk0p7
ANDROID_OFF, ANDROID_SIZE = 0x8000000, 1 * GiB          # mmcblk0p19
STOCK_BOOT_SHA1 = "01309e94e58fc506176398fc98d53a6cf98a74bf"   # factory boot of the 2022-03 firmware, the tested one
BUILT_BOOT_SHA1 = "35dde817133352d0e43203f295690dc895307340"   # what build_boot.py gives from the factory boot
BB = "/system/bin/busybox"

P_BOOT = os.path.join(BASE, "boot_part.img")
P_ANDROID = os.path.join(BASE, "android_part.img")
O_BOOT = os.path.join(DIST, "boot.img")
O_SYSTEM = os.path.join(DIST, "android_clean.img")
O_PAYLOAD = os.path.join(DIST, "alexa_payload.tar")


# ----------------------------------------------------------------------------- output helpers
def say(m=""):
    print(m, flush=True)


def ok(m):
    say("  [ OK ] " + m)


def warn(m):
    say("  [WARN] " + m)


def bad(m):
    say("  [FAIL] " + m)


def die(m):
    say("\nERROR: " + m)
    sys.exit(1)


def ask(prompt, default=""):
    try:
        v = input(prompt + (" [%s]" % default if default else "") + ": ").strip()
    except EOFError:
        v = ""
    return v or default


AUTO = True   # fully automatic: questions with a default are answered with it (python homix.py --interactive to be asked)


def step(n, total, title, text=""):
    say("\n" + "=" * 72)
    say(" [%d/%d] %s" % (n, total, title))
    say("=" * 72)
    if text:
        say(text)


def countdown(msg, n=10):
    for i in range(n, 0, -1):
        print("\r  %s in %2d s  (Ctrl+C to cancel)" % (msg, i), end="", flush=True)
        time.sleep(1)
    print("\r" + " " * 70)


def confirm(prompt, default=False):
    if AUTO:
        say("%s -> %s (automatic)" % (prompt.strip(), "yes" if default else "no"))
        return default
    v = ask(prompt + (" (Y/n)" if default else " (y/N)")).lower()
    return default if not v else v in ("y", "yes", "s", "si", "sí")


def sha1_file(path, offset=0, size=None):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        f.seek(offset)
        left = size if size is not None else os.path.getsize(path) - offset
        while left > 0:
            b = f.read(min(8 * MiB, left))
            if not b:
                break
            h.update(b)
            left -= len(b)
    return h.hexdigest()


def copy_range(src, off, size, dst, dst_off=0, label=""):
    """Copy `size` bytes of src@off into dst@dst_off (dst is created/truncated only when dst_off == 0 and size is the
    whole file; open it yourself with r+b to patch in place)."""
    with open(src, "rb") as a, open(dst, "r+b" if os.path.exists(dst) else "wb") as b:
        a.seek(off)
        b.seek(dst_off)
        done = 0
        while done < size:
            chunk = a.read(min(8 * MiB, size - done))
            if not chunk:
                raise IOError("unexpected end of %s" % src)
            b.write(chunk)
            done += len(chunk)
            if label:
                print("\r  %s %d / %d MB" % (label, done >> 20, size >> 20), end="", flush=True)
        if label:
            print()


def run(cmd, **kw):
    kw.setdefault("env", dict(os.environ, MSYS_NO_PATHCONV="1"))
    return subprocess.run(cmd, **kw)


def capture(cmd, timeout=60):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, errors="replace")
        return r.returncode, (r.stdout or "").replace("\r", "")
    except (OSError, subprocess.TimeoutExpired):
        return 127, ""


# ----------------------------------------------------------------------------- tool lookup / install
def which(name):
    p = shutil.which(name)
    if p:
        return p
    pats = []
    if WIN:
        la = os.environ.get("LOCALAPPDATA", "")
        pf = os.environ.get("ProgramFiles", "C:\\Program Files")
        if name == "adb":
            pats = [os.path.join(la, "Microsoft", "WinGet", "Packages", "Google.PlatformTools*", "platform-tools", "adb.exe"),
                    os.path.join(la, "Android", "Sdk", "platform-tools", "adb.exe")]
        elif name == "docker":
            pats = [os.path.join(pf, "Docker", "Docker", "resources", "bin", "docker.exe")]
        elif name == "bash":
            pats = [os.path.join(pf, "Git", "bin", "bash.exe")]
    pats.append(os.path.join(ROOT, "platform-tools", "adb.exe" if WIN else "adb") if name == "adb" else "")
    for pat in pats:
        for hit in glob.glob(pat) if pat else []:
            return hit
    return None


def linux_pm():
    for pm in ("apt-get", "dnf", "pacman", "zypper"):
        if shutil.which(pm):
            return pm
    return None


PKG = {  # tool -> {winget id | package manager -> package}
    "python": {"winget": "Python.Python.3.12", "apt-get": "python3", "dnf": "python3", "pacman": "python", "zypper": "python3", "brew": "python"},
    "adb": {"winget": "Google.PlatformTools", "apt-get": "adb", "dnf": "android-tools", "pacman": "android-tools", "zypper": "android-tools", "brew": "--cask android-platform-tools"},
    "docker": {"winget": "Docker.DockerDesktop", "apt-get": "docker.io", "dnf": "docker", "pacman": "docker", "zypper": "docker", "brew": "--cask docker"},
    "jdk": {"winget": "Microsoft.OpenJDK.17", "apt-get": "openjdk-17-jdk-headless", "dnf": "java-17-openjdk-devel", "pacman": "jdk17-openjdk", "zypper": "java-17-openjdk-devel", "brew": "openjdk@17"},
}


def install_cmd(tool):
    p = PKG[tool]
    if WIN:
        if not shutil.which("winget"):
            return None
        return ["winget", "install", "-e", "--id", p["winget"], "--accept-package-agreements", "--accept-source-agreements"]
    if sys.platform == "darwin":
        return ["brew", "install"] + p["brew"].split() if shutil.which("brew") else None
    pm = linux_pm()
    if not pm:
        return None
    sudo = [] if hasattr(os, "geteuid") and os.geteuid() == 0 else ["sudo"]
    if pm == "apt-get":
        return sudo + ["apt-get", "install", "-y", p[pm]]
    if pm == "pacman":
        return sudo + ["pacman", "-S", "--noconfirm", p[pm]]
    return sudo + [pm, "install", "-y", p[pm]]


def offer_install(tool, why):
    cmd = install_cmd(tool)
    if not cmd:
        say("      Install '%s' manually (%s)." % (tool, why))
        return False
    say("      Can be installed with:  " + " ".join(cmd))
    if confirm("      Run it now?", True):
        return run(cmd).returncode == 0
    return False


# ----------------------------------------------------------------------------- doctor
class Report:
    def __init__(self):
        self.failed = []

    def ok(self, m):
        ok(m)

    def warn(self, m):
        warn(m)

    def fail(self, m, fix=None):
        bad(m)
        self.failed.append(m)
        if fix:
            say("         -> " + fix)


def ps_json(script):
    """Run a PowerShell snippet that emits JSON; always returns a list."""
    import json
    rc, out = capture(["powershell", "-NoProfile", "-NonInteractive", "-Command", script + " | ConvertTo-Json -Compress"], 120)
    out = out.strip()
    if rc or not out:
        return []
    try:
        v = json.loads(out)
    except ValueError:
        return []
    return v if isinstance(v, list) else [v]


def adb_devices():
    adb = which("adb")
    if not adb:
        return []
    capture([adb, "start-server"], 30)
    _, out = capture([adb, "devices"], 30)
    res = []
    for line in out.splitlines()[1:]:
        parts = line.split("\t")
        if len(parts) == 2:
            res.append((parts[0], parts[1].strip()))
    return res


def start_docker(d):
    """Try to start the Docker daemon and wait for it. Returns the exit code of 'docker info'."""
    say("      Docker is not running: starting it (up to 3 minutes)...")
    try:
        if WIN:
            for c in (os.path.join(os.environ.get("ProgramFiles", "C:\\Program Files"), "Docker", "Docker", "Docker Desktop.exe"),):
                if os.path.isfile(c):
                    subprocess.Popen([c])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-a", "Docker"])
        else:
            sudo = [] if os.geteuid() == 0 else ["sudo"]
            subprocess.run(sudo + ["systemctl", "start", "docker"])
    except OSError:
        return 1
    end = time.time() + 180
    while time.time() < end:
        if capture([d, "info"], 30)[0] == 0:
            return 0
        time.sleep(5)
    return 1


def doctor(need_build=True, need_apk=False):
    r = Report()
    say("\n== Checking your system (%s)" % platform.platform())

    if sys.version_info >= (3, 8):
        ok("Python %s" % platform.python_version())
    else:
        r.fail("Python 3.8+ required (found %s)" % platform.python_version())
    try:
        import venv, ensurepip   # noqa: F401  (mtkclient is installed in a private venv)
        ok("Python venv module available")
    except ImportError:
        r.fail("the Python 'venv' module is missing", "Linux: install python3-venv (apt) and run again")

    free = shutil.disk_usage(ROOT).free
    need = 8 * GiB
    (ok if free >= need else bad)("Free disk space %.1f GB (need about %d GB)" % (free / GiB, need // GiB))
    if free < need:
        r.failed.append("disk")

    if need_build:
        root_linux = sys.platform.startswith("linux") and hasattr(os, "geteuid") and os.geteuid() == 0 and not os.environ.get("USE_DOCKER")
        if root_linux:
            ok("Running as root on Linux: the system image is built without Docker")
        else:
            d = which("docker")
            if not d:
                offer_install("docker", "needed to build the system image")
                r.fail("Docker not found (needed to loop-mount the ext4 image; or run on Linux as root)",
                       "install Docker" + (" Desktop (needs WSL2; a reboot may be required), start it, then rerun" if WIN else " and rerun"))
            else:
                rc, _ = capture([d, "info"], 60)
                if rc != 0:
                    rc = start_docker(d)
                if rc == 0:
                    ok("Docker is installed and the daemon is running")
                else:
                    r.fail("Docker is installed but its daemon is not running", "start Docker Desktop / the docker service and retry")

    # adb is only used after the flash, to install the Alexa payload on the hub (it has root adb once flashed)
    adb = which("adb")
    if adb:
        ok("adb: " + adb)
    elif offer_install("adb", "used after the flash to install the Alexa payload") and which("adb"):
        ok("adb installed")
    else:
        r.fail("adb not found (Android platform-tools)", "install Android platform-tools and put adb in PATH (reopen the terminal)")

    if need_apk:
        if shutil.which("javac") and shutil.which("keytool"):
            ok("JDK found")
        else:
            r.fail("JDK 17 not found (only needed with --apk)")
        sdk = os.environ.get("ANDROID_SDK") or os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
        if sdk and os.path.isdir(os.path.join(sdk, "platforms", "android-23")):
            ok("Android SDK platform 23: " + sdk)
        else:
            r.fail("Android SDK with platform 23 + build-tools not found (set ANDROID_SDK); only needed with --apk")
        if WIN and not which("bash"):
            r.fail("bash (Git for Windows) not found; only needed with --apk")

    (check_usb_windows if WIN else check_usb_linux if sys.platform.startswith("linux") else check_usb_other)(r)

    say("")
    if r.failed:
        say("Doctor: %d problem(s) must be fixed first." % len(r.failed))
    else:
        say("Doctor: everything needed is in place.")
    return not r.failed


def check_usb_windows(r):
    say("  -- USB access to the MediaTek preloader (Windows)")
    drv = ps_json("Get-CimInstance Win32_SystemDriver | Where-Object { $_.Name -like 'UsbDk*' -or $_.Name -like 'libusb*' } | Select-Object Name,State")
    if drv:
        ok("libusb-compatible driver present (%s)" % drv[0].get("Name"))
    else:
        warn("no UsbDk / libusb driver found. mtkclient needs one to talk to the hub in preloader mode: install UsbDk "
             "(https://github.com/daynix/UsbDk/releases) before the backup step. See also https://github.com/bkerler/mtkclient")
    devs = ps_json("Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -like '*VID_0E8D*' } | Select-Object Status,FriendlyName,InstanceId")
    bad_dev = [d for d in devs if d.get("Status") in ("Error", "Degraded")]
    for d in bad_dev:
        warn("USB device %s shows a driver problem (status %s); install UsbDk, then replug the hub" % (d.get("FriendlyName") or d.get("InstanceId"), d.get("Status")))


def check_usb_linux(r):
    say("  -- USB access to the MediaTek preloader (Linux)")
    rc, out = capture(["ldconfig", "-p"], 20)
    if "libusb-1.0" in out:
        ok("libusb-1.0 found")
    else:
        warn("libusb-1.0 not found: install libusb-1.0-0 (apt) / libusb1 (dnf) / libusb (pacman)")
    rules = glob.glob("/etc/udev/rules.d/*") + glob.glob("/lib/udev/rules.d/*") + glob.glob("/usr/lib/udev/rules.d/*")
    has_rule = False
    for f in rules:
        try:
            t = open(f, errors="replace").read().lower()
        except OSError:
            continue
        if "0e8d" in t:
            has_rule = True
            break
    if has_rule:
        ok("udev rule for MediaTek (VID 0e8d) found")
    else:
        warn("no udev rule for MediaTek (VID 0e8d): without it the hub is only accessible as root")
        if confirm("      Install /etc/udev/rules.d/72-homix-mtk.rules now (needs sudo)?", True):
            install_udev()
    rc, out = capture(["systemctl", "is-active", "ModemManager"], 10)
    if out.strip() == "active":
        warn("ModemManager is running: it can grab the MediaTek preloader port. 'sudo systemctl stop ModemManager' during the "
             "backup/flash (the udev rule above also tells it to ignore the device)")
    else:
        ok("ModemManager is not interfering")


def check_usb_other(r):
    warn("USB access checks are only implemented for Windows and Linux")


def install_udev():
    rule = ('# Homix Bridge: MediaTek devices (preloader / BROM / adb)\n'
            'SUBSYSTEM=="usb", ATTR{idVendor}=="0e8d", MODE="0666", GROUP="plugdev", ENV{ID_MM_DEVICE_IGNORE}="1"\n'
            'SUBSYSTEM=="tty", ATTRS{idVendor}=="0e8d", MODE="0666", GROUP="plugdev", ENV{ID_MM_DEVICE_IGNORE}="1"\n')
    tmp = os.path.join(DIST, "72-homix-mtk.rules")
    os.makedirs(DIST, exist_ok=True)
    open(tmp, "w").write(rule)
    sudo = [] if os.geteuid() == 0 else ["sudo"]
    if run(sudo + ["cp", tmp, "/etc/udev/rules.d/72-homix-mtk.rules"]).returncode == 0:
        run(sudo + ["udevadm", "control", "--reload-rules"])
        run(sudo + ["udevadm", "trigger"])
        ok("udev rule installed; replug the hub")


# ----------------------------------------------------------------------------- backup handling
def is_boot(path):
    with open(path, "rb") as f:
        return f.read(8) == b"ANDROID!"


def is_ext4(path, off=0):
    with open(path, "rb") as f:
        f.seek(off + 1024 + 56)
        return f.read(2) == b"\x53\xef"


def resolve_backup(path):
    path = os.path.expanduser(path.strip().strip("\"'"))
    info = {"full": None, "boot": None, "android": None, "preloader": None}
    files = []
    if os.path.isdir(path):
        files = [os.path.join(path, n) for n in sorted(os.listdir(path)) if os.path.isfile(os.path.join(path, n))]
    elif os.path.isfile(path):
        files = [path] + [os.path.join(os.path.dirname(path), n) for n in sorted(os.listdir(os.path.dirname(path) or "."))
                          if "preloader" in n.lower() and n.lower().endswith(".bin")]
    else:
        return None
    for f in files:
        n = os.path.basename(f).lower()
        try:
            size = os.path.getsize(f)
        except OSError:
            continue
        if "preloader" in n and n.endswith(".bin"):
            info["preloader"] = info["preloader"] or f
        elif size >= ANDROID_OFF + ANDROID_SIZE and n.endswith((".bin", ".img")):
            info["full"] = info["full"] or f
        elif size == BOOT_SIZE and is_boot(f):
            info["boot"] = info["boot"] or f
        elif size == ANDROID_SIZE and is_ext4(f):
            info["android"] = info["android"] or f
    return info


def gpt_partitions(f):
    """{name: (offset, size)} from the GPT of a full eMMC dump; empty if there is no GPT."""
    with open(f, "rb") as fh:
        fh.seek(512)
        head = fh.read(92)
        if head[:8] != b"EFI PART":
            return {}
        lba, num, size = struct.unpack_from("<QII", head, 72)
        fh.seek(lba * 512)
        table = fh.read(num * size)
    parts = {}
    for i in range(num):
        e = table[i * size:(i + 1) * size]
        first, last = struct.unpack_from("<QQ", e, 32)
        if first:
            parts[e[56:128].decode("utf-16le").rstrip("\0")] = (first * 512, (last - first + 1) * 512)
    return parts


def validate_full(f):
    with open(f, "rb") as fh:
        fh.seek(BOOT_OFF)
        if fh.read(8) != b"ANDROID!":
            return "no Android boot image at 0x%X: this is not a full eMMC dump of the hub" % BOOT_OFF
    if not is_ext4(f, ANDROID_OFF):
        return "no ext4 system partition at 0x%X in the dump" % ANDROID_OFF
    parts = gpt_partitions(f)   # the flash writes at fixed offsets: another firmware must have the same layout there
    if parts.get("BOOTIMG") != (BOOT_OFF, BOOT_SIZE) or parts.get("ANDROID") != (ANDROID_OFF, ANDROID_SIZE):
        return "the partition table of this firmware differs from the supported one (BOOTIMG / ANDROID)"
    return None


def cmd_extract(backup):
    info = resolve_backup(backup) if isinstance(backup, str) else backup
    if not info or not (info["full"] or (info["boot"] and info["android"])):
        die("No usable backup found in %r. Expected a full eMMC dump (e.g. homix_emmc_full.bin) or boot_part.img + android_part.img." % backup)
    os.makedirs(BASE, exist_ok=True)
    if info["full"]:
        err = validate_full(info["full"])
        if err:
            die(err)
        say("\n== Extracting partitions from %s" % info["full"])
        for old in (P_BOOT, P_ANDROID):
            if os.path.exists(old):
                os.remove(old)
        copy_range(info["full"], BOOT_OFF, BOOT_SIZE, P_BOOT, label="boot   ")
        copy_range(info["full"], ANDROID_OFF, ANDROID_SIZE, P_ANDROID, label="android")
    else:
        say("\n== Using %s and %s" % (info["boot"], info["android"]))
        shutil.copyfile(info["boot"], P_BOOT)
        shutil.copyfile(info["android"], P_ANDROID)
    s = sha1_file(P_BOOT)
    if s == STOCK_BOOT_SHA1:
        ok("firmware 2022-03, the one tested on a hub (boot sha1 %s)" % s)
    else:
        warn("another firmware version (boot sha1 %s): your own boot and system are patched in place; not yet tested on a hub" % s)
    ok("base/boot_part.img and base/android_part.img ready")
    return info


# ----------------------------------------------------------------------------- build
def cmd_build(apk=False):
    for p in (P_BOOT, P_ANDROID):
        if not os.path.isfile(p):
            die("%s is missing: run 'python homix.py extract <backup>' first" % p)
    if apk:
        say("\n== Building the APK")
        bash = which("bash")
        if not bash:
            die("bash not found (Git for Windows provides it)")
        if run([bash, os.path.join(ROOT, "apk", "build.sh")]).returncode:
            die("APK build failed")
        shutil.copyfile(os.path.join(ROOT, "apk", "build", "HomixBridge.apk"), os.path.join(ROOT, "system", "apps", "HomixBridge.apk"))
    source = os.path.join(DIST, "source_boot.sha1")   # which firmware the images in dist/ come from
    if os.path.exists(source):
        os.remove(source)
    say("\n== Building boot.img")
    if run([sys.executable, "-I", os.path.join(ROOT, "boot", "build_boot.py")]).returncode:
        die("boot build failed. If your boot was already modified, use the factory one (see base/README.md).")
    if sha1_file(P_BOOT) == STOCK_BOOT_SHA1:
        got = sha1_file(O_BOOT)
        (ok if got == BUILT_BOOT_SHA1 else warn)("boot.img sha1 %s%s" % (got, "" if got == BUILT_BOOT_SHA1 else " (expected %s)" % BUILT_BOOT_SHA1))
    say("\n== Building the clean system image (this takes a few minutes)")
    if run([sys.executable, "-I", os.path.join(ROOT, "system", "build_system.py")]).returncode:
        die("system build failed")
    with open(source, "w") as f:
        f.write(sha1_file(P_BOOT))
    ok("dist/boot.img and dist/android_clean.img ready")
    if not os.path.isfile(O_PAYLOAD):
        warn("Alexa is not available on this firmware version; Zigbee and the sensors are")


# ----------------------------------------------------------------------------- adb helpers
def A(*args, **kw):
    adb = which("adb") or die("adb not found")
    return run([adb] + list(args), **kw)


def adb_out(shell_cmd, timeout=600):
    adb = which("adb") or die("adb not found")
    rc, out = capture([adb, "shell", shell_cmd], timeout)
    return rc, out


def su(cmd, timeout=3600):
    return adb_out("su root " + cmd, timeout)


def wait_device(timeout=180, announce=True):
    adb = which("adb") or die("adb not found")
    if announce:
        say("  waiting for the hub on adb (USB)...")
    capture([adb, "start-server"], 30)
    end = time.time() + timeout
    while time.time() < end:
        if any(s == "device" for _, s in adb_devices()):
            return True
        time.sleep(3)
    return False


def wait_for_hub(what="the hub"):
    """Block until the hub shows up on adb (e.g. while the user reboots/replugs it). Ctrl+C cancels."""
    if wait_device(8, announce=False):
        return
    say("\n  %s is not visible over adb." % what.capitalize())
    say("  Connect it by USB and (re)start it now. I will wait; press Ctrl+C to cancel.")
    n = 0
    while not wait_device(30, announce=False):
        n += 1
        if any(st == "unauthorized" for _, st in adb_devices()):
            say("  ...the device is unauthorized: accept the adb prompt on its screen.")
        else:
            say("  ...still waiting (%d s)" % (n * 30))


def require_root_adb():
    wait_for_hub()
    _, out = su(BB + " id")
    if "uid=0" not in out:
        say("\n  'su root' is not available over adb on this hub.")
        say("  (the new boot image, which provides root over adb, is not running on the hub yet)")
        die("hub without root over adb")
    ok("hub connected over adb with root")


def make_certs(avs):
    """TLS certificates for Alexa's broker: a hub never used with the original system has none."""
    with open(os.path.join(ROOT, "alexa", "make_certs.sh"), "rb") as f:
        script = f.read().replace(b"\r\n", b"\n")
    local = os.path.join(DIST, "make_certs.sh")
    with open(local, "wb") as f:
        f.write(script)
    if A("push", local, "/data/local/tmp/make_certs.sh").returncode:
        die("push failed")
    _, out = su("sh /data/local/tmp/make_certs.sh %s/openssl.conf 2>&1; rm /data/local/tmp/make_certs.sh" % avs)
    say(out.strip())
    if "certificates created for" not in out and "already there" not in out:
        warn("could not create the certificates: Alexa will not start until  python homix.py data  succeeds")


def wait_boot_completed():
    """adb shows up early in the first boot, while /data may still be a temporary one: anything written there is lost."""
    say("  Waiting for Android to finish booting...")
    t = time.time()
    while adb_out("getprop sys.boot_completed", 30)[1].strip() != "1":
        if time.time() - t > 900:
            die("Android did not finish booting in 15 minutes. When the hub shows its home screen, run  python homix.py data")
        time.sleep(5)


def cmd_data():
    if not os.path.isfile(O_PAYLOAD):
        die("%s missing: build first" % O_PAYLOAD)
    require_root_adb()
    wait_boot_completed()
    avs = "/data/local/avs"
    with tarfile.open(O_PAYLOAD) as t:
        sample = "./sampleapp" in t.getnames()   # firmware whose Alexa stays in /system: the payload is two scripts
    if " /data tmpfs " in adb_out("cat /proc/mounts", 30)[1]:
        die("/data is still the temporary one of the first boot: wait for the home screen and run  python homix.py data")
    say("== Installing the Alexa payload (%s)" % ("two small scripts" if sample else "about 350 MB"))
    if A("push", O_PAYLOAD, "/data/local/tmp/alexa_payload.tar").returncode:
        die("push failed")
    su("sh -c 'mkdir -p %s /data/app/avs/databases && %s tar -xf /data/local/tmp/alexa_payload.tar -C %s && rm -f /data/local/tmp/alexa_payload.tar'" % (avs, BB, avs))
    if su("%s test -x %s/viva-alexa && echo yes" % (BB, avs))[1].strip() != "yes":
        die("the Alexa payload was not unpacked on the hub")
    if A("push", os.path.join(ROOT, "alexa", "mosquitto.conf"), "/data/local/tmp/mosquitto.conf").returncode:
        die("push failed")
    su("sh -c 'cp /data/local/tmp/mosquitto.conf %s/mosquitto.conf && rm /data/local/tmp/mosquitto.conf; chmod 755 %s/viva-alexa %s/mosquitto; "
       "chmod -R a+rX %s; chmod 755 %s; chmod 644 %s/mosquitto.conf; chmod 777 /data/app/avs /data/app/avs/databases'" % ((avs,) * 6))
    if not sample:
        make_certs(avs)
    _, o = su("sh -c 'cd %s; %s sha1sum viva-alexa mosquitto'" % (avs, BB))
    say(o.strip())
    ok("Alexa payload installed. It starts by itself within a few minutes; then sign in (see the app / Home Assistant).")


def finish_after_flash():
    say("\nNow let the hub boot normally: unplug the USB cable and switch the hub OFF and ON again (power-cycle).")
    say("The first boot takes a few minutes. I wait until it shows up on adb%s." % (
        " and then install the Alexa payload" if os.path.isfile(O_PAYLOAD) else " (this firmware has no Alexa payload to install)"))
    wait_for_hub("the hub (after the flash)")
    ok("the hub booted with the new image and is on adb")
    if os.path.isfile(O_PAYLOAD):
        cmd_data()


# ----------------------------------------------------------------------------- wizard
HUB_EMMC_USER_SIZE = 0xEC000000   # user area of the hub's eMMC


def hub_to_preloader_mode(what):
    say("")
    say("  >>> ACTION NEEDED for %s: switch the hub OFF and ON again (power-cycle). <<<" % what)
    say("      It enters download mode by itself right after power-on. I am waiting for it (Ctrl+C to cancel).")


def hub_usb_present():
    """Is a MediaTek device (preloader or download agent) on the USB bus right now?"""
    if WIN:
        return bool(ps_json("Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue | "
                            "Where-Object InstanceId -like 'USB\\VID_0E8D*' | Select-Object InstanceId"))
    for f in glob.glob("/sys/bus/usb/devices/*/idVendor"):
        try:
            with open(f) as fh:
                if fh.read().strip() == "0e8d":
                    return True
        except OSError:
            pass
    return False


def wait_hub_off():
    """After a read or write the hub stays on, running the download agent. mtkclient would open that dead port and never
    see the preloader of the next power-on, so the hub must be OFF (gone from USB) before it starts."""
    if not hub_usb_present():
        return
    say("\n  >>> ACTION NEEDED: switch the hub OFF (leave it off until I ask). <<<")
    while hub_usb_present():
        time.sleep(1)
    ok("the hub is off")


MTK_DIR = os.path.join(ROOT, ".tools", "mtkclient")
MTK_URL = "https://github.com/bkerler/mtkclient/archive/refs/tags/v2.1.4.1.zip"   # mtkclient is not published on PyPI


def mtk_exe(install=True):
    """Open-source MediaTek tool (mtkclient), installed once into .tools/ in a private venv."""
    exe = os.path.join(MTK_DIR, "Scripts" if WIN else "bin", "mtk.exe" if WIN else "mtk")
    if os.path.isfile(exe):
        return exe
    if not install:
        return None
    say("  Installing the open-source MediaTek tool 'mtkclient' (one time, a few minutes, needs internet)...")
    os.makedirs(MTK_DIR, exist_ok=True)
    if run([sys.executable, "-m", "venv", MTK_DIR]).returncode:
        die("cannot create a Python venv for mtkclient (Linux: install python3-venv)")
    py = os.path.join(MTK_DIR, "Scripts" if WIN else "bin", "python.exe" if WIN else "python")
    if run([py, "-m", "pip", "install", MTK_URL]).returncode or not os.path.isfile(exe):
        die("could not install mtkclient with pip")
    return exe


MTK_SERIAL = None   # --serial [PORT]: force the serial (COM/tty) transport


def com_ports():
    """Serial ports that exist right now (fast, stdlib only)."""
    if not WIN:
        return set(glob.glob("/dev/ttyACM*")) | set(glob.glob("/dev/ttyUSB*"))
    ports = set()
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM")
        i = 0
        while True:
            try:
                ports.add(winreg.EnumValue(k, i)[1])
                i += 1
            except OSError:
                break
    except OSError:
        pass
    return ports


class PortWatch(threading.Thread):
    """Like SP Flash Tool does: watch ALL serial ports and note every one that appears while the tool is waiting."""

    def __init__(self):
        super().__init__(daemon=True)
        self.appeared, self.stop_flag = [], False

    def run(self):
        base = last = com_ports()
        t0 = time.time()
        while not self.stop_flag:
            cur = com_ports()
            if cur != last:
                print("\n  [ports %5.1fs] now present: %s" % (time.time() - t0, ", ".join(sorted(cur)) or "none"), flush=True)
                for port in sorted(cur - last):
                    if port not in base and port not in self.appeared:
                        self.appeared.append(port)
                last = cur
            time.sleep(0.05)


def mtk_once(args, info=None, what=None):
    """Run mtkclient once, echoing its output. Returns (exit code, status) with status one of:
    'done'  - it finished;
    'stuck' - it kept failing the preloader handshake (wrong transport);
    'race'  - the preloader port vanished before it could be opened (its window is only a few seconds);
    'retry' - it asked to disconnect and reconnect the device (normal on this chip: the first pass opens the door)."""
    env = dict(os.environ, PYTHONUNBUFFERED="1")
    mtk_exe()
    py = os.path.join(MTK_DIR, "Scripts" if WIN else "bin", "python.exe" if WIN else "python")
    p = subprocess.Popen([py, os.path.join(ROOT, "scripts", "mtk_wrap.py")] + args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
    buf, fails, opens, retry = b"", 0, 0, False
    first_open_fail = last_open_fail = None
    asked = [what is None]

    def ask():
        # The preloader window lasts only ~2.5 s, so the power-cycle is requested ONLY once mtkclient is up and listening.
        if not asked[0] and p.poll() is None:
            asked[0] = True
            hub_to_preloader_mode(what)
    fallback = threading.Timer(25, ask)
    fallback.daemon = True
    fallback.start()
    try:
        while True:
            ch = p.stdout.read(1)
            if not ch:
                break
            buf_probe = buf + ch
            if b"Waiting for PreLoader" in buf_probe or b"Port - Hint" in buf_probe:
                ask()
            sys.stdout.write(ch.decode("utf-8", "replace"))
            sys.stdout.flush()
            if ch in (b"\n", b"\r"):
                if b"Handshake failed" in buf:
                    fails += 1
                    if fails >= 6:
                        p.terminate()
                        p.wait()
                        return 1, "stuck"
                if b"could not open port" in buf:
                    opens += 1
                    m = re.search(rb"port '([^']+)'", buf)
                    if m and info is not None:
                        info["failed_port"] = m.group(1).decode()
                    now = time.time()
                    if first_open_fail is None or now - last_open_fail > 5:
                        first_open_fail = now   # a new burst of failures (the port appeared again)
                    last_open_fail = now
                    # Windows needs a moment to create the COM port after it appears: keep trying for a while before giving up
                    if time.time() - first_open_fail > 12:
                        p.terminate()
                        p.wait()
                        return 1, "race"
                if b"reconnect" in buf and b"Please disconnect" in buf:
                    retry = True
                buf = b""
            else:
                buf += ch
        rc = p.wait()
        return rc, ("retry" if retry else "done")
    except KeyboardInterrupt:
        p.terminate()
        die("Cancelled.")


def mtk_run(args, what="this step", max_passes=8):
    """Run mtkclient, power-cycling the hub as many times as it asks. On Windows the preloader is owned by the MediaTek VCOM
    driver, so the serial (COM) transport is tried first; on Linux raw USB is tried first. A transport that keeps failing the
    handshake is swapped for the other one."""
    args = list(args)
    if MTK_SERIAL:
        transports = [["--serialport" if MTK_SERIAL == "auto" else "--serialport=" + MTK_SERIAL]]
    elif WIN:
        transports = [["--serialport"], []]
    else:
        transports = [[], ["--serialport"]]
    ti, tried, forced = 0, set(), None
    wait_hub_off()
    for n in range(max_passes):
        extra = transports[ti]
        if forced and extra and extra[0].startswith("--serialport"):
            extra = ["--serialport=" + forced]
        watch = PortWatch()
        watch.start()
        info = {}
        try:
            rc, status = mtk_once(args + extra, info, what)
        finally:
            watch.stop_flag = True
        if status == "stuck":
            ti = (ti + 1) % len(transports)
            say("\n  The handshake keeps failing with this transport: trying the other one (serial COM/tty <-> raw USB).")
            continue
        if status == "race":
            if info.get("failed_port"):
                tried.add(info["failed_port"])
            cands = [x for x in watch.appeared if x not in tried and x in com_ports() | set(watch.appeared)]
            if not cands and info.get("failed_port"):
                cands = [info["failed_port"]]   # the port mtkclient itself detected is the real one: keep it
            forced = cands[0] if cands else None
            say("\n  The hub's download-mode window closed before that port could be opened (it only lasts a few seconds),")
            say("  Ports that appeared this pass: %s." % (", ".join(watch.appeared) or "none"))
            if forced:
                say("  Next pass I will use %s." % forced)
            say("  Next pass: I will start listening first and then tell you when to power-cycle.")
            continue
        if status == "retry":
            say("\n  mtkclient asked to reconnect the hub. This is normal on this chip (the first pass opens the door,")
            say("  the next one does the work). Next pass...")
            continue
        return rc
    say("\n  Giving up after %d passes. Check: the hub must enter download mode right after power-on; close anything else using it" % max_passes)
    say("  (SP Flash Tool, serial terminals) and send me the output above.")
    return 1


def cmd_backup_mtk(dest=None):
    dest = os.path.abspath(dest or os.path.join(ROOT, "backup"))
    os.makedirs(dest, exist_ok=True)
    full = os.path.join(dest, "homix_emmc_full.bin")
    boot0 = os.path.join(dest, "homix_boot0_preloader.bin")
    if shutil.disk_usage(dest).free < HUB_EMMC_USER_SIZE + GiB:
        die("not enough free disk space for the backup (%d MB)" % (HUB_EMMC_USER_SIZE >> 20))
    for f in (full, boot0):
        if os.path.exists(f):
            os.remove(f)
    mtk_exe()   # install the tool FIRST: the hub must not be rebooted before the tool is ready
    say("\n== Backing up your hub with mtkclient (reads only; nothing is written to the hub). Two reads: eMMC (~15 min), then preloader.")
    if mtk_run(["rf", full, "--disable_internal_flash"], "the backup, part 1 of 2 (whole eMMC)") or not os.path.isfile(full):
        die("mtkclient could not read the eMMC. Check the USB driver / that the hub was in preloader mode, and run again.")
    err = validate_full(full)
    if err:
        die("backup read but it does not look like a Homix hub eMMC: " + err)
    ok("eMMC read (%d MB)" % (os.path.getsize(full) >> 20))
    say("\nThe hub has to be power-cycled once more for the second read (the preloader).")
    if mtk_run(["r", "preloader", boot0, "--parttype", "boot1"], "the backup, part 2 of 2 (preloader)") or not os.path.isfile(boot0):
        warn("the preloader could not be read: the backup is usable for flashing, but not for a full restore of a bricked hub")
    ok("backup complete: " + dest)
    return dest


def flash_mtk(info, firmware=None):
    if not info or not info.get("full"):
        die("this method needs the FULL eMMC dump (backup/homix_emmc_full.bin).")
    err = validate_full(info["full"])
    if err:
        die(err)
    for f in (O_BOOT, O_SYSTEM):
        if not os.path.isfile(f):
            die("%s missing: build first" % f)
    source = os.path.join(DIST, "source_boot.sha1")
    built_from = None
    if os.path.isfile(source):
        with open(source) as f:
            built_from = f.read().strip()
    if firmware:
        # Images of ANOTHER hub's firmware (same board). Only the tested one may be transplanted, and only on request.
        err = validate_full(firmware["full"]) if firmware.get("full") else "--firmware needs a full eMMC dump"
        if err:
            die(err)
        if built_from != STOCK_BOOT_SHA1 or sha1_file(firmware["full"], BOOT_OFF, BOOT_SIZE) != STOCK_BOOT_SHA1:
            die("--firmware only works with the tested 2022-03 firmware: run  python homix.py extract <that backup>  "
                "and  python homix.py build  first")
        warn("flashing the 2022-03 system onto a hub whose backup holds another firmware")
    elif built_from != sha1_file(info["full"], BOOT_OFF, BOOT_SIZE):
        die("the images in dist/ were not built from this backup's firmware. Run  python homix.py extract <that backup>  "
            "and then  python homix.py build")
    out = os.path.join(DIST, "mtk")
    os.makedirs(out, exist_ok=True)
    region = os.path.join(out, "region.bin")
    start, length = BOOT_OFF, ANDROID_OFF + ANDROID_SIZE - BOOT_OFF
    say("Preparing the area between boot and system (%d MB) with the new images on top of your backup..." % (length >> 20))
    if os.path.exists(region):
        os.remove(region)
    copy_range(info["full"], start, length, region, label="copy    ")
    for off, img in ((BOOT_OFF, O_BOOT), (ANDROID_OFF, O_SYSTEM)):
        copy_range(img, 0, os.path.getsize(img), region, dst_off=off - start)
        if sha1_file(region, off - start, os.path.getsize(img)) != sha1_file(img):
            die("verification of the prepared image failed")
    mtk_exe()
    say("\nWriting ONLY the boot and system partitions (the rest of the eMMC, including your data, is not touched). ~10 min.")
    countdown("Flashing starts")
    if mtk_run(["wo", hex(start), hex(length), region], "flashing"):
        die("mtkclient reported an error while writing. Do not use the hub; run again, or restore your backup.")
    # mtkclient can exit successfully after a failed write, so read the area back and compare before the first boot.
    say("\nReading back what I wrote to check it (about 4 minutes, one more power-cycle).")
    check = os.path.join(out, "readback.bin")
    if os.path.exists(check):
        os.remove(check)
    if mtk_run(["ro", hex(start), hex(length), check], "checking the flash") or not os.path.isfile(check):
        die("could not read the flash back, so it is NOT verified. Do not boot the hub yet; run  python homix.py flash  again.")
    if os.path.getsize(check) != length or sha1_file(check) != sha1_file(region):
        die("the hub does NOT contain what I wrote. Do not boot it; run  python homix.py flash  again, or restore your backup.")
    os.remove(check)
    ok("flash finished and verified")


def cmd_install(args):
    T = 6
    say("=" * 72)
    say(" Homix Bridge - automatic installer")
    say(" Turns the Sercomm/Viva hub (MT7623N) into a home-automation bridge.")
    say(" I do everything and tell you what I am doing. I will only ask you to")
    say(" switch the hub off/on when it is needed, and I wait until you have.")
    say("=" * 72)

    step(1, T, "Checking this computer",
         "I check Python, Docker (to build the system image), the USB access to the hub and adb, and install what I can.")
    if not doctor(need_build=True, need_apk=args.apk):
        die("Fix the problems above and run  python homix.py  again.")

    step(2, T, "Backup of your hub",
         "The new system is built from YOUR original one, so first I make a full backup of the hub (read only) with mtkclient,\n"
         "an open-source MediaTek tool that I install once into .tools/ (needs internet only that first time).")
    if args.backup:
        info = resolve_backup(args.backup)
        if not info or not (info["full"] or (info["boot"] and info["android"])):
            die("No usable backup in %s" % args.backup)
        ok("using the backup you gave me: %s" % args.backup)
    else:
        mine = os.path.join(ROOT, "backup")
        existing = resolve_backup(mine) if os.path.isdir(mine) else None
        if existing and existing["full"] and not validate_full(existing["full"]):
            ok("a backup already exists in %s: reusing it (delete that folder to make a new one)" % mine)
            info = existing
        else:
            info = resolve_backup(cmd_backup_mtk())
    if not info["full"]:
        die("Flashing needs the full eMMC dump (homix_emmc_full.bin); run without --backup so I make one.")

    step(3, T, "Extracting your original boot and system", "I cut the two partitions I modify out of the backup.")
    cmd_extract(info)

    step(4, T, "Building the new images",
         "boot.img (adb over USB, Zigbee bridge, sensors, Alexa services) and the clean system image (Viva removed). A few minutes.")
    cmd_build(apk=args.apk)

    step(5, T, "Flashing the hub",
         "I write only the boot and system partitions through the MediaTek preloader. Your data and your backup are not touched.")
    flash_mtk(info)

    step(6, T, "First boot and Alexa payload")
    finish_after_flash()
    ok("all done")
    say("\nNext: open the Homix Bridge app on the hub and set your MQTT broker; point Zigbee2MQTT at tcp://<hub-ip>:6638")
    say("(adapter: ezsp). Details in README.md and docs/. Keep the backup/ folder: it is your way back.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", nargs="?", default="install", choices=["install", "doctor", "extract", "backup", "build", "flash", "data", "mtk"])
    ap.add_argument("path", nargs="?", help="backup folder/file (extract) or destination folder (backup)")
    ap.add_argument("--backup", help="use this existing backup (full eMMC dump, or folder containing it) instead of making one")
    ap.add_argument("--firmware", help="flash only: dist/ was built from this other hub's 2022-03 backup; put it on the hub of --backup")
    ap.add_argument("--serial", nargs="?", const="auto", help="use the serial (COM/tty) port of the preloader instead of raw USB; optionally give the port, e.g. COM6")
    ap.add_argument("--interactive", action="store_true", help="ask before each decision instead of the automatic defaults")
    ap.add_argument("--apk", action="store_true", help="also rebuild HomixBridge.apk (needs JDK 17 + Android SDK)")
    a = ap.parse_args()
    global AUTO, MTK_SERIAL
    AUTO = not a.interactive
    MTK_SERIAL = a.serial
    c = a.command
    if c == "install":
        cmd_install(a)
    elif c == "doctor":
        sys.exit(0 if doctor(need_apk=a.apk) else 1)
    elif c == "extract":
        cmd_extract(a.path or a.backup or die("usage: homix.py extract BACKUP"))
    elif c == "backup":
        cmd_backup_mtk(a.path)
    elif c == "build":
        cmd_build(a.apk)
    elif c == "flash":
        info = resolve_backup(a.backup or os.path.join(ROOT, "backup"))
        flash_mtk(info, resolve_backup(a.firmware) if a.firmware else None)
        finish_after_flash()
    elif c == "data":
        cmd_data()
    elif c == "mtk":   # one mtkclient command, e.g. to restore: python homix.py mtk "r preloader pl.bin --parttype boot1"
        mtk_exe()
        sys.exit(mtk_run(a.path.split(), "this test"))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nCancelled.")
