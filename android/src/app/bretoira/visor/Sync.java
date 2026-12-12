/*
 * Bretoira — análisis y plan de entrenamientos de carrera y trail
 * Copyright (C) 2026 Javier Casas
 *
 * Este programa es software libre: puede redistribuirlo y/o modificarlo bajo
 * los términos de la Licencia Pública General Affero de GNU (GNU AGPL),
 * versión 3, publicada por la Free Software Foundation.
 *
 * Si modifica este programa o lo usa en otro, el resultado también debe
 * publicarse con su código fuente bajo esta misma licencia (incluso si solo
 * se ofrece a otros como servicio web).
 *
 * Se distribuye SIN NINGUNA GARANTÍA. Vea el archivo LICENSE para el texto
 * completo de la licencia (en inglés, versión oficial).
 *
 * SPDX-License-Identifier: AGPL-3.0-only
 */
package app.bretoira.visor;

import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.Iterator;
import java.util.LinkedHashSet;
import java.util.Set;
import java.util.regex.Pattern;

/** Copia los datos de Bretoira del ordenador al teléfono. */
final class Sync {
    static final int FORMAT = 1;
    private static final int MAX_JSON = 8 * 1024 * 1024;
    private static final int MAX_BLOB = 64 * 1024 * 1024;
    private static final long MAX_WAIT_MS = 30 * 60 * 1000;
    private static final Pattern HASH = Pattern.compile("[0-9a-f]{64}");
    private static final Pattern PATH = Pattern.compile("/api/[a-z0-9/-]{1,80}");
    // Solo redes privadas (casa) y Tailscale: la contraseña nunca sale a internet.
    private static final String N = "(?:25[0-5]|2[0-4]\\d|1?\\d?\\d)";
    private static final Pattern SERVER = Pattern.compile("http://(?:10\\." + N + "|192\\.168|172\\.(?:1[6-9]|2\\d|3[01])"
            + "|100\\.(?:6[4-9]|[7-9]\\d|1[01]\\d|12[0-7]))\\." + N + "\\." + N + ":\\d{1,5}");

    private final Store store;
    private final SharedPreferences prefs;
    private final Object lock = new Object();
    private boolean running;
    private String message = "";
    private String error = "";
    private boolean needLogin;
    private boolean finished;

    /** Error con un mensaje listo para mostrar. */
    private static final class SyncException extends Exception {
        SyncException(String text) {
            super(text);
        }
    }

    Sync(Context context, Store store) {
        this.store = store;
        prefs = context.getSharedPreferences("conexion", Context.MODE_PRIVATE);
    }

    static boolean validServer(String server) {
        return server != null && SERVER.matcher(server).matches();
    }

    /** Estado para la pantalla de sincronizar. Nunca incluye la sesión ni la contraseña. */
    String state() {
        JSONObject s = new JSONObject();
        try {
            s.put("hasData", store.hasData());
            s.put("server", prefs.getString("server", ""));
            s.put("name", prefs.getString("name", ""));
            s.put("loggedIn", prefs.contains("token"));
            synchronized (lock) {
                s.put("running", running);
                s.put("message", message);
                s.put("error", error);
                s.put("needLogin", needLogin);
                s.put("finished", finished);
            }
        } catch (JSONException e) {
            return "{}";
        }
        return s.toString();
    }

    void forget() {
        synchronized (lock) {
            if (running) return;
            finished = false;
            error = message = "";
        }
        prefs.edit().clear().apply();
        store.clear();
    }

    void start(final String server, final String name, final String password) {
        synchronized (lock) {
            if (running) return;
            running = true;
            finished = needLogin = false;
            error = "";
            message = "Conectando con el ordenador…";
        }
        new Thread(new Runnable() {
            @Override
            public void run() {
                String problem = "";
                try {
                    sync(server.trim().replaceAll("/+$", ""), name, password);
                } catch (SyncException e) {
                    problem = e.getMessage();
                } catch (IOException e) {
                    problem = "No se pudo conectar con el ordenador. Comprueba que está encendido, con Bretoira abierto y "
                            + "«Ver en el móvil» activado, y que el teléfono está en el mismo wifi. Si la dirección ha cambiado, "
                            + "vuelve a escanear el código QR.";
                } catch (JSONException | RuntimeException e) {
                    problem = "El ordenador respondió algo inesperado. Actualiza Bretoira en el ordenador y la app.";
                }
                synchronized (lock) {
                    running = false;
                    error = problem;
                    finished = problem.isEmpty();
                    if (!finished) message = "";
                }
            }
        }, "sincronizar").start();
    }

    private void say(String text) {
        synchronized (lock) {
            message = text;
        }
    }

    private void sync(String server, String name, String password) throws IOException, JSONException, SyncException {
        if (!validServer(server)) {
            throw new SyncException("Esa dirección no es válida. Es la que aparece junto al código QR, por ejemplo http://192.168.1.20:5001");
        }
        if (!server.equals(prefs.getString("server", ""))) {
            // ordenador distinto: la sesión del anterior no se le envía
            prefs.edit().putString("server", server).remove("token").remove("user").apply();
        }
        if (!password.isEmpty()) login(server, name, password);
        if (!prefs.contains("token")) askLogin("Escribe tu usuario y tu contraseña.");

        JSONObject st = json("POST", server + "/api/sync", null);
        long start = System.currentTimeMillis();
        while (st.optBoolean("running")) {
            int total = st.optInt("total");
            say("El ordenador está preparando tus sesiones" + (total > 0 ? ": " + st.optInt("done") + " de " + total : "")
                    + "… La primera vez tarda unos minutos.");
            if (System.currentTimeMillis() - start > MAX_WAIT_MS) {
                throw new SyncException("El ordenador tarda demasiado. Inténtalo más tarde.");
            }
            pause();
            st = json("GET", server + "/api/sync", null);
        }
        if (!st.isNull("error")) throw new SyncException(st.getString("error"));
        if (st.optInt("format") != FORMAT) {
            throw new SyncException("La app y el Bretoira del ordenador son de versiones distintas. Actualiza los dos.");
        }
        download(server, st);
    }

    private void login(String server, String name, String password) throws IOException, JSONException, SyncException {
        prefs.edit().remove("token").remove("user").apply();
        JSONObject body = new JSONObject().put("name", name).put("password", password);
        JSONObject r = json("POST", server + "/api/sync/login", body);
        JSONObject user = r.getJSONObject("user");
        prefs.edit().putString("token", r.getString("token")).putString("user", user.getString("id"))
                .putString("name", user.getString("name")).apply();
    }

    private void askLogin(String text) throws SyncException {
        prefs.edit().remove("token").apply();
        synchronized (lock) {
            needLogin = true;
        }
        throw new SyncException(text);
    }

    private void download(String server, JSONObject st) throws IOException, JSONException, SyncException {
        JSONObject items = st.getJSONObject("items");
        Set<String> missing = new LinkedHashSet<>();
        for (Iterator<String> it = items.keys(); it.hasNext(); ) {
            String path = it.next();
            String hash = items.getJSONObject(path).getString("hash");
            if (!PATH.matcher(path).matches() || !HASH.matcher(hash).matches()) throw new JSONException("índice no válido");
            if (!store.blob(hash).exists()) missing.add(hash);
        }
        int n = 0;
        for (String hash : missing) {
            say("Copiando al teléfono: " + (++n) + " de " + missing.size() + "…");
            save(server, hash);
        }
        JSONObject fresh = new JSONObject();
        fresh.put("items", items);
        fresh.put("user", st.getJSONObject("user"));
        fresh.put("synced", st.getString("generated"));
        store.commit(fresh);
        say(missing.isEmpty() ? "Ya tenías todo al día." : "Listo: tus datos están en el teléfono.");
    }

    private void save(String server, String hash) throws IOException, SyncException {
        HttpURLConnection c = open("GET", server + "/api/sync/file/" + hash);
        File tmp = new File(store.blob(hash).getPath() + ".tmp");
        try {
            check(c);
            MessageDigest sha = MessageDigest.getInstance("SHA-256");
            try (InputStream in = c.getInputStream(); OutputStream out = new FileOutputStream(tmp)) {
                byte[] buf = new byte[64 * 1024];
                long total = 0;
                for (int n; (n = in.read(buf)) > 0; ) {
                    if ((total += n) > MAX_BLOB) throw new IOException("demasiado grande");
                    sha.update(buf, 0, n);
                    out.write(buf, 0, n);
                }
            }
            StringBuilder hex = new StringBuilder();
            for (byte b : sha.digest()) hex.append(String.format("%02x", b));
            if (!hex.toString().equals(hash)) throw new SyncException("Un archivo llegó dañado. Vuelve a sincronizar.");
            if (!tmp.renameTo(store.blob(hash))) throw new SyncException("No se pudo guardar en el teléfono. ¿Queda espacio?");
        } catch (NoSuchAlgorithmException e) {
            throw new IOException(e);
        } finally {
            tmp.delete();
            c.disconnect();
        }
    }

    private HttpURLConnection open(String method, String url) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setRequestMethod(method);
        c.setConnectTimeout(8000);
        c.setReadTimeout(60000);
        c.setInstanceFollowRedirects(false);
        c.setUseCaches(false);
        String token = prefs.getString("token", null);
        if (token != null) {
            c.setRequestProperty("Cookie", "bretoira_movil=" + token);
            c.setRequestProperty("X-Bretoira-User", prefs.getString("user", ""));
        }
        return c;
    }

    private JSONObject json(String method, String url, JSONObject body) throws IOException, JSONException, SyncException {
        HttpURLConnection c = open(method, url);
        try {
            if (method.equals("POST")) {
                c.setDoOutput(true);
                c.setRequestProperty("Content-Type", "application/json");
                try (OutputStream out = c.getOutputStream()) {
                    out.write((body == null ? "{}" : body.toString()).getBytes(StandardCharsets.UTF_8));
                }
            }
            check(c);
            return new JSONObject(text(c.getInputStream()));
        } finally {
            c.disconnect();
        }
    }

    /** Convierte una respuesta de error del ordenador en un mensaje claro. */
    private void check(HttpURLConnection c) throws IOException, SyncException {
        int code = c.getResponseCode();
        if (code == 200) return;
        String text = "El ordenador respondió " + code + ". Actualiza Bretoira en el ordenador y la app.";
        InputStream err = c.getErrorStream();
        if (err != null) {
            try {
                text = new JSONObject(text(err)).optString("error", text);
            } catch (JSONException e) {
                // no era un mensaje de Bretoira: se deja el genérico
            }
        }
        if (code == 401) askLogin(text);
        throw new SyncException(text);
    }

    private static String text(InputStream in) throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buf = new byte[16 * 1024];
        for (int n; (n = in.read(buf)) > 0; ) {
            if (out.size() + n > MAX_JSON) throw new IOException("demasiado grande");
            out.write(buf, 0, n);
        }
        return out.toString("UTF-8");
    }

    private static void pause() throws IOException {
        try {
            Thread.sleep(1500);
        } catch (InterruptedException e) {
            throw new IOException(e);
        }
    }
}
