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

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.text.TextUtils;
import android.webkit.JavascriptInterface;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

import org.json.JSONObject;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.Map;

/**
 * Muestra la página de Bretoira con los datos guardados en el teléfono. La
 * página cree que habla con un servidor (https://bretoira.invalid), pero todas
 * sus peticiones se responden aquí; a internet solo salen las del fondo del mapa.
 */
public final class MainActivity extends Activity {
    private static final String HOST = "bretoira.invalid"; // dominio reservado: no existe en internet
    private static final String HOME = "https://" + HOST + "/";
    private static final String CSP = "default-src 'self'; style-src 'self' 'unsafe-inline'; "
            + "img-src 'self' data: blob: https://*.tile.openstreetmap.org; object-src 'none'; base-uri 'none'; "
            + "form-action 'none'; frame-src 'none'";

    private WebView web;
    private Store store;
    private Sync sync;

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        store = new Store(this);
        sync = new Sync(getApplicationContext(), store);
        web = new WebView(this);
        web.setBackgroundColor(0xff14202b);
        setContentView(web);

        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        // OpenStreetMap pide que cada programa se identifique
        s.setUserAgentString(s.getUserAgentString() + " Bretoira/1.0");
        web.addJavascriptInterface(new Bridge(), "BretoiraApp");
        web.setWebChromeClient(new WebChromeClient());
        web.setWebViewClient(new Client());

        if (saved != null && web.restoreState(saved) != null) return;
        if (!openLink(getIntent())) web.loadUrl(store.hasData() ? HOME : HOME + "sync");
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        openLink(intent);
    }

    @Override
    protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        web.saveState(out);
    }

    @Override
    public void onBackPressed() {
        // primero la página: cierra un diálogo abierto o vuelve al historial
        web.evaluateJavascript("!!(window.bretoiraBack && bretoiraBack())", new ValueCallback<String>() {
            @Override
            public void onReceiveValue(String handled) {
                if ("true".equals(handled)) return;
                if (web.canGoBack()) web.goBack();
                else finish();
            }
        });
    }

    /** bretoira://conectar?server=… (botón «Abrir en la app» de la página del ordenador). */
    private boolean openLink(Intent intent) {
        Uri uri = intent == null ? null : intent.getData();
        if (uri == null || !"bretoira".equals(uri.getScheme()) || uri.isOpaque()) return false;
        String server = uri.getQueryParameter("server");
        web.loadUrl(HOME + "sync" + (Sync.validServer(server) ? "?server=" + Uri.encode(server) : ""));
        return true;
    }

    /** Lo que puede pedir la página. Solo se carga contenido propio de la app. */
    private final class Bridge {
        @JavascriptInterface
        public String state() {
            return sync.state();
        }

        @JavascriptInterface
        public void sync(String server, String name, String password) {
            sync.start(server == null ? "" : server, name == null ? "" : name, password == null ? "" : password);
        }

        @JavascriptInterface
        public void forget() {
            sync.forget();
        }
    }

    private final class Client extends WebViewClient {
        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            Uri uri = request.getUrl();
            if ("https".equals(uri.getScheme())) {
                if (HOST.equals(uri.getHost())) return false;
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, uri).addCategory(Intent.CATEGORY_BROWSABLE));
                } catch (ActivityNotFoundException e) {
                    // sin navegador: no se abre
                }
            }
            return true;
        }

        @Override
        public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
            Uri uri = request.getUrl();
            String scheme = uri.getScheme();
            String host = uri.getHost() == null ? "" : uri.getHost();
            if ("data".equals(scheme) || "blob".equals(scheme)) return null;
            if ("https".equals(scheme) && host.endsWith(".tile.openstreetmap.org")) return null;
            if (!"https".equals(scheme) || !HOST.equals(host)) return error(403, "Bloqueado.");
            try {
                return serve(request.getMethod(), uri.getPath() == null ? "/" : uri.getPath());
            } catch (IOException e) {
                return error(404, "No está en la copia del teléfono. Vuelve a sincronizar.");
            }
        }
    }

    private WebResourceResponse serve(String method, String path) throws IOException {
        if (path.startsWith("/api/")) {
            if (!"GET".equals(method)) return error(403, "Esto se hace en el ordenador. La app solo sirve para consultar.");
            InputStream in = store.open(path);
            if (in == null) {
                return error(404, path.endsWith("/analysis")
                        ? "El ordenador no pudo analizar el archivo original de esta sesión, así que no hay detalle que mostrar."
                        : "No está en la copia del teléfono. Vuelve a sincronizar.");
            }
            return response(200, "OK", "application/json", in);
        }
        if (path.equals("/")) return page(store.hasData() ? "index.html" : "sync.html");
        if (path.equals("/sync")) return page("sync.html");
        if (path.equals("/licencia")) return response(200, "OK", "text/plain", getAssets().open("web/LICENSE"));
        if (path.startsWith("/static/") && !path.contains("..")) {
            return response(200, "OK", type(path), getAssets().open("web" + path));
        }
        return error(404, "No existe.");
    }

    private WebResourceResponse page(String name) throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        try (InputStream in = getAssets().open("web/" + name)) {
            byte[] buf = new byte[16 * 1024];
            for (int n; (n = in.read(buf)) > 0; ) out.write(buf, 0, n);
        }
        JSONObject index = store.index();
        JSONObject user = index.optJSONObject("user");
        String when = index.optString("synced"); // 2026-12-31T18:05:00
        when = when.length() < 16 ? "" : "Datos del " + when.substring(8, 10) + "/" + when.substring(5, 7) + "/"
                + when.substring(0, 4) + " a las " + when.substring(11, 16);
        String html = out.toString("UTF-8")
                .replace("@@SYNCED@@", TextUtils.htmlEncode(when))
                .replace("@@USER_ID@@", TextUtils.htmlEncode(user == null ? "" : user.optString("id")))
                .replace("@@USER_NAME@@", TextUtils.htmlEncode(user == null ? "" : user.optString("name")));
        return response(200, "OK", "text/html", new ByteArrayInputStream(html.getBytes(StandardCharsets.UTF_8)));
    }

    private static String type(String path) {
        if (path.endsWith(".js")) return "text/javascript";
        if (path.endsWith(".css")) return "text/css";
        if (path.endsWith(".png")) return "image/png";
        if (path.endsWith(".jpg")) return "image/jpeg";
        if (path.endsWith(".svg")) return "image/svg+xml";
        if (path.endsWith(".woff2")) return "font/woff2";
        return "application/octet-stream";
    }

    private static WebResourceResponse error(int code, String text) {
        String body = "{\"error\":" + JSONObject.quote(text) + "}";
        return response(code, "Error", "application/json", new ByteArrayInputStream(body.getBytes(StandardCharsets.UTF_8)));
    }

    private static WebResourceResponse response(int code, String reason, String mime, InputStream body) {
        Map<String, String> headers = new HashMap<>();
        headers.put("Content-Security-Policy", CSP);
        headers.put("Cache-Control", "no-store");
        headers.put("X-Content-Type-Options", "nosniff");
        boolean text = mime.startsWith("text/") || mime.equals("application/json");
        return new WebResourceResponse(mime, text ? "utf-8" : null, code, reason, headers, body);
    }
}
