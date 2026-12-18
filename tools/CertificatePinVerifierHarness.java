import com.agentcodebase.app.CertificatePinVerifier;

import java.io.FileInputStream;
import java.security.MessageDigest;
import java.security.cert.CertificateException;
import java.security.cert.CertificateExpiredException;
import java.security.cert.CertificateFactory;
import java.security.cert.CertificateNotYetValidException;
import java.security.cert.X509Certificate;

public final class CertificatePinVerifierHarness {
    private static X509Certificate readCertificate(String path) throws Exception {
        try (FileInputStream input = new FileInputStream(path)) {
            return (X509Certificate) CertificateFactory.getInstance("X.509")
                    .generateCertificate(input);
        }
    }

    private static String fingerprint(X509Certificate certificate) throws Exception {
        byte[] digest = MessageDigest.getInstance("SHA-256").digest(certificate.getEncoded());
        StringBuilder result = new StringBuilder(digest.length * 2);
        for (byte value : digest) result.append(String.format("%02x", value & 0xff));
        return result.toString();
    }

    private static void expectDateRejection(X509Certificate certificate, String pin,
                                            Class<? extends CertificateException> expected)
            throws Exception {
        try {
            CertificatePinVerifier.verify(new X509Certificate[]{certificate}, pin);
            throw new AssertionError("expected certificate validity rejection: " + expected.getSimpleName());
        } catch (CertificateExpiredException | CertificateNotYetValidException e) {
            if (!expected.isInstance(e)) {
                throw new AssertionError("expected " + expected.getSimpleName()
                        + " but got " + e.getClass().getSimpleName(), e);
            }
        }
    }

    public static void main(String[] args) throws Exception {
        if (args.length != 3) {
            throw new IllegalArgumentException("usage: CertificatePinVerifierHarness valid.der expired.der future.der");
        }
        X509Certificate valid = readCertificate(args[0]);
        X509Certificate expired = readCertificate(args[1]);
        X509Certificate future = readCertificate(args[2]);

        String validPin = fingerprint(valid);
        CertificatePinVerifier.verify(new X509Certificate[]{valid}, validPin);
        System.out.println("PASS: currently valid pinned certificate accepted");

        try {
            CertificatePinVerifier.verify(new X509Certificate[]{valid}, "00".repeat(32));
            throw new AssertionError("wrong certificate pin was accepted");
        } catch (CertificateException expected) {
            if (!expected.getMessage().contains("fingerprint does not match")) throw expected;
        }
        System.out.println("PASS: mismatched certificate pin rejected");

        expectDateRejection(expired, fingerprint(expired), CertificateExpiredException.class);
        System.out.println("PASS: expired certificate rejected despite matching pin");

        expectDateRejection(future, fingerprint(future), CertificateNotYetValidException.class);
        System.out.println("PASS: not-yet-valid certificate rejected despite matching pin");
    }
}
