package de.heissa.taxsoma.scanner;

import java.io.IOException;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;
import java.util.Locale;
import java.util.TimeZone;

/**
 * Minimal PDF writer: one JPEG (DCTDecode) per page, fitted on A4, plus an XMP metadata
 * stream carrying the OCR text (dc:description = whole text, taxsoma:pages = text per page).
 */
class PdfWriter {

    static final int A4_W = 595, A4_H = 842;   // points

    private static class PageData {
        byte[] jpeg;
        int width, height;
        String text;
    }

    private final List<PageData> pages = new ArrayList<>();

    void addPage(byte[] jpeg, int width, int height, String text) {
        PageData p = new PageData();
        p.jpeg = jpeg;
        p.width = width;
        p.height = height;
        p.text = text == null ? "" : text.trim();
        pages.add(p);
    }

    void write(OutputStream out, String title) throws IOException {
        CountingStream os = new CountingStream(out);
        List<Long> offsets = new ArrayList<>();
        int n = pages.size();
        // object numbers: 1 catalog, 2 pages, 3 info, 4 metadata, then 3 per page (page, content, image)
        int first = 5;

        os.ascii("%PDF-1.4\n%âãÏÓ\n");

        StringBuilder kids = new StringBuilder();
        for (int i = 0; i < n; i++) kids.append(first + 3 * i).append(" 0 R ");

        offsets.add(os.count);
        os.ascii("1 0 obj\n<< /Type /Catalog /Pages 2 0 R /Metadata 4 0 R >>\nendobj\n");
        offsets.add(os.count);
        os.ascii("2 0 obj\n<< /Type /Pages /Kids [" + kids + "] /Count " + n + " >>\nendobj\n");

        String now = new SimpleDateFormat("yyyyMMddHHmmss", Locale.ROOT).format(new Date());
        offsets.add(os.count);
        os.ascii("3 0 obj\n<< /Title " + pdfString(title) + " /Producer (taxsoma Scanner)"
                + " /CreationDate (D:" + now + ") >>\nendobj\n");

        byte[] xmp = xmp(title).getBytes(StandardCharsets.UTF_8);
        offsets.add(os.count);
        os.ascii("4 0 obj\n<< /Type /Metadata /Subtype /XML /Length " + xmp.length + " >>\nstream\n");
        os.write(xmp);
        os.ascii("\nendstream\nendobj\n");

        for (int i = 0; i < n; i++) {
            PageData p = pages.get(i);
            int pageObj = first + 3 * i, contentObj = pageObj + 1, imageObj = pageObj + 2;
            boolean landscape = p.width > p.height;
            int pw = landscape ? A4_H : A4_W, ph = landscape ? A4_W : A4_H;
            float s = Math.min((float) pw / p.width, (float) ph / p.height);
            float w = p.width * s, h = p.height * s;
            float x = (pw - w) / 2f, y = (ph - h) / 2f;

            offsets.add(os.count);
            os.ascii(pageObj + " 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 " + pw + " " + ph + "]"
                    + " /Resources << /XObject << /Im0 " + imageObj + " 0 R >> >>"
                    + " /Contents " + contentObj + " 0 R >>\nendobj\n");

            byte[] content = String.format(Locale.ROOT, "q %.2f 0 0 %.2f %.2f %.2f cm /Im0 Do Q", w, h, x, y)
                    .getBytes(StandardCharsets.US_ASCII);
            offsets.add(os.count);
            os.ascii(contentObj + " 0 obj\n<< /Length " + content.length + " >>\nstream\n");
            os.write(content);
            os.ascii("\nendstream\nendobj\n");

            offsets.add(os.count);
            os.ascii(imageObj + " 0 obj\n<< /Type /XObject /Subtype /Image /Width " + p.width
                    + " /Height " + p.height + " /ColorSpace /DeviceRGB /BitsPerComponent 8"
                    + " /Filter /DCTDecode /Length " + p.jpeg.length + " >>\nstream\n");
            os.write(p.jpeg);
            os.ascii("\nendstream\nendobj\n");
        }

        long xref = os.count;
        os.ascii("xref\n0 " + (offsets.size() + 1) + "\n0000000000 65535 f \n");
        for (long off : offsets) os.ascii(String.format(Locale.ROOT, "%010d 00000 n \n", off));
        os.ascii("trailer\n<< /Size " + (offsets.size() + 1) + " /Root 1 0 R /Info 3 0 R >>\nstartxref\n"
                + xref + "\n%%EOF\n");
        os.flush();
    }

    private String xmp(String title) {
        SimpleDateFormat iso = new SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss'Z'", Locale.ROOT);
        iso.setTimeZone(TimeZone.getTimeZone("UTC"));
        StringBuilder all = new StringBuilder();
        StringBuilder perPage = new StringBuilder();
        for (int i = 0; i < pages.size(); i++) {
            String t = pages.get(i).text;
            if (all.length() > 0) all.append("\n\n");
            all.append(t);
            perPage.append("     <rdf:li>").append(xml(t)).append("</rdf:li>\n");
        }
        return "<?xpacket begin=\"﻿\" id=\"W5M0MpCehiHzreSzNTczkc9d\"?>\n"
                + "<x:xmpmeta xmlns:x=\"adobe:ns:meta/\">\n"
                + " <rdf:RDF xmlns:rdf=\"http://www.w3.org/1999/02/22-rdf-syntax-ns#\">\n"
                + "  <rdf:Description rdf:about=\"\"\n"
                + "    xmlns:dc=\"http://purl.org/dc/elements/1.1/\"\n"
                + "    xmlns:xmp=\"http://ns.adobe.com/xap/1.0/\"\n"
                + "    xmlns:pdf=\"http://ns.adobe.com/pdf/1.3/\"\n"
                + "    xmlns:taxsoma=\"https://taxsoma.heissa.de/ns/scan/1.0/\">\n"
                + "   <dc:format>application/pdf</dc:format>\n"
                + "   <dc:title><rdf:Alt><rdf:li xml:lang=\"x-default\">" + xml(title) + "</rdf:li></rdf:Alt></dc:title>\n"
                + "   <dc:description><rdf:Alt><rdf:li xml:lang=\"x-default\">" + xml(all.toString())
                + "</rdf:li></rdf:Alt></dc:description>\n"
                + "   <xmp:CreateDate>" + iso.format(new Date()) + "</xmp:CreateDate>\n"
                + "   <xmp:CreatorTool>taxsoma Scanner</xmp:CreatorTool>\n"
                + "   <pdf:Producer>taxsoma Scanner</pdf:Producer>\n"
                + "   <taxsoma:ocrEngine>Tesseract (deu, tessdata_fast)</taxsoma:ocrEngine>\n"
                + "   <taxsoma:pages>\n    <rdf:Seq>\n" + perPage + "    </rdf:Seq>\n   </taxsoma:pages>\n"
                + "  </rdf:Description>\n"
                + " </rdf:RDF>\n"
                + "</x:xmpmeta>\n"
                + "<?xpacket end=\"w\"?>";
    }

    private static String xml(String s) {
        StringBuilder b = new StringBuilder(s.length());
        for (char c : s.toCharArray()) {
            switch (c) {
                case '&': b.append("&amp;"); break;
                case '<': b.append("&lt;"); break;
                case '>': b.append("&gt;"); break;
                case '"': b.append("&quot;"); break;
                default:
                    if (c >= 0x20 || c == '\n' || c == '\t') b.append(c);
            }
        }
        return b.toString();
    }

    /** PDF text string as UTF-16BE with BOM, hex encoded. */
    private static String pdfString(String s) {
        StringBuilder b = new StringBuilder("<FEFF");
        for (byte x : s.getBytes(StandardCharsets.UTF_16BE)) b.append(String.format("%02X", x & 0xff));
        return b.append('>').toString();
    }

    private static class CountingStream extends OutputStream {
        final OutputStream out;
        long count;

        CountingStream(OutputStream out) { this.out = out; }

        void ascii(String s) throws IOException { write(s.getBytes(StandardCharsets.ISO_8859_1)); }

        @Override public void write(int b) throws IOException { out.write(b); count++; }

        @Override public void write(byte[] b, int off, int len) throws IOException { out.write(b, off, len); count += len; }

        @Override public void flush() throws IOException { out.flush(); }
    }
}
