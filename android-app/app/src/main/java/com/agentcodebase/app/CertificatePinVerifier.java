package com.agentcodebase.app;

import java.security.MessageDigest;
import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import java.util.Locale;

/** Pin verifier for the self-signed Agent Hub TLS certificate. */
public final class CertificatePinVerifier {
    private CertificatePinVerifier() {}

    /** Check the pinned leaf's validity window and then compare its SHA-256 digest. */
    public static void verify(X509Certificate[] chain, String fingerprint)
            throws CertificateException {
        if (chain == null || chain.length == 0 || chain[0] == null) {
            throw new CertificateException("server sent no certificate");
        }
        byte[] expectedPin = decodeFingerprint(fingerprint);
        X509Certificate leaf = chain[0];
        leaf.checkValidity();
        try {
            byte[] actualPin = MessageDigest.getInstance("SHA-256").digest(leaf.getEncoded());
            if (!MessageDigest.isEqual(expectedPin, actualPin)) {
                throw new CertificateException("server certificate fingerprint does not match");
            }
        } catch (CertificateException e) {
            throw e;
        } catch (Exception e) {
            throw new CertificateException("could not verify server certificate pin", e);
        }
    }

    private static byte[] decodeFingerprint(String fingerprint) throws CertificateException {
        if (fingerprint == null) {
            throw new CertificateException("server certificate fingerprint is missing");
        }
        String normalized = fingerprint.replace(":", "").replaceAll("\\s", "")
                .toLowerCase(Locale.ROOT);
        if (!normalized.matches("[0-9a-f]{64}")) {
            throw new CertificateException("server certificate fingerprint is invalid");
        }
        byte[] result = new byte[32];
        for (int i = 0; i < result.length; i++) {
            result[i] = (byte) Integer.parseInt(normalized.substring(i * 2, i * 2 + 2), 16);
        }
        return result;
    }
}
