package com.homix.bridge;

import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.media.AudioManager;
import android.os.IBinder;
import android.os.PowerManager;
import android.provider.Settings;
import android.util.Log;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileReader;

/** Publica los sensores del hub (temperatura, humedad, luz) por MQTT con autodescubrimiento de Home Assistant
 *  y acepta comandos de brillo y volumen. */
public class BridgeService extends Service implements Mqtt.Listener {
    static final String TAG = "HomixBridge";
    static final String DEF_HOST = "192.168.1.100";
    static final String BASE = "homix/hub";
    // Alexa: el puente de mosquitto del hub copia gw/<serie>/out|in/alexa a estos topics (ver boot/homix-alexa.sh)
    static final String ALEXA_OUT = BASE + "/alexa/out/alexa";
    static final String ALEXA_IN = BASE + "/alexa/in/alexa";
    static final String ALEXA_LOGIN = BASE + "/alexa/login/set";
    static final String ALEXA_LOGOUT = BASE + "/alexa/logout/set";
    static final String ALEXA_CMD = "/dev/homix/alexa_cmd";   // lo lee el servicio root HomixAlexa
    static final String NO_CODE = "sin código";

    private volatile Thread worker;
    private volatile boolean stop;
    private volatile Mqtt mqtt;
    private PowerManager.WakeLock wl;
    private String pTemp, pHum, pLux;

    @Override public IBinder onBind(Intent i) { return null; }

    @Override public int onStartCommand(Intent i, int f, int id) {
        SharedPreferences p = getSharedPreferences("cfg", MODE_PRIVATE);
        boolean restart = false;
        if (i != null) {
            SharedPreferences.Editor e = p.edit();
            if (i.hasExtra("host")) e.putString("host", i.getStringExtra("host"));
            if (i.hasExtra("port")) e.putInt("port", i.getIntExtra("port", 1883));
            if (i.hasExtra("user")) e.putString("user", i.getStringExtra("user"));
            if (i.hasExtra("pass")) e.putString("pass", i.getStringExtra("pass"));
            e.commit();
            restart = i.getBooleanExtra("restart", false) || i.hasExtra("host");
        }
        if (i != null && i.hasExtra("alexa")) alexaSession("login".equals(i.getStringExtra("alexa")));
        if (i != null && i.hasExtra("miclevel")) {   // diagnostico: mide el microfono 1 s y lo deja en logcat
            new Thread(new Runnable() { public void run() { micLevel(); } }, "homix-miclevel").start();
        }
        if (restart && worker != null) { Mqtt m = mqtt; if (m != null) m.close(); }
        if (worker == null) {
            if (wl == null) {
                PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
                wl = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "HomixBridge"); wl.acquire();
            }
            stop = false;
            worker = new Thread(new Runnable() { public void run() { loop(); } }, "homix-worker");
            worker.start();
            new Thread(new Runnable() { public void run() { alexaFiles(); } }, "homix-alexa").start();
        }
        return START_STICKY;
    }

    @Override public void onDestroy() {
        stop = true; Mqtt m = mqtt; if (m != null) m.close();
        if (wl != null && wl.isHeld()) wl.release();
    }

    // ---- sensores (sysfs IIO, legibles sin root) ----
    private void findSensors() {
        File[] ds = new File("/sys/bus/iio/devices").listFiles();
        if (ds != null) for (File d : ds) {
            String n = readStr(d.getPath() + "/name");
            if (n == null) continue;
            if (n.equals("shtc1")) { pTemp = d.getPath() + "/in_temp_input"; pHum = d.getPath() + "/in_humidityrelative_input"; }
            else if (n.equals("cg5162tc")) pLux = d.getPath() + "/in_illuminance_input";
        }
        if (pTemp == null) { pTemp = "/sys/bus/iio/devices/iio:device0/in_temp_input"; pHum = "/sys/bus/iio/devices/iio:device0/in_humidityrelative_input"; }
        if (pLux == null) pLux = "/sys/bus/iio/devices/iio:device1/in_illuminance_input";
    }

    private static String readStr(String path) {
        try { BufferedReader r = new BufferedReader(new FileReader(path)); try { return r.readLine().trim(); } finally { r.close(); } }
        catch (Exception e) { return null; }
    }

    private static Double readNum(String path) {
        String s = readStr(path); if (s == null) return null;
        try { return Double.valueOf(s); } catch (Exception e) { return null; }
    }

    // ---- bucle principal ----
    private void loop() {
        findSensors();
        int backoff = 5;
        while (!stop) {
            SharedPreferences p = getSharedPreferences("cfg", MODE_PRIVATE);
            Mqtt m = new Mqtt(this);
            try {
                m.connect(p.getString("host", DEF_HOST), p.getInt("port", 1883), "homix-hub-" + android.os.Build.SERIAL,
                        p.getString("user", ""), p.getString("pass", ""), BASE + "/status", "offline");
                mqtt = m; backoff = 5;
                Log.i(TAG, "conectado al broker");
                discovery(m);
                m.publish(BASE + "/status", "online", true);
                m.subscribe(BASE + "/brightness/set"); m.subscribe(BASE + "/volume/set"); m.subscribe(BASE + "/mic_mute/set");
                m.publish(ALEXA_OUT, "", true);   // borra el mensaje retenido que dejaron versiones anteriores
                m.subscribe(ALEXA_OUT); m.subscribe(BASE + "/alexa/state"); m.subscribe(BASE + "/alexa/code"); m.subscribe(ALEXA_LOGIN); m.subscribe(ALEXA_LOGOUT);
                micState = null;
                publishControls(m);
                resetTof();
                int tick = 0;
                while (!stop && m.isOpen()) {
                    if (tick % 30 == 0) publishSensors(m);   // cada 15 s
                    if (tick % 30 == 29) m.ping();
                    tofTick(m, tick % 30 == 0);              // cada 0,5 s
                    micTick(m);
                    Thread.sleep(500); tick++;
                }
            } catch (Exception e) {
                Log.w(TAG, "mqtt: " + e);
            }
            m.close(); mqtt = null;
            for (int i = 0; i < backoff && !stop; i++) { try { Thread.sleep(1000); } catch (InterruptedException e) { } }
            backoff = Math.min(backoff * 2, 60);
        }
    }

    private void publishSensors(Mqtt m) throws java.io.IOException {
        Double t = readNum(pTemp), h = readNum(pHum), l = readNum(pLux);
        if (t != null) m.publish(BASE + "/temperature", String.format(java.util.Locale.US, "%.1f", t / 1000.0), false);
        if (h != null) m.publish(BASE + "/humidity", String.format(java.util.Locale.US, "%.1f", h / 1000.0), false);
        if (l != null) m.publish(BASE + "/illuminance", String.valueOf(Math.round(l)), false);
    }

    // ---- ToF VL53L0: distancia (cm) la publica un servicio root en /dev/homix/tof ----
    static final String TOF_FILE = "/dev/homix/tof";
    static final int MOTION_DELTA_CM = 4;       // cambio minimo entre muestras para contar como movimiento
    static final long MOTION_HOLD_MS = 10000;   // el sensor de movimiento se mantiene ON tras el ultimo cambio
    private int tofLast = -1, tofPub = -1; private long tofPubAt, motionUntil; private String motionState;

    private long lastWake;
    /** Enciende la pantalla al detectar movimiento (como el hub original). Con limite de 1 vez cada 5 s. */
    @SuppressWarnings("deprecation")
    private void wakeScreen(long now) {
        if (now - lastWake < 5000) return;
        lastWake = now;
        try {
            PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
            PowerManager.WakeLock w = pm.newWakeLock(PowerManager.SCREEN_BRIGHT_WAKE_LOCK | PowerManager.ACQUIRE_CAUSES_WAKEUP, "HomixWake");
            w.acquire(3000);
        } catch (Throwable t) { android.util.Log.w("HomixBridge", "wakeScreen: " + t); }
    }

    private void resetTof() { tofLast = -1; tofPub = -1; tofPubAt = 0; motionUntil = 0; motionState = null; }

    private void tofTick(Mqtt m, boolean force) throws java.io.IOException {
        File f = new File(TOF_FILE); long now = System.currentTimeMillis();
        boolean fresh = f.exists() && now - f.lastModified() < 5000;
        Double d = fresh ? readNum(TOF_FILE) : null;
        if (d != null) {
            int cm = (int) Math.round(d);
            if (tofLast >= 0 && Math.abs(cm - tofLast) >= MOTION_DELTA_CM) { motionUntil = now + MOTION_HOLD_MS; wakeScreen(now); }
            tofLast = cm;
            if (force || tofPub < 0 || (Math.abs(cm - tofPub) >= 2 && now - tofPubAt >= 1000)) {
                m.publish(BASE + "/proximity", String.valueOf(cm), false); tofPub = cm; tofPubAt = now;
            }
        }
        String ms = now < motionUntil ? "ON" : "OFF";
        if (!ms.equals(motionState) && (d != null || motionState != null)) { m.publish(BASE + "/motion", ms, true); motionState = ms; }
    }

    /** Mide el nivel del microfono (RMS) durante ~1 s con AudioRecord y lo escribe en logcat. */
    private void micLevel() {
        android.media.AudioRecord r = null;
        try {
            int rate = 16000;
            int min = android.media.AudioRecord.getMinBufferSize(rate, android.media.AudioFormat.CHANNEL_IN_MONO, android.media.AudioFormat.ENCODING_PCM_16BIT);
            r = new android.media.AudioRecord(android.media.MediaRecorder.AudioSource.MIC, rate,
                    android.media.AudioFormat.CHANNEL_IN_MONO, android.media.AudioFormat.ENCODING_PCM_16BIT, Math.max(min, 8192));
            if (r.getState() != android.media.AudioRecord.STATE_INITIALIZED) { Log.w(TAG, "MICLEVEL no inicializado"); return; }
            r.startRecording();
            short[] buf = new short[rate]; int n = 0, got;
            long t0 = System.currentTimeMillis(); double acc = 0; int peak = 0;
            while (System.currentTimeMillis() - t0 < 1500 && n < buf.length) {
                got = r.read(buf, n, Math.min(1024, buf.length - n));
                if (got <= 0) break;
                n += got;
            }
            for (int k = 0; k < n; k++) { acc += (double) buf[k] * buf[k]; peak = Math.max(peak, Math.abs(buf[k])); }
            Log.i(TAG, "MICLEVEL muestras=" + n + " rms=" + (n > 0 ? Math.round(Math.sqrt(acc / n)) : -1) + " pico=" + peak);
        } catch (Throwable t) { Log.w(TAG, "MICLEVEL error " + t); }
        finally { if (r != null) { try { r.stop(); } catch (Exception e) { } r.release(); } }
    }

    // ---- boton de mute del micro: el servicio root alterna /dev/homix/mic_mute (0/1) y gobierna el LED ----
    static final String MIC_FILE = "/dev/homix/mic_mute";
    private volatile String micState;

    private void micTick(Mqtt m) throws java.io.IOException {
        String s = readStr(MIC_FILE); if (s == null) return;
        String st = s.equals("1") ? "ON" : "OFF";
        if (st.equals(micState)) return;
        micState = st;
        try { ((AudioManager) getSystemService(Context.AUDIO_SERVICE)).setMicrophoneMute(st.equals("ON")); }
        catch (Exception e) { Log.w(TAG, "setMicrophoneMute: " + e); }
        m.publish(BASE + "/mic_mute", st, true);
        // El mute real lo hace el chip de audio D5P, que gobierna viva-alexa: "mt" = silenciar, "mf" = activar.
        // Se envia en cada cambio, venga del boton fisico o de HA (si Alexa esta cerrada no hay nadie escuchando).
        m.publish(ALEXA_IN, "{\"command\":\"" + (st.equals("ON") ? "mt" : "mf") + "\"}", false);
    }

    private void setMic(boolean on) {
        try { java.io.FileWriter w = new java.io.FileWriter(MIC_FILE); try { w.write(on ? "1" : "0"); } finally { w.close(); } }
        catch (Exception e) { Log.w(TAG, "no puedo escribir " + MIC_FILE + ": " + e); }
    }

    private void publishControls(Mqtt m) throws java.io.IOException {
        try {
            int b = Settings.System.getInt(getContentResolver(), Settings.System.SCREEN_BRIGHTNESS);
            m.publish(BASE + "/brightness", String.valueOf(Math.round(b * 100f / 255f)), true);
        } catch (Exception e) { }
        AudioManager am = (AudioManager) getSystemService(Context.AUDIO_SERVICE);
        int max = am.getStreamMaxVolume(AudioManager.STREAM_MUSIC);
        if (max > 0) m.publish(BASE + "/volume", String.valueOf(Math.round(am.getStreamVolume(AudioManager.STREAM_MUSIC) * 100f / max)), true);
    }

    private static final String DEV = "\"device\":{\"identifiers\":[\"homix_hub\"],\"name\":\"Homix Hub\",\"manufacturer\":\"Sercomm\",\"model\":\"Hub (Homix Bridge)\"}";

    private void cfg(Mqtt m, String comp, String id, String name, String extra) throws java.io.IOException {
        m.publish("homeassistant/" + comp + "/homix_hub_" + id + "/config",
                "{\"name\":\"" + name + "\",\"unique_id\":\"homix_hub_" + id + "\",\"availability_topic\":\"" + BASE + "/status\"," + extra + "," + DEV + "}", true);
    }

    private void discovery(Mqtt m) throws java.io.IOException {
        cfg(m, "sensor", "alexa_state", "Alexa estado", "\"state_topic\":\"" + BASE + "/alexa/state\",\"icon\":\"mdi:account-voice\"");
        cfg(m, "sensor", "alexa_code", "Alexa código de login", "\"state_topic\":\"" + BASE + "/alexa/code\",\"icon\":\"mdi:key-variant\"");
        cfg(m, "button", "alexa_login", "Alexa iniciar sesión", "\"command_topic\":\"" + ALEXA_LOGIN + "\",\"payload_press\":\"press\",\"icon\":\"mdi:login\"");
        cfg(m, "button", "alexa_logout", "Alexa cerrar sesión", "\"command_topic\":\"" + ALEXA_LOGOUT + "\",\"payload_press\":\"press\",\"icon\":\"mdi:logout\"");
        // versiones antiguas (v0.6): borrar las entidades obsoletas
        m.publish("homeassistant/button/homix_hub_alexa_reauth/config", "", true);
        m.publish("homeassistant/button/homix_hub_alexa_reset/config", "", true);
        cfg(m, "sensor", "temperature", "Temperatura", "\"state_topic\":\"" + BASE + "/temperature\",\"device_class\":\"temperature\",\"unit_of_measurement\":\"\\u00b0C\",\"state_class\":\"measurement\"");
        cfg(m, "sensor", "humidity", "Humedad", "\"state_topic\":\"" + BASE + "/humidity\",\"device_class\":\"humidity\",\"unit_of_measurement\":\"%\",\"state_class\":\"measurement\"");
        cfg(m, "sensor", "illuminance", "Luz", "\"state_topic\":\"" + BASE + "/illuminance\",\"device_class\":\"illuminance\",\"unit_of_measurement\":\"lx\",\"state_class\":\"measurement\"");
        cfg(m, "sensor", "proximity", "Proximidad", "\"state_topic\":\"" + BASE + "/proximity\",\"device_class\":\"distance\",\"unit_of_measurement\":\"cm\",\"state_class\":\"measurement\",\"icon\":\"mdi:signal-distance-variant\"");
        cfg(m, "binary_sensor", "motion", "Movimiento", "\"state_topic\":\"" + BASE + "/motion\",\"device_class\":\"motion\",\"payload_on\":\"ON\",\"payload_off\":\"OFF\"");
        cfg(m, "switch", "mic_mute", "Micr\\u00f3fono silenciado", "\"state_topic\":\"" + BASE + "/mic_mute\",\"command_topic\":\"" + BASE + "/mic_mute/set\",\"payload_on\":\"ON\",\"payload_off\":\"OFF\",\"icon\":\"mdi:microphone-off\"");
        m.publish("homeassistant/light/homix_hub_led/config", "", true);   // v0.13 (LED RGB, retirado): borra la entidad de HA
        cfg(m, "number", "brightness", "Brillo pantalla", "\"state_topic\":\"" + BASE + "/brightness\",\"command_topic\":\"" + BASE + "/brightness/set\",\"min\":0,\"max\":100,\"step\":1,\"unit_of_measurement\":\"%\",\"icon\":\"mdi:brightness-6\"");
        cfg(m, "number", "volume", "Volumen", "\"state_topic\":\"" + BASE + "/volume\",\"command_topic\":\"" + BASE + "/volume/set\",\"min\":0,\"max\":100,\"step\":1,\"unit_of_measurement\":\"%\",\"icon\":\"mdi:volume-high\"");
    }

    /** Guarda el ultimo estado/codigo de Alexa para mostrarlo en la pantalla de la app (y que sobreviva a reinicios). */
    private void saveAlexa(String state, String code) {
        SharedPreferences.Editor e = getSharedPreferences("cfg", MODE_PRIVATE).edit();
        if (state != null) e.putString("alexa_state", state);
        if (code != null) e.putString("alexa_code", code);
        e.apply();
    }

    /** Iniciar/cerrar sesion: el servicio root HomixAlexa lee la orden de /dev/homix/alexa_cmd. */
    private void alexaSession(boolean login) {
        try {
            java.io.FileWriter w = new java.io.FileWriter(ALEXA_CMD); try { w.write(login ? "login" : "logout"); } finally { w.close(); }
            saveAlexa(login ? "iniciando sesión" : "sesión cerrada", NO_CODE);
            Mqtt m = mqtt;
            if (m != null) {
                m.publish(BASE + "/alexa/state", login ? "iniciando sesión" : "sesión cerrada", true);
                m.publish(BASE + "/alexa/code", NO_CODE, true);
            }
        } catch (Exception e) { Log.w(TAG, "alexa sesion: " + e); }
    }

    // ---- Alexa del firmware 2019 (SampleApp, sin MQTT): el servicio root deja el estado y el codigo en dos ficheros ----
    // En el firmware 2022 no existen y esto no hace nada. Va en su propio hilo para que el codigo salga en pantalla sin broker.
    private void alexaFiles() {
        String lastState = null, lastCode = null;
        Mqtt lastMqtt = null;
        while (!stop) {
            try {
                String state = readStr("/dev/homix/alexa_state"), code = readStr("/dev/homix/alexa_code");
                Mqtt m = mqtt;
                if (state != null && (!state.equals(lastState) || !same(code, lastCode) || m != lastMqtt)) {
                    String shown = state.equals("authorized") ? "autorizado" : state.equals("closed") ? "sesión cerrada" : state;
                    String c = code == null || code.length() == 0 ? NO_CODE : code;
                    saveAlexa(shown, c);
                    lastState = state; lastCode = code; lastMqtt = null;
                    if (m != null) {
                        m.publish(BASE + "/alexa/state", shown, true);
                        m.publish(BASE + "/alexa/code", c, true);
                        lastMqtt = m;
                    }
                }
            } catch (Exception e) { Log.w(TAG, "alexa ficheros: " + e); }
            try { Thread.sleep(1000); } catch (InterruptedException e) { return; }
        }
    }

    private static boolean same(String a, String b) { return a == null ? b == null : a.equals(b); }

    /** Eventos de Alexa ({"event":"cblcode|state","payload":...}) -> sensores de HA. */
    private void alexaEvent(String payload) {
        try {
            org.json.JSONObject o = new org.json.JSONObject(payload);
            String ev = o.optString("event"), val = o.optString("payload");
            Mqtt m = mqtt; if (m == null) return;
            if (m.retained) return;   // estado antiguo retenido en el broker: no es un evento actual
            if (ev.equals("cblcode")) {
                String code = val.trim(); int sp = code.lastIndexOf(' ');
                if (sp >= 0) code = code.substring(sp + 1);
                m.publish(BASE + "/alexa/code", code, true);
                saveAlexa(null, code);
            } else if (ev.equals("state")) {
                m.publish(BASE + "/alexa/state", val, true);
                if (!val.equals("pending")) m.publish(BASE + "/alexa/code", NO_CODE, true);   // ya autorizado: el codigo deja de valer
                saveAlexa(val, val.equals("pending") ? null : NO_CODE);
            }
        } catch (Exception e) { Log.w(TAG, "alexa: " + e); }
    }

    // ---- comandos entrantes ----
    @Override public void onMessage(String topic, String payload) {
        if (topic.equals(ALEXA_OUT)) { alexaEvent(payload); return; }
        if (topic.equals(BASE + "/alexa/state")) { saveAlexa(payload, null); return; }   // ultimo estado guardado en el broker (retenido)
        if (topic.equals(BASE + "/alexa/code")) { saveAlexa(null, payload); return; }
        if (topic.equals(ALEXA_LOGIN) || topic.equals(ALEXA_LOGOUT)) { alexaSession(topic.equals(ALEXA_LOGIN)); return; }
        if (topic.equals(BASE + "/mic_mute/set")) { setMic(payload.trim().equalsIgnoreCase("ON") || payload.trim().equals("1")); return; }
        try {
            int v = Math.max(0, Math.min(100, (int) Math.round(Double.parseDouble(payload.trim()))));
            if (topic.equals(BASE + "/brightness/set")) {
                Settings.System.putInt(getContentResolver(), Settings.System.SCREEN_BRIGHTNESS_MODE, Settings.System.SCREEN_BRIGHTNESS_MODE_MANUAL);
                Settings.System.putInt(getContentResolver(), Settings.System.SCREEN_BRIGHTNESS, Math.round(v * 255f / 100f));
            } else if (topic.equals(BASE + "/volume/set")) {
                AudioManager am = (AudioManager) getSystemService(Context.AUDIO_SERVICE);
                am.setStreamVolume(AudioManager.STREAM_MUSIC, Math.round(v * am.getStreamMaxVolume(AudioManager.STREAM_MUSIC) / 100f), 0);
            }
            Mqtt m = mqtt; if (m != null) publishControls(m);
        } catch (Exception e) { Log.w(TAG, "comando " + topic + ": " + e); }
    }

    @Override public void onDisconnect() { Log.i(TAG, "desconectado"); }
}
