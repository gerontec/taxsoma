package de.heissa.taxsoma.scanner;

import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.URL;
import java.security.MessageDigest;
import java.security.cert.X509Certificate;

import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLContext;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509TrustManager;

/**
 * POSTs a PDF to the paired taxsoma program: https://<ip>:<port>/scan with the pairing token.
 * The PC uses a self-made certificate, so trust is the SHA-256 fingerprint from the QR code
 * (pinning) instead of a CA; any other certificate is refused before the PDF leaves the phone.
 */
final class PcSender {
    private PcSender() {}

    static String send(String[] hosts, int port, String token, String fpHex, String name, byte[] pdf) throws Exception {
        SSLContext ctx = SSLContext.getInstance("TLS");
        ctx.init(null, new TrustManager[]{new Pinned(fpHex)}, null);
        Exception last = null;
        for (String host : hosts) {
            if (host.isEmpty()) continue;
            HttpsURLConnection c = null;
            try {
                // reachability first with a short timeout, the PC may have several addresses
                try (java.net.Socket probe = new java.net.Socket()) {
                    probe.connect(new InetSocketAddress(host, port), 3000);
                }
                c = (HttpsURLConnection) new URL("https://" + host + ":" + port + "/scan").openConnection();
                c.setSSLSocketFactory(ctx.getSocketFactory());
                c.setHostnameVerifier((h, s) -> true);  // identity = pinned certificate, not a name
                c.setConnectTimeout(4000);
                c.setReadTimeout(30000);
                c.setDoOutput(true);
                c.setFixedLengthStreamingMode(pdf.length);
                c.setRequestProperty("Content-Type", "application/pdf");
                c.setRequestProperty("X-Taxsoma-Token", token);
                c.setRequestProperty("X-Taxsoma-Name", name.replaceAll("[^\\p{L}\\p{N}._ -]+", "_"));
                try (OutputStream os = c.getOutputStream()) { os.write(pdf); }
                int code = c.getResponseCode();
                if (code == 200) return host;
                if (code == 403) throw new Exception("PC lehnt ab, bitte neu koppeln");
                InputStream err = c.getErrorStream();
                throw new Exception("PC antwortet " + code + (err != null ? ": " + new String(err.readAllBytes(), "UTF-8") : ""));
            } catch (Exception e) {
                last = e;
                if (String.valueOf(e.getMessage()).contains("neu koppeln")) throw e;
            } finally {
                if (c != null) c.disconnect();
            }
        }
        throw last != null ? last : new Exception("keine Adresse");
    }

    private static final class Pinned implements X509TrustManager {
        private final String fp;

        Pinned(String fpHex) { fp = fpHex.toLowerCase(java.util.Locale.ROOT); }

        @Override
        public void checkServerTrusted(X509Certificate[] chain, String authType) throws java.security.cert.CertificateException {
            try {
                byte[] d = MessageDigest.getInstance("SHA-256").digest(chain[0].getEncoded());
                StringBuilder sb = new StringBuilder();
                for (byte b : d) sb.append(String.format("%02x", b));
                if (!sb.toString().equals(fp)) throw new java.security.cert.CertificateException("falscher PC (Fingerabdruck)");
            } catch (java.security.cert.CertificateException e) {
                throw e;
            } catch (Exception e) {
                throw new java.security.cert.CertificateException(e);
            }
        }

        @Override
        public void checkClientTrusted(X509Certificate[] chain, String authType) throws java.security.cert.CertificateException {
            throw new java.security.cert.CertificateException("not a server");
        }

        @Override
        public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
    }
}
