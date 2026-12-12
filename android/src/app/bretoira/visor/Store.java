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
import android.util.AtomicFile;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.HashSet;
import java.util.Iterator;
import java.util.Set;
import java.util.zip.GZIPInputStream;

/**
 * La copia guardada en el teléfono: un índice (dirección → huella) y un archivo
 * comprimido por respuesta. Está en la carpeta privada de la app.
 */
final class Store {
    private final File dir;
    private final AtomicFile indexFile;
    private JSONObject index;

    Store(Context context) {
        dir = new File(context.getFilesDir(), "copia");
        dir.mkdirs();
        indexFile = new AtomicFile(new File(dir, "indice.json"));
        try {
            index = new JSONObject(new String(indexFile.readFully(), StandardCharsets.UTF_8));
        } catch (IOException | JSONException e) {
            index = new JSONObject();
        }
    }

    synchronized JSONObject index() {
        return index;
    }

    synchronized boolean hasData() {
        return index.has("items");
    }

    File blob(String hash) {
        return new File(dir, hash + ".gz");
    }

    /** Respuesta guardada de una dirección de la API, o null. */
    synchronized InputStream open(String path) throws IOException {
        JSONObject items = index.optJSONObject("items");
        JSONObject item = items == null ? null : items.optJSONObject(path);
        if (item == null) return null;
        return new GZIPInputStream(new FileInputStream(blob(item.optString("hash"))));
    }

    /** Cambia a la copia nueva de golpe y borra lo que ya no se usa. */
    synchronized void commit(JSONObject fresh) throws IOException {
        FileOutputStream out = indexFile.startWrite();
        try {
            out.write(fresh.toString().getBytes(StandardCharsets.UTF_8));
            indexFile.finishWrite(out);
        } catch (IOException e) {
            indexFile.failWrite(out);
            throw e;
        }
        index = fresh;
        Set<String> keep = new HashSet<>();
        JSONObject items = fresh.optJSONObject("items");
        if (items != null) {
            for (Iterator<String> it = items.keys(); it.hasNext(); ) {
                keep.add(items.optJSONObject(it.next()).optString("hash") + ".gz");
            }
        }
        File[] files = dir.listFiles();
        if (files == null) return;
        for (File f : files) {
            if (!f.getName().startsWith("indice") && !keep.contains(f.getName())) f.delete();
        }
    }

    synchronized void clear() {
        indexFile.delete();
        index = new JSONObject();
        File[] files = dir.listFiles();
        if (files != null) for (File f : files) f.delete();
    }
}
