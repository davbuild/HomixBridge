"""Runs mtkclient with the fixes this hub needs (inside the private .tools/mtkclient venv). All verified on the hub:

  - serial handshake: the preloader answers "READY" and echoes our sync bytes; mtkclient's handshake has no time limit and
    leaves the echoes in the buffer (-> "Sync error").
  - reads wait up to 10 s instead of 20 ms: the download agent can be slow to answer.
  - the agent sends a few bytes more than mtkclient reads after the flash info: they are discarded (both pyserial and libusb).
  - reads send host flag 0x0B instead of 0x0C: with 0x0C this DA splits every 1 MB block into 1 KB USB transfers (~0.5 MB/s).
  - Windows: port settings are not re-applied on every read (it blocked for 180 s).
"""
import os
import sys
import time

from mtkclient.Library.Port import Port

CMD = [0xA0, 0x0A, 0x50, 0x05]
T0 = [None]   # time of the successful handshake


def run_serial_handshake(self):
    dev = self.cdc.device
    old = dev.timeout
    dev.timeout = 0.05
    i, trace, t0 = 0, [], time.time()
    try:
        while i < 4 and time.time() - t0 < 6:
            dev.write(bytes([CMD[i]]))
            r = dev.read(1)
            trace.append("%02x>%s" % (CMD[i], r.hex() or "--"))
            i = i + 1 if r and r[0] == (~CMD[i]) & 0xFF else 0
        if i == 4:
            time.sleep(0.05)
            dev.timeout = 0.15
            while dev.read(256):      # stray echoes of our own sync bytes
                pass
            T0[0] = time.time()
            dev.write_timeout = 3      # never hang for minutes on a dead port
            print("\n[handshake] OK in %.1fs on %s" % (time.time() - t0, dev.port), flush=True)
            return True
        print("\n[handshake] no answer in %.1fs (%d exchanges: %s)" % (time.time() - t0, len(trace), " ".join(trace[-12:])), flush=True)
    except Exception as e:
        print("\n[handshake] port error: %s" % e, flush=True)
    finally:
        try:
            dev.timeout = old
        except Exception:
            pass
    return False


Port.run_serial_handshake = run_serial_handshake

from mtkclient.Library.Connection.seriallib import SerialClass  # noqa: E402

_usbread = SerialClass.usbread


def usbread(self, resplen=None, maxtimeout=0, timeout=0, w_max_packet_size=None):
    if T0[0] and not maxtimeout and not timeout:
        # mtkclient waits only 20 ms by default. The download agent can take longer (it probes the flash before answering);
        # a read still returns as soon as all the requested bytes are there.
        timeout = 10
    return _usbread(self, resplen, maxtimeout, timeout, w_max_packet_size)


SerialClass.usbread = usbread

from mtkclient.Library.DA.legacy.dalegacy_lib import DALegacy  # noqa: E402

_flash_info = DALegacy.read_flash_info


def read_flash_info(self):
    # This agent sends a few bytes more than mtkclient reads; left in the buffer they are taken as the next command's answer.
    cdc = self.mtk.port.cdc
    if getattr(cdc, "is_serial", False):
        ok = _flash_info(self)
        dev = cdc.device
        dev.timeout = 0.3
        extra = b""
        while True:
            chunk = dev.read(512)
            if not chunk:
                break
            extra += chunk
        if extra:
            print("[da] discarded %d trailing bytes: %s" % (len(extra), extra.hex()), flush=True)
        return ok

    # libusb/pyusb: bulk IN reads must request wMaxPacketSize bytes, otherwise a packet larger than the small field
    # size requested by _flash_info (e.g. PassInfo + trailing bytes) triggers LIBUSB_ERROR_OVERFLOW and drops data.
    import usb.core

    ep_in = cdc.EP_IN
    maxpkt = ep_in.wMaxPacketSize or 512
    buf = bytearray()
    orig_usbread = self.usbread

    def read_pkt(timeout_ms):
        try:
            return ep_in.read(maxpkt, timeout=timeout_ms)
        except usb.core.USBTimeoutError:
            return b""
        except usb.core.USBError as e:
            if "timed out" in str(e.strerror).lower():
                return b""
            raise

    def buffered_usbread(resplen=None, maxtimeout=100, w_max_packet_size=None):
        if resplen is None:
            resplen = maxpkt
        if resplen <= 0:
            return b""
        while len(buf) < resplen:
            chunk = read_pkt(10000)
            if not chunk:
                break
            buf.extend(chunk)
        out = bytes(buf[:resplen])
        del buf[:resplen]
        return out

    self.usbread = buffered_usbread
    try:
        ok = _flash_info(self)
    finally:
        self.usbread = orig_usbread

    extra = bytearray(buf)
    while True:
        chunk = read_pkt(300)
        if not chunk:
            break
        extra.extend(chunk)
    if extra:
        print("[da] discarded %d trailing bytes: %s" % (len(extra), extra.hex()), flush=True)
    return ok


DALegacy.read_flash_info = read_flash_info
_readflash = DALegacy.readflash


def readflash(self, addr, length, filename, parttype=None, display=True):
    dev = self.mtk.port.cdc.device
    if hasattr(dev, "set_buffer_size"):
        dev.set_buffer_size(rx_size=0x200000, tx_size=0x10000)   # Windows: pyserial asks the driver for only 4 KB
    plain_write, last = self.usbwrite, [b""]

    # mtkclient announces a Linux host (0x0C) in READ_CMD; this DA only sends full 1 MB bulk transfers for 0x0B
    # (for 0x0C it loops in 1 KB chunks, capping reads around ~500 KB/s even over USB 2.0 High Speed).
    def host_write(data, *a):
        if data == b"\x0C" and last[0] == self.Cmd.READ_CMD:
            data = b"\x0B"
        last[0] = data
        return plain_write(data, *a)

    self.usbwrite = host_write
    t = time.time()
    try:
        r = _readflash(self, addr, length, filename, parttype, display)
    finally:
        self.usbwrite = plain_write
    if filename and os.path.isfile(filename):
        size = os.path.getsize(filename)
        print("\n[speed] %.1f MB in %.1fs = %.0f KB/s" % (size / 1e6, time.time() - t, size / 1e3 / max(time.time() - t, 0.001)), flush=True)
    return r


DALegacy.readflash = readflash


if sys.platform == "win32":
    # mtkclient sets device.timeout before EVERY read, and pyserial then re-applies the whole port setup (SetCommState),
    # which sends requests to the hub. The download agent does not answer them while it waits for data, so Windows blocks
    # for 180 s (error 121). Once connected, only the timeouts are changed: those stay inside the Windows driver.
    import ctypes
    from serial import serialwin32, win32

    _reconfigure = serialwin32.Serial._reconfigure_port

    def reconfigure(self):
        if not (T0[0] and self.is_open):
            return _reconfigure(self)
        t = win32.COMMTIMEOUTS()
        if self._timeout == 0:
            t.ReadIntervalTimeout = win32.MAXDWORD
        elif self._timeout is not None:
            t.ReadTotalTimeoutConstant = max(int(self._timeout * 1000), 1)
        if self._write_timeout == 0:
            t.WriteTotalTimeoutConstant = win32.MAXDWORD
        elif self._write_timeout is not None:
            t.WriteTotalTimeoutConstant = max(int(self._write_timeout * 1000), 1)
        win32.SetCommTimeouts(self._port_handle, ctypes.byref(t))

    serialwin32.Serial._reconfigure_port = reconfigure

from mtkclient.mtk import main  # noqa: E402

sys.argv = ["mtk"] + sys.argv[1:]
main()
