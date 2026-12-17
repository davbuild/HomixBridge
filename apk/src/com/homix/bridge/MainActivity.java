package com.homix.bridge;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Bundle;
import android.view.View;
import android.widget.*;

public class MainActivity extends Activity {
    private EditText host, port, user, pass;

    private EditText field(LinearLayout l, String hint, String val, boolean pw) {
        EditText e = new EditText(this); e.setHint(hint); e.setText(val); e.setSingleLine(true);
        if (pw) e.setTransformationMethod(android.text.method.PasswordTransformationMethod.getInstance());
        l.addView(e); return e;
    }

    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        final SharedPreferences p = getSharedPreferences("cfg", Context.MODE_PRIVATE);
        LinearLayout l = new LinearLayout(this); l.setOrientation(LinearLayout.VERTICAL); l.setPadding(40, 40, 40, 40);
        TextView bh = new TextView(this); bh.setText("Homix Bridge - broker MQTT"); bh.setTextSize(20); l.addView(bh);
        host = field(l, "Host del broker", p.getString("host", BridgeService.DEF_HOST), false);
        port = field(l, "Puerto", String.valueOf(p.getInt("port", 1883)), false);
        user = field(l, "Usuario (opcional)", p.getString("user", ""), false);
        pass = field(l, "Contrasena (opcional)", p.getString("pass", ""), true);
        Button bt = new Button(this); bt.setText("Guardar y reiniciar servicio"); l.addView(bt);
        final TextView st = new TextView(this); l.addView(st);
        bt.setOnClickListener(new View.OnClickListener() { public void onClick(View v) {
            Intent i = new Intent(MainActivity.this, BridgeService.class);
            i.putExtra("host", host.getText().toString().trim());
            try { i.putExtra("port", Integer.parseInt(port.getText().toString().trim())); } catch (Exception e) { }
            i.putExtra("user", user.getText().toString()); i.putExtra("pass", pass.getText().toString());
            i.putExtra("restart", true);
            startService(i); st.setText("Servicio iniciado");
        }});
        // ---- Alexa (opcional, aparte del broker): en su columna, para que el codigo se vea sin desplazar la pantalla ----
        LinearLayout a = new LinearLayout(this); a.setOrientation(LinearLayout.VERTICAL); a.setPadding(40, 40, 40, 40);
        TextView at = new TextView(this); at.setText("Alexa (opcional)"); at.setTextSize(20); a.addView(at);
        alexaState = new TextView(this); alexaState.setTextSize(16); a.addView(alexaState);
        alexaCode = new TextView(this); alexaCode.setTextSize(34); alexaCode.setTypeface(android.graphics.Typeface.MONOSPACE, android.graphics.Typeface.BOLD);
        alexaCode.setGravity(android.view.Gravity.CENTER); a.addView(alexaCode);
        alexaHint = new TextView(this); alexaHint.setGravity(android.view.Gravity.CENTER); a.addView(alexaHint);
        alexaBtn = new Button(this); a.addView(alexaBtn);
        // Idioma (solo firmware 2019): el servicio root crea /dev/homix/alexa_locale y aplica lo que se escriba en el
        langRow = new LinearLayout(this); langRow.setOrientation(LinearLayout.VERTICAL); langRow.setVisibility(View.GONE);
        TextView lh = new TextView(this); lh.setText("Idioma de Alexa"); lh.setPadding(0, 20, 0, 0); langRow.addView(lh);
        lang = new Spinner(this);
        ArrayAdapter<String> ad = new ArrayAdapter<String>(this, android.R.layout.simple_spinner_item, LANG_NAMES);
        ad.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
        lang.setAdapter(ad); langRow.addView(lang); a.addView(langRow);
        lang.setOnItemSelectedListener(new AdapterView.OnItemSelectedListener() {
            public void onItemSelected(AdapterView<?> v, View w, int pos, long id) {
                String now = readStr(LANG_FILE);
                if (shownLang == null || now == null || LANGS[pos].equals(shownLang)) return;   // solo si lo cambia el usuario
                shownLang = LANGS[pos];
                try { java.io.FileWriter f = new java.io.FileWriter(LANG_FILE); try { f.write(shownLang); } finally { f.close(); } }
                catch (Exception e) { Toast.makeText(MainActivity.this, "No se ha podido cambiar el idioma", Toast.LENGTH_LONG).show(); return; }
                Toast.makeText(MainActivity.this, "Alexa se reinicia con el nuevo idioma", Toast.LENGTH_LONG).show();
            }
            public void onNothingSelected(AdapterView<?> v) { }
        });
        alexaBtn.setOnClickListener(new View.OnClickListener() { public void onClick(View v) { alexa(alexaLogin ? "login" : "logout"); } });
        l.setFocusableInTouchMode(true); l.requestFocus();   // que no se abra el teclado solo
        getWindow().setSoftInputMode(android.view.WindowManager.LayoutParams.SOFT_INPUT_STATE_HIDDEN);
        LinearLayout cols = new LinearLayout(this); cols.setOrientation(LinearLayout.HORIZONTAL);
        cols.addView(l, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1));
        cols.addView(a, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1));
        ScrollView sv = new ScrollView(this); sv.addView(cols);
        setContentView(sv);
        startService(new Intent(this, BridgeService.class));
    }

    private static final String LANG_FILE = "/dev/homix/alexa_locale";
    private static final String[] LANGS = { "es-ES", "es-MX", "es-US", "en-US", "en-GB", "de-DE", "fr-FR", "it-IT", "pt-BR" };
    private static final String[] LANG_NAMES = { "Español (España)", "Español (México)", "Español (EE. UU.)", "English (US)",
            "English (UK)", "Deutsch", "Français", "Italiano", "Português (Brasil)" };
    private static String readStr(String path) {
        try { java.io.BufferedReader r = new java.io.BufferedReader(new java.io.FileReader(path)); try { return r.readLine().trim(); } finally { r.close(); } }
        catch (Exception e) { return null; }
    }
    private LinearLayout langRow; private Spinner lang; private String shownLang;

    private TextView alexaState, alexaCode, alexaHint; private Button alexaBtn; private volatile boolean alexaLogin = true;
    private final android.os.Handler h = new android.os.Handler();
    private final Runnable refresh = new Runnable() { public void run() {
        SharedPreferences p = getSharedPreferences("cfg", Context.MODE_PRIVATE);
        String s = p.getString("alexa_state", "desconocido"), c = p.getString("alexa_code", BridgeService.NO_CODE);
        alexaState.setText("Estado: " + s);
        boolean hasCode = !c.equals(BridgeService.NO_CODE) && s.equals("pending");
        alexaCode.setText(hasCode ? c : "");
        alexaHint.setText(hasCode ? "Introduce este codigo en amazon.com/code" : "");
        // un solo boton segun el estado de la cuenta: sin sesion -> Iniciar; con sesion (o iniciandola) -> Cerrar
        alexaLogin = s.equals("desconocido") || s.equals("sesión cerrada");
        alexaBtn.setText(alexaLogin ? "Iniciar sesion" : "Cerrar sesion");
        String l = readStr(LANG_FILE);
        if (l != null && !l.equals(shownLang)) {
            for (int i = 0; i < LANGS.length; i++) if (LANGS[i].equals(l)) { shownLang = l; lang.setSelection(i); langRow.setVisibility(View.VISIBLE); }
        }
        h.postDelayed(this, 1000);
    }};

    private void alexa(String what) {
        Intent i = new Intent(this, BridgeService.class); i.putExtra("alexa", what); startService(i);
    }

    @Override protected void onResume() { super.onResume(); h.post(refresh); }
    @Override protected void onPause() { super.onPause(); h.removeCallbacks(refresh); }
}
