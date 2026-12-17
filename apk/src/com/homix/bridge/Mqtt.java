package com.homix.bridge;

import java.io.*;
import java.net.InetSocketAddress;
import java.net.Socket;

/** Cliente MQTT 3.1.1 minimo: QoS 0, retain, LWT, suscripcion. Sin dependencias. */
public class Mqtt {
    public interface Listener { void onMessage(String topic, String payload); void onDisconnect(); }

    private Socket sock;
    private DataInputStream in;
    private OutputStream out;
    private final Object wlock = new Object();
    private volatile boolean open;
    private final Listener listener;
    public static final int KEEPALIVE = 30;

    public Mqtt(Listener l) { listener = l; }

    public boolean isOpen() { return open; }

    public void connect(String host, int port, String clientId, String user, String pass,
                        String willTopic, String willMsg) throws IOException {
        sock = new Socket();
        sock.connect(new InetSocketAddress(host, port), 8000);
        sock.setSoTimeout(KEEPALIVE * 3 * 1000);
        sock.setTcpNoDelay(true);
        in = new DataInputStream(new BufferedInputStream(sock.getInputStream()));
        out = sock.getOutputStream();

        ByteArrayOutputStream v = new ByteArrayOutputStream();
        str(v, "MQTT"); v.write(4);
        int flags = 0x02 | 0x04 | 0x20; // clean session + will + will retain
        if (user != null && user.length() > 0) { flags |= 0x80; if (pass != null && pass.length() > 0) flags |= 0x40; }
        v.write(flags); v.write(KEEPALIVE >> 8); v.write(KEEPALIVE & 0xff);
        str(v, clientId); str(v, willTopic); str(v, willMsg);
        if ((flags & 0x80) != 0) str(v, user);
        if ((flags & 0x40) != 0) str(v, pass);
        send(0x10, v.toByteArray());

        int t = in.readUnsignedByte(); int len = remLen(in);
        byte[] body = new byte[len]; in.readFully(body);
        if ((t >> 4) != 2 || len < 2 || body[1] != 0) { close(); throw new IOException("CONNACK rechazado: " + (len >= 2 ? body[1] : -1)); }
        open = true;
        Thread r = new Thread(new Runnable() { public void run() { readLoop(); } }, "mqtt-read");
        r.setDaemon(true); r.start();
    }

    /** true si el ultimo PUBLISH recibido era un mensaje retenido (se fija justo antes de onMessage). */
    public volatile boolean retained;

    private void readLoop() {
        try {
            while (open) {
                int b = in.readUnsignedByte(); int type = b >> 4; int len = remLen(in);
                byte[] body = new byte[len]; in.readFully(body);
                if (type == 3) { // PUBLISH
                    int tl = ((body[0] & 0xff) << 8) | (body[1] & 0xff);
                    String topic = new String(body, 2, tl, "UTF-8");
                    int off = 2 + tl; int qos = (b >> 1) & 3;
                    if (qos > 0) { // PUBACK
                        byte[] id = new byte[] { body[off], body[off + 1] }; off += 2;
                        if (qos == 1) send(0x40, id);
                    }
                    retained = (b & 1) != 0;
                    listener.onMessage(topic, new String(body, off, body.length - off, "UTF-8"));
                }
            }
        } catch (IOException e) { /* cae abajo */ }
        boolean was = open; close();
        if (was) listener.onDisconnect();
    }

    public void publish(String topic, String payload, boolean retain) throws IOException {
        ByteArrayOutputStream v = new ByteArrayOutputStream();
        str(v, topic); byte[] p = payload.getBytes("UTF-8"); v.write(p, 0, p.length);
        send(0x30 | (retain ? 1 : 0), v.toByteArray());
    }

    public void subscribe(String topic) throws IOException {
        ByteArrayOutputStream v = new ByteArrayOutputStream();
        v.write(0); v.write(1); str(v, topic); v.write(0);
        send(0x82, v.toByteArray());
    }

    public void ping() throws IOException { send(0xC0, new byte[0]); }

    public void close() {
        open = false;
        try { if (sock != null) sock.close(); } catch (IOException e) { }
    }

    private void send(int hdr, byte[] body) throws IOException {
        ByteArrayOutputStream o = new ByteArrayOutputStream();
        o.write(hdr); int n = body.length;
        do { int d = n % 128; n /= 128; if (n > 0) d |= 0x80; o.write(d); } while (n > 0);
        o.write(body, 0, body.length);
        synchronized (wlock) { out.write(o.toByteArray()); out.flush(); }
    }

    private static void str(ByteArrayOutputStream o, String s) throws IOException {
        byte[] b = s.getBytes("UTF-8"); o.write(b.length >> 8); o.write(b.length & 0xff); o.write(b, 0, b.length);
    }

    private static int remLen(DataInputStream in) throws IOException {
        int m = 1, v = 0, d;
        do { d = in.readUnsignedByte(); v += (d & 127) * m; m *= 128; } while ((d & 128) != 0);
        return v;
    }
}
