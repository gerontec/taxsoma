package de.heissa.taxsoma.scanner;

import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Matrix;
import android.graphics.Paint;

import java.util.ArrayDeque;

/**
 * Automatic page crop without OpenCV: finds the sheet of paper (bright, low saturation,
 * connected to the image centre) in a small preview, takes its four corners and
 * straightens it with a perspective transform.
 */
final class PageCrop {

    private static final float A4 = 297f / 210f;

    private PageCrop() { }

    /**
     * Detects the page in {@code img}; returns the corners TL, TR, BR, BL as fractions of
     * width/height (x0,y0,…,x3,y3), or null if no plausible sheet was found.
     */
    static float[] detect(Bitmap img) {
        int w = img.getWidth(), h = img.getHeight();
        int[] px = new int[w * h];
        img.getPixels(px, 0, w, 0, 0, w, h);

        // score: brightness minus saturation → white paper high, coloured/dark background low
        int[] score = new int[w * h];
        int[] hist = new int[256];
        for (int i = 0; i < px.length; i++) {
            int c = px[i];
            int r = (c >> 16) & 0xff, g = (c >> 8) & 0xff, b = c & 0xff;
            int max = Math.max(r, Math.max(g, b)), min = Math.min(r, Math.min(g, b));
            // half saturation penalty: warm indoor light tints white paper yellow
            score[i] = Math.max(0, Math.min(255, (r * 3 + g * 6 + b) / 10 - (max - min) / 2));
        }
        score = boxBlur(score, w, h, 3);   // 7x7 mean: text and paper texture vanish
        for (int v : score) hist[v]++;
        int thr = otsu(hist, px.length);
        boolean[] mask = new boolean[w * h];
        for (int i = 0; i < mask.length; i++) mask[i] = score[i] > thr;

        // largest bright component reachable from the central 40 % of the image
        boolean[] seen = new boolean[w * h];
        ArrayDeque<Integer> q = new ArrayDeque<>();
        int count = 0, tl = 0, br = 0, tr = 0, bl = 0;
        int cx = w / 2, cy = h / 2;
        for (int sy = cy - h / 5; sy < cy + h / 5; sy += 8) {
            for (int sx = cx - w / 5; sx < cx + w / 5; sx += 8) {
                int seed = sy * w + sx;
                if (!mask[seed] || seen[seed]) continue;
                q.add(seed);
                seen[seed] = true;
                int n = 0, ctl = seed, cbr = seed, ctr = seed, cbl = seed;
                while (!q.isEmpty()) {
                    int i = q.poll();
                    n++;
                    int x = i % w, y = i / w;
                    // extreme points along the diagonals give the corners
                    if (x + y < ctl % w + ctl / w) ctl = i;
                    if (x + y > cbr % w + cbr / w) cbr = i;
                    if (x - y > ctr % w - ctr / w) ctr = i;
                    if (x - y < cbl % w - cbl / w) cbl = i;
                    if (x > 0) visit(i - 1, mask, seen, q);
                    if (x < w - 1) visit(i + 1, mask, seen, q);
                    if (y > 0) visit(i - w, mask, seen, q);
                    if (y < h - 1) visit(i + w, mask, seen, q);
                }
                if (n > count) { count = n; tl = ctl; br = cbr; tr = ctr; bl = cbl; }
            }
        }
        if (count == 0) return null;
        float[] p = {
                tl % w, tl / w, tr % w, tr / w,
                br % w, br / w, bl % w, bl / w};

        float area = quadArea(p);
        float total = (float) w * h;
        if (area < 0.15f * total) return null;              // too small: probably not the sheet
        if (area > 0.97f * total) return null;              // sheet fills the photo: nothing to crop
        if (count < 0.80f * area) return null;              // component is not quad-shaped
        if (!convex(p)) return null;

        for (int k = 0; k < 8; k += 2) { p[k] /= (w - 1); p[k + 1] /= (h - 1); }
        return p;
    }

    /** Mean filter with radius k via summed-area table (edges clamped). */
    private static int[] boxBlur(int[] v, int w, int h, int k) {
        long[] sat = new long[(w + 1) * (h + 1)];
        for (int y = 0; y < h; y++) {
            long row = 0;
            for (int x = 0; x < w; x++) {
                row += v[y * w + x];
                sat[(y + 1) * (w + 1) + x + 1] = sat[y * (w + 1) + x + 1] + row;
            }
        }
        int[] out = new int[w * h];
        for (int y = 0; y < h; y++) {
            int y0 = Math.max(0, y - k), y1 = Math.min(h, y + k + 1);
            for (int x = 0; x < w; x++) {
                int x0 = Math.max(0, x - k), x1 = Math.min(w, x + k + 1);
                long sum = sat[y1 * (w + 1) + x1] - sat[y0 * (w + 1) + x1]
                        - sat[y1 * (w + 1) + x0] + sat[y0 * (w + 1) + x0];
                out[y * w + x] = (int) (sum / ((long) (x1 - x0) * (y1 - y0)));
            }
        }
        return out;
    }

    private static void visit(int j, boolean[] mask, boolean[] seen, ArrayDeque<Integer> q) {
        if (mask[j] && !seen[j]) { seen[j] = true; q.add(j); }
    }

    /** Straightens the quad (fractions from {@link #detect}) of {@code src}; long side ≤ maxSide. */
    static Bitmap warp(Bitmap src, float[] frac, int maxSide) {
        int w = src.getWidth(), h = src.getHeight();
        float[] s = new float[8];
        for (int k = 0; k < 8; k += 2) { s[k] = frac[k] * w; s[k + 1] = frac[k + 1] * h; }
        float top = dist(s, 0, 1), right = dist(s, 1, 2), bottom = dist(s, 2, 3), left = dist(s, 3, 0);
        float ow = Math.max(top, bottom), oh = Math.max(left, right);
        // snap to A4 proportions when close (photos are always a bit skewed)
        float ratio = Math.max(ow, oh) / Math.min(ow, oh);
        if (Math.abs(ratio - A4) / A4 < 0.12f) {
            if (oh >= ow) oh = ow * A4; else ow = oh * A4;
        }
        float scale = Math.min(1f, maxSide / Math.max(ow, oh));
        int outW = Math.max(1, Math.round(ow * scale)), outH = Math.max(1, Math.round(oh * scale));
        float[] d = {0, 0, outW, 0, outW, outH, 0, outH};
        Matrix m = new Matrix();
        if (!m.setPolyToPoly(s, 0, d, 0, 4)) return null;
        Bitmap out = Bitmap.createBitmap(outW, outH, Bitmap.Config.ARGB_8888);
        Canvas c = new Canvas(out);
        c.drawColor(0xffffffff);
        c.drawBitmap(src, m, new Paint(Paint.FILTER_BITMAP_FLAG));
        return out;
    }

    private static float dist(float[] p, int a, int b) {
        return (float) Math.hypot(p[2 * a] - p[2 * b], p[2 * a + 1] - p[2 * b + 1]);
    }

    private static float quadArea(float[] p) {
        float a = 0;
        for (int k = 0; k < 4; k++) {
            int n = (k + 1) % 4;
            a += p[2 * k] * p[2 * n + 1] - p[2 * n] * p[2 * k + 1];
        }
        return Math.abs(a) / 2f;
    }

    private static boolean convex(float[] p) {
        int sign = 0;
        for (int k = 0; k < 4; k++) {
            int a = k, b = (k + 1) % 4, c = (k + 2) % 4;
            float cross = (p[2 * b] - p[2 * a]) * (p[2 * c + 1] - p[2 * b + 1])
                    - (p[2 * b + 1] - p[2 * a + 1]) * (p[2 * c] - p[2 * b]);
            int sg = cross > 0 ? 1 : cross < 0 ? -1 : 0;
            if (sg == 0) return false;
            if (sign == 0) sign = sg; else if (sg != sign) return false;
        }
        return true;
    }

    private static int otsu(int[] hist, int total) {
        long sum = 0;
        for (int i = 0; i < 256; i++) sum += (long) i * hist[i];
        long sumB = 0;
        int wB = 0, best = 128;
        double max = -1;
        for (int t = 0; t < 256; t++) {
            wB += hist[t];
            if (wB == 0) continue;
            int wF = total - wB;
            if (wF == 0) break;
            sumB += (long) t * hist[t];
            double mB = (double) sumB / wB, mF = (double) (sum - sumB) / wF;
            double between = (double) wB * wF * (mB - mF) * (mB - mF);
            if (between > max) { max = between; best = t; }
        }
        return best;
    }
}
