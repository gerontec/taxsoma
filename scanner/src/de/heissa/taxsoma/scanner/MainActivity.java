package de.heissa.taxsoma.scanner;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Canvas;
import android.graphics.ColorMatrix;
import android.graphics.ColorMatrixColorFilter;
import android.graphics.Matrix;
import android.graphics.Paint;
import android.media.ExifInterface;
import android.net.Uri;
import android.os.Bundle;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.provider.MediaStore;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import com.googlecode.tesseract.android.TessBaseAPI;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;
import java.util.Locale;

/**
 * taxsoma Scanner: photographs receipts into one A4 PDF (crop, scan look, OCR) and sends it to the user,
 * by default to the user's own e-mail address through the phone's mail app; optionally straight to
 * the paired taxsoma program on the PC in the same Wi-Fi. Nothing goes to a server of taxsoma.
 */
public class MainActivity extends Activity {

    private static final int REQ_PICK = 1;
    private static final int REQ_CAMERA = 2;
    private static final int MAX_SIDE = 2200;          // long side in px, ~A4 at 190 dpi
    private static final int JPEG_QUALITY = 70;
    private static final String OCR_LANG = "deu";
    private static final int AFTER_NONE = 0, AFTER_MAIL = 1, AFTER_PC = 2;

    private static class Page {
        Uri uri;
        int rotation;      // degrees, EXIF + user
        Bitmap rawThumb;   // unrotated preview as photographed
        Bitmap cropThumb;  // unrotated preview after auto crop (null if no sheet found)
        float[] quad;      // detected sheet corners as fractions, null if none
        ImageView view;
    }

    private final List<Page> pages = new ArrayList<>();
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final Runnable buildTask = this::createPdf;
    private CheckBox autoCrop;
    private boolean inSeries;        // camera series running: build the PDF only when it ends
    private boolean building;        // PDF build thread running
    private boolean dirty;           // pages changed since the last PDF
    private boolean rebuildPending;  // change arrived while building
    private int afterBuild;          // send button pressed while the PDF was not current
    private SharedPreferences prefs;
    private Button pcButton;
    private LinearLayout pageList;
    private EditText nameField;
    private CheckBox scanLook;
    private CheckBox ocr;
    private TextView status;
    private Uri lastPdf;
    private Uri pendingShot;   // MediaStore entry the camera is writing to

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = getSharedPreferences("scanner", MODE_PRIVATE);
        buildUi();
        if (handlePairing(getIntent())) return;
        List<Uri> uris = urisFromIntent(getIntent());
        if (uris.isEmpty() && state == null) startShot();
        else addPages(uris);
    }

    private void buildUi() {
        int pad = dp(12);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(pad, pad, pad, pad);

        nameField = new EditText(this);
        nameField.setSingleLine();
        nameField.setHint("Dateiname");
        nameField.setText("Scan_" + new SimpleDateFormat("yyyyMMdd_HHmm", Locale.GERMANY).format(new Date()));
        root.addView(nameField);

        autoCrop = new CheckBox(this);
        autoCrop.setText("Seite automatisch zuschneiden + entzerren");
        autoCrop.setChecked(true);
        autoCrop.setOnCheckedChangeListener((b, on) -> {
            for (Page p : pages) showThumb(p);
            scheduleBuild();
        });
        root.addView(autoCrop);

        scanLook = new CheckBox(this);
        scanLook.setText("Scan-Look (Graustufen, mehr Kontrast)");
        scanLook.setChecked(true);
        scanLook.setOnCheckedChangeListener((b, on) -> scheduleBuild());
        root.addView(scanLook);

        ocr = new CheckBox(this);
        ocr.setText("Texterkennung (Text in PDF-Metadaten)");
        ocr.setChecked(true);
        ocr.setOnCheckedChangeListener((b, on) -> scheduleBuild());
        root.addView(ocr);

        LinearLayout buttons = new LinearLayout(this);
        buttons.addView(button("📷 Serie", v -> startShot()));
        buttons.addView(button("+ Galerie", v -> pickImages()));
        root.addView(buttons);

        LinearLayout shareRow = new LinearLayout(this);
        shareRow.addView(button("✉ Per E-Mail senden", v -> send(AFTER_MAIL)));
        pcButton = button("→ An PC (WLAN)", v -> send(AFTER_PC));
        shareRow.addView(pcButton);
        Button settings = button("⚙", v -> settingsDialog());
        settings.setLayoutParams(new LinearLayout.LayoutParams(-2, -2));
        shareRow.addView(settings);
        root.addView(shareRow);
        updatePcButton();

        status = new TextView(this);
        status.setPadding(0, pad / 2, 0, pad / 2);
        root.addView(status);

        ScrollView scroll = new ScrollView(this);
        pageList = new LinearLayout(this);
        pageList.setOrientation(LinearLayout.VERTICAL);
        scroll.addView(pageList);
        root.addView(scroll, new LinearLayout.LayoutParams(-1, 0, 1f));

        setContentView(root);
    }

    private Button button(String text, View.OnClickListener l) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setOnClickListener(l);
        b.setLayoutParams(new LinearLayout.LayoutParams(0, -2, 1f));
        return b;
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    private static List<Uri> urisFromIntent(Intent in) {
        List<Uri> out = new ArrayList<>();
        if (in == null) return out;
        if (Intent.ACTION_SEND.equals(in.getAction())) {
            Uri u = in.getParcelableExtra(Intent.EXTRA_STREAM, Uri.class);
            if (u != null) out.add(u);
        } else if (Intent.ACTION_SEND_MULTIPLE.equals(in.getAction())) {
            ArrayList<Uri> list = in.getParcelableArrayListExtra(Intent.EXTRA_STREAM, Uri.class);
            if (list != null) out.addAll(list);
        }
        return out;
    }

    private void pickImages() {
        Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        i.addCategory(Intent.CATEGORY_OPENABLE);
        i.setType("image/*");
        i.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
        startActivityForResult(i, REQ_PICK);
    }

    /** Opens the camera for one shot; on success the next shot starts immediately, Back ends the series. */
    private void startShot() {
        ContentValues cv = new ContentValues();
        cv.put(MediaStore.MediaColumns.DISPLAY_NAME,
                "scan_" + new SimpleDateFormat("yyyyMMdd_HHmmss_SSS", Locale.GERMANY).format(new Date()) + ".jpg");
        cv.put(MediaStore.MediaColumns.MIME_TYPE, "image/jpeg");
        cv.put(MediaStore.MediaColumns.RELATIVE_PATH, Environment.DIRECTORY_PICTURES + "/Scans");
        pendingShot = getContentResolver().insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, cv);
        if (pendingShot == null) { toast("Kein Speicherplatz für Foto"); return; }
        Intent i = new Intent(MediaStore.ACTION_IMAGE_CAPTURE);
        i.putExtra(MediaStore.EXTRA_OUTPUT, pendingShot);
        i.addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION | Intent.FLAG_GRANT_READ_URI_PERMISSION);
        try {
            inSeries = true;
            startActivityForResult(i, REQ_CAMERA);
        } catch (Exception e) {
            inSeries = false;
            getContentResolver().delete(pendingShot, null, null);
            pendingShot = null;
            toast("Keine Kamera-App");
        }
    }

    @Override
    protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        if (pendingShot != null) out.putParcelable("pendingShot", pendingShot);
        ArrayList<Uri> uris = new ArrayList<>();
        ArrayList<Integer> rots = new ArrayList<>();
        for (Page p : pages) { uris.add(p.uri); rots.add(p.rotation); }
        out.putParcelableArrayList("pages", uris);
        out.putIntegerArrayList("rotations", rots);
    }

    @Override
    protected void onRestoreInstanceState(Bundle in) {
        super.onRestoreInstanceState(in);
        pendingShot = in.getParcelable("pendingShot", Uri.class);
        ArrayList<Uri> uris = in.getParcelableArrayList("pages", Uri.class);
        if (uris != null && !uris.isEmpty()) addPages(uris, in.getIntegerArrayList("rotations"));
    }

    @Override
    protected void onActivityResult(int req, int res, Intent data) {
        if (req == REQ_CAMERA) {
            Uri shot = pendingShot;
            pendingShot = null;
            if (shot == null) { inSeries = false; scheduleBuild(); return; }
            if (res == RESULT_OK) {
                List<Uri> one = new ArrayList<>();
                one.add(shot);
                addPages(one);
                startShot();
            } else {
                getContentResolver().delete(shot, null, null);
                inSeries = false;          // Back in the camera ends the series → build PDF
                scheduleBuild();
            }
            return;
        }
        if (req != REQ_PICK || res != RESULT_OK || data == null) return;
        List<Uri> uris = new ArrayList<>();
        if (data.getClipData() != null) {
            for (int i = 0; i < data.getClipData().getItemCount(); i++)
                uris.add(data.getClipData().getItemAt(i).getUri());
        } else if (data.getData() != null) {
            uris.add(data.getData());
        }
        addPages(uris);
    }

    private void addPages(List<Uri> uris) {
        addPages(uris, null);
    }

    private void addPages(List<Uri> uris, List<Integer> rotations) {
        status.setText("Lade " + uris.size() + " Foto(s) …");
        new Thread(() -> {
            List<Page> loaded = new ArrayList<>();
            for (int k = 0; k < uris.size(); k++) {
                Uri u = uris.get(k);
                try {
                    Page p = new Page();
                    p.uri = u;
                    p.rotation = rotations != null && k < rotations.size() ? rotations.get(k) : exifRotation(u);
                    p.rawThumb = decode(u, 600);
                    if (p.rawThumb == null) continue;
                    p.quad = PageCrop.detect(p.rawThumb);
                    if (p.quad != null) p.cropThumb = PageCrop.warp(p.rawThumb, p.quad, 600);
                    loaded.add(p);
                } catch (Exception e) {
                    runOnUiThread(() -> toast("Fehler: " + e.getMessage()));
                }
            }
            runOnUiThread(() -> {
                for (Page p : loaded) addPageView(p);
                updateStatus();
                scheduleBuild();
            });
        }).start();
    }

    private void addPageView(Page p) {
        pages.add(p);
        LinearLayout row = new LinearLayout(this);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setPadding(0, dp(6), 0, dp(6));

        p.view = new ImageView(this);
        p.view.setAdjustViewBounds(true);
        showThumb(p);
        row.addView(p.view, new LinearLayout.LayoutParams(0, dp(200), 1f));

        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.addView(smallButton("⟲", v -> rotate(p, -90)));
        col.addView(smallButton("⟳", v -> rotate(p, 90)));
        col.addView(smallButton("✕", v -> {
            pages.remove(p);
            pageList.removeView(row);
            updateStatus();
            scheduleBuild();
        }));
        row.addView(col);
        pageList.addView(row);
    }

    private Button smallButton(String text, View.OnClickListener l) {
        Button b = new Button(this);
        b.setText(text);
        b.setTextSize(20);
        b.setOnClickListener(l);
        return b;
    }

    private void rotate(Page p, int delta) {
        p.rotation = ((p.rotation + delta) % 360 + 360) % 360;
        p.view.setRotation(p.rotation);
        scheduleBuild();
    }

    private void showThumb(Page p) {
        boolean crop = autoCrop.isChecked() && p.cropThumb != null;
        p.view.setImageBitmap(crop ? p.cropThumb : p.rawThumb);
        p.view.setRotation(p.rotation);
    }

    /** Pages changed: (re)build the PDF automatically shortly after, unless a camera series runs. */
    private void scheduleBuild() {
        dirty = true;
        lastPdfStale();
        if (inSeries) return;
        ui.removeCallbacks(buildTask);
        ui.postDelayed(buildTask, 800);
    }

    private void lastPdfStale() {
        if (pages.isEmpty() && lastPdf != null) {
            getContentResolver().delete(lastPdf, null, null);
            lastPdf = null;
            dirty = false;
        }
    }

    private void updateStatus() {
        status.setText(pages.size() + " Seite(n)" + (lastPdf != null && !dirty ? " · PDF fertig (Download/Scans)" : ""));
    }

    private int exifRotation(Uri u) {
        try (InputStream in = getContentResolver().openInputStream(u)) {
            int o = new ExifInterface(in).getAttributeInt(ExifInterface.TAG_ORIENTATION, ExifInterface.ORIENTATION_NORMAL);
            switch (o) {
                case ExifInterface.ORIENTATION_ROTATE_90: return 90;
                case ExifInterface.ORIENTATION_ROTATE_180: return 180;
                case ExifInterface.ORIENTATION_ROTATE_270: return 270;
                default: return 0;
            }
        } catch (Exception e) {
            return 0;
        }
    }

    /** Decodes an image so that its long side is at most maxSide px (unrotated). */
    private Bitmap decode(Uri u, int maxSide) throws Exception {
        ContentResolver cr = getContentResolver();
        BitmapFactory.Options o = new BitmapFactory.Options();
        o.inJustDecodeBounds = true;
        try (InputStream in = cr.openInputStream(u)) { BitmapFactory.decodeStream(in, null, o); }
        int sample = 1;
        while (Math.max(o.outWidth, o.outHeight) / (sample * 2) >= maxSide) sample *= 2;
        BitmapFactory.Options o2 = new BitmapFactory.Options();
        o2.inSampleSize = sample;
        Bitmap b;
        try (InputStream in = cr.openInputStream(u)) { b = BitmapFactory.decodeStream(in, null, o2); }
        if (b == null) return null;
        float scale = (float) maxSide / Math.max(b.getWidth(), b.getHeight());
        if (scale < 1f) {
            Bitmap s = Bitmap.createScaledBitmap(b, Math.round(b.getWidth() * scale), Math.round(b.getHeight() * scale), true);
            b.recycle();
            b = s;
        }
        return b;
    }

    private void createPdf() {
        if (pages.isEmpty()) return;
        if (building) { rebuildPending = true; return; }
        building = true;
        dirty = false;
        String name = nameField.getText().toString().trim().replaceAll("[\\\\/:*?\"<>|]", "_");
        if (name.isEmpty()) name = "Scan";
        if (!name.toLowerCase(Locale.ROOT).endsWith(".pdf")) name += ".pdf";
        final String fileName = name;
        final boolean look = scanLook.isChecked();
        final boolean withOcr = ocr.isChecked();
        final boolean crop = autoCrop.isChecked();
        final List<Page> snapshot = new ArrayList<>(pages);
        status.setText("Erstelle PDF …");
        new Thread(() -> {
            try {
                Uri out = writePdf(snapshot, fileName, look, withOcr, crop);
                runOnUiThread(() -> {
                    if (lastPdf != null) getContentResolver().delete(lastPdf, null, null);  // replaced
                    lastPdf = out;
                    building = false;
                    if (rebuildPending || dirty) { rebuildPending = false; createPdf(); return; }
                    updateStatus();
                    int after = afterBuild;
                    afterBuild = AFTER_NONE;
                    if (after != AFTER_NONE) deliver(after);
                });
            } catch (Exception e) {
                runOnUiThread(() -> {
                    building = false;
                    afterBuild = AFTER_NONE;
                    status.setText("Fehler: " + e.getMessage());
                });
            }
        }).start();
    }

    private Uri writePdf(List<Page> list, String fileName, boolean look, boolean withOcr,
                         boolean crop) throws Exception {
        Paint paint = new Paint(Paint.FILTER_BITMAP_FLAG);
        if (look) {
            ColorMatrix cm = new ColorMatrix();
            cm.setSaturation(0f);
            float c = 1.5f, t = -0.5f * 128f + 25f;
            cm.postConcat(new ColorMatrix(new float[]{
                    c, 0, 0, 0, t,
                    0, c, 0, 0, t,
                    0, 0, c, 0, t,
                    0, 0, 0, 1, 0}));
            paint.setColorFilter(new ColorMatrixColorFilter(cm));
        }
        TessBaseAPI tess = null;
        if (withOcr) {
            tess = new TessBaseAPI();
            if (!tess.init(tessDataDir().getAbsolutePath(), OCR_LANG)) {
                tess.recycle();
                tess = null;
                runOnUiThread(() -> toast("OCR nicht verfügbar"));
            }
        }
        PdfWriter pdf = new PdfWriter();
        try {
            int n = 0;
            for (Page p : list) {
                n++;
                final String msg = "Seite " + n + "/" + list.size() + (tess != null ? " · Texterkennung …" : " …");
                runOnUiThread(() -> status.setText(msg));
                Bitmap src = decode(p.uri, crop && p.quad != null ? MAX_SIDE * 3 / 2 : MAX_SIDE);
                if (src == null) continue;
                if (crop && p.quad != null) {
                    Bitmap warped = PageCrop.warp(src, p.quad, MAX_SIDE);
                    if (warped != null) { src.recycle(); src = warped; }
                }
                Matrix m = new Matrix();
                m.postRotate(p.rotation);
                Bitmap rotated = p.rotation != 0
                        ? Bitmap.createBitmap(src, 0, 0, src.getWidth(), src.getHeight(), m, true) : src;
                // draw onto an opaque bitmap so the scan look is applied and JPEG gets no alpha
                Bitmap img = Bitmap.createBitmap(rotated.getWidth(), rotated.getHeight(), Bitmap.Config.ARGB_8888);
                Canvas cv = new Canvas(img);
                cv.drawColor(0xffffffff);
                cv.drawBitmap(rotated, 0, 0, paint);
                if (rotated != src) rotated.recycle();
                src.recycle();

                String text = "";
                if (tess != null) {
                    tess.setImage(img);
                    text = tess.getUTF8Text();
                    tess.clear();
                }
                ByteArrayOutputStream jpeg = new ByteArrayOutputStream();
                img.compress(Bitmap.CompressFormat.JPEG, JPEG_QUALITY, jpeg);
                pdf.addPage(jpeg.toByteArray(), img.getWidth(), img.getHeight(), text);
                img.recycle();
            }
        } finally {
            if (tess != null) tess.recycle();
        }

        ContentValues cv = new ContentValues();
        cv.put(MediaStore.MediaColumns.DISPLAY_NAME, fileName);
        cv.put(MediaStore.MediaColumns.MIME_TYPE, "application/pdf");
        cv.put(MediaStore.MediaColumns.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/Scans");
        Uri uri = getContentResolver().insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, cv);
        if (uri == null) throw new Exception("Speichern fehlgeschlagen");
        try (OutputStream os = getContentResolver().openOutputStream(uri)) {
            pdf.write(os, fileName.replaceAll("(?i)\\.pdf$", ""));
        }
        return uri;
    }

    /** Copies the bundled traineddata from assets once; Tesseract wants <dir>/tessdata/<lang>.traineddata. */
    private File tessDataDir() throws Exception {
        File dir = new File(getFilesDir(), "tess");
        File data = new File(dir, "tessdata/" + OCR_LANG + ".traineddata");
        if (!data.exists()) {
            data.getParentFile().mkdirs();
            File tmp = new File(data.getPath() + ".tmp");
            try (InputStream in = getAssets().open("tessdata/" + OCR_LANG + ".traineddata");
                 OutputStream out = new FileOutputStream(tmp)) {
                byte[] buf = new byte[65536];
                int len;
                while ((len = in.read(buf)) > 0) out.write(buf, 0, len);
            }
            if (!tmp.renameTo(data)) throw new Exception("tessdata copy failed");
        }
        return dir;
    }

    /** Send button: builds the PDF first if it is not current, then hands it over. */
    private void send(int how) {
        if (pages.isEmpty()) { toast("Keine Seiten"); return; }
        if (building || dirty || lastPdf == null) {
            afterBuild = how;
            status.setText("PDF wird erstellt, danach gesendet …");
            ui.removeCallbacks(buildTask);
            createPdf();
            return;
        }
        deliver(how);
    }

    private void deliver(int how) {
        if (how == AFTER_PC) sendToPc();
        else if (prefs.getString("email", "").isEmpty()) askEmail(true);
        else mailPdf();
    }

    private String title() {
        String name = nameField.getText().toString().trim();
        return name.isEmpty() ? "Scan" : name;
    }

    /** Default: the phone's own mail app with the PDF attached, addressed to the user. */
    private void mailPdf() {
        Intent i = new Intent(Intent.ACTION_SEND);
        i.setType("application/pdf");
        i.putExtra(Intent.EXTRA_EMAIL, new String[]{prefs.getString("email", "")});
        i.putExtra(Intent.EXTRA_SUBJECT, "Beleg: " + title());
        i.putExtra(Intent.EXTRA_TEXT, "Beleg aus taxsoma Scanner (" + pages.size() + " Seite(n)). "
                + "Den Anhang in taxsoma unter „Belege vom Handy“ mit „PDF übernehmen“ ablegen.");
        i.putExtra(Intent.EXTRA_STREAM, lastPdf);
        i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        i.setSelector(new Intent(Intent.ACTION_SENDTO, Uri.parse("mailto:")));  // mail apps only
        try {
            startActivity(i);
            status.setText("An Mail-App übergeben: " + prefs.getString("email", ""));
        } catch (Exception e) {
            i.setSelector(null);
            startActivity(Intent.createChooser(i, "PDF senden"));
        }
    }

    private void askEmail(boolean thenSend) {
        EditText mail = new EditText(this);
        mail.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_EMAIL_ADDRESS);
        mail.setHint("name@beispiel.de");
        mail.setText(prefs.getString("email", ""));
        new AlertDialog.Builder(this)
                .setTitle("Ihre E-Mail-Adresse")
                .setMessage("Die Belege gehen über Ihre Mail-App an diese Adresse. Sie bleibt nur auf diesem Handy.")
                .setView(mail)
                .setPositiveButton(thenSend ? "Senden" : "Speichern", (d, w) -> {
                    String a = mail.getText().toString().trim();
                    if (!a.matches("[^@\\s]+@[^@\\s]+\\.[^@\\s]+")) { toast("Keine gültige Adresse"); return; }
                    prefs.edit().putString("email", a).apply();
                    if (thenSend) mailPdf();
                })
                .setNegativeButton("Abbrechen", null)
                .show();
    }

    private void settingsDialog() {
        String pc = prefs.getString("pc_hosts", "");
        String[] items = {
                "E-Mail-Adresse: " + (prefs.getString("email", "").isEmpty() ? "–" : prefs.getString("email", "")),
                pc.isEmpty() ? "Mit PC koppeln (WLAN) …" : "PC gekoppelt (" + pc + "): entkoppeln"};
        new AlertDialog.Builder(this)
                .setTitle("Einstellungen")
                .setItems(items, (d, w) -> {
                    if (w == 0) askEmail(false);
                    else if (pc.isEmpty()) pairHelp();
                    else {
                        prefs.edit().remove("pc_hosts").remove("pc_port").remove("pc_token").remove("pc_fp").apply();
                        updatePcButton();
                        toast("PC entkoppelt");
                    }
                })
                .show();
    }

    private void pairHelp() {
        EditText link = new EditText(this);
        link.setHint("taxsoma-scan:1?…");
        new AlertDialog.Builder(this)
                .setTitle("Mit PC koppeln")
                .setMessage("Am PC in taxsoma „Belege vom Handy“ → „Handy koppeln“. Den QR-Code mit der "
                        + "Kamera-App fotografieren und den Link öffnen, oder den Kopplungstext hier einfügen.")
                .setView(link)
                .setPositiveButton("Koppeln", (d, w) -> {
                    if (!pair(link.getText().toString().trim())) toast("Kein gültiger Kopplungstext");
                })
                .setNegativeButton("Abbrechen", null)
                .show();
    }

    /** taxsoma-scan:1?h=ip1,ip2&p=port&t=token&fp=sha256 (opaque URI, parsed by hand). */
    private boolean handlePairing(Intent in) {
        if (in == null || !Intent.ACTION_VIEW.equals(in.getAction()) || in.getData() == null) return false;
        if (pair(in.getData().toString())) {
            new AlertDialog.Builder(this).setTitle("Gekoppelt")
                    .setMessage("Belege können jetzt mit „An PC (WLAN)“ direkt an taxsoma auf "
                            + prefs.getString("pc_hosts", "") + " gehen, solange taxsoma dort geöffnet ist.")
                    .setPositiveButton("OK", null).show();
        } else toast("Kopplungscode ungültig");
        return true;
    }

    private boolean pair(String text) {
        if (!text.startsWith("taxsoma-scan:1?")) return false;
        String h = null, p = null, t = null, fp = null;
        for (String kv : text.substring(text.indexOf('?') + 1).split("&")) {
            int e = kv.indexOf('=');
            if (e < 0) continue;
            String k = kv.substring(0, e), v = Uri.decode(kv.substring(e + 1));
            if (k.equals("h")) h = v; else if (k.equals("p")) p = v; else if (k.equals("t")) t = v; else if (k.equals("fp")) fp = v;
        }
        if (h == null || h.isEmpty() || p == null || !p.matches("\\d{1,5}") || t == null || t.length() < 16
                || fp == null || !fp.matches("[0-9a-f]{64}")) return false;
        prefs.edit().putString("pc_hosts", h).putInt("pc_port", Integer.parseInt(p))
                .putString("pc_token", t).putString("pc_fp", fp).apply();
        updatePcButton();
        return true;
    }

    private void updatePcButton() {
        if (pcButton != null) pcButton.setVisibility(prefs.getString("pc_hosts", "").isEmpty() ? View.GONE : View.VISIBLE);
    }

    /** Optional: HTTPS to the paired taxsoma window in the same Wi-Fi, certificate pinned. */
    private void sendToPc() {
        Uri pdf = lastPdf;
        String name = title();
        status.setText("Sende an PC …");
        new Thread(() -> {
            try (InputStream in = getContentResolver().openInputStream(pdf)) {
                ByteArrayOutputStream buf = new ByteArrayOutputStream();
                byte[] b = new byte[65536];
                int n;
                while ((n = in.read(b)) > 0) buf.write(b, 0, n);
                String where = PcSender.send(prefs.getString("pc_hosts", "").split(","), prefs.getInt("pc_port", 0),
                        prefs.getString("pc_token", ""), prefs.getString("pc_fp", ""), name, buf.toByteArray());
                runOnUiThread(() -> { status.setText("Am PC abgelegt: " + where); toast("An PC gesendet"); });
            } catch (Exception e) {
                String msg = String.valueOf(e.getMessage());
                runOnUiThread(() -> status.setText("PC nicht erreicht: " + msg
                        + "\n(taxsoma am PC geöffnet? Gleiches WLAN? Sonst per E-Mail senden.)"));
            }
        }).start();
    }

    private void toast(String s) {
        Toast.makeText(this, s, Toast.LENGTH_SHORT).show();
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        if (handlePairing(intent)) return;
        List<Uri> uris = urisFromIntent(intent);
        if (!uris.isEmpty()) addPages(uris);
    }
}
