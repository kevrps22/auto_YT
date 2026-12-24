package fr.kevrps.campagnes;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.LinkAddress;
import android.net.LinkProperties;
import android.net.Network;
import android.net.NetworkCapabilities;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.Inet4Address;
import java.net.URL;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;

/** Trouve le Pi sur le Wi-Fi, seulement quand on touche le bouton : 254 adresses, un port. */
final class Recherche {
    private Recherche() {}

    /** Adresse donnee a la main : on insiste, le Wi-Fi du Pi met parfois 6 s a repondre. */
    static boolean insister(String adresse) {
        for (int i = 0; i < 3; i++) if (essayer(adresse, 8000)) return true;
        return false;
    }

    static boolean essayer(String adresse, int delai) {
        if (adresse.isEmpty()) return false;
        try {
            return lire(adresse + "/api/bonjour", delai).contains("clipper-campagnes");
        } catch (Exception e) {
            return false;
        }
    }

    /** Le corps de la reponse, ou une exception : le Pi est absent la plupart du temps. */
    static String lire(String url, int delai) throws Exception {
        HttpURLConnection h = (HttpURLConnection) new URL(url).openConnection();
        h.setConnectTimeout(delai);
        h.setReadTimeout(delai);
        h.setInstanceFollowRedirects(false);
        try {
            if (h.getResponseCode() != 200) throw new Exception("HTTP " + h.getResponseCode());
            ByteArrayOutputStream o = new ByteArrayOutputStream();
            try (InputStream in = h.getInputStream()) {
                byte[] b = new byte[4096];
                for (int n; (n = in.read(b)) > 0 && o.size() < 100000; ) o.write(b, 0, n);
            }
            return o.toString("UTF-8");
        } finally {
            h.disconnect();
        }
    }

    static String surLeWifi(Context c) {
        String base = reseau(c);
        if (base == null) return null;
        String a = parcourir(base, 2500);
        return a != null ? a : parcourir(base, 7000);       // second passage, plus patient
    }

    private static String parcourir(String base, int delai) {
        ExecutorService pool = Executors.newFixedThreadPool(48);
        try {
            List<Future<String>> essais = new ArrayList<>();
            for (int i = 1; i < 255; i++) {
                String a = "http://" + base + i + ":8770";
                essais.add(pool.submit(() -> essayer(a, delai) ? a : null));
            }
            for (Future<String> f : essais) {
                String a = f.get();
                if (a != null) return a;
            }
        } catch (Exception e) {
            return null;
        } finally {
            pool.shutdownNow();
        }
        return null;
    }

    /** « 192.168.0. » pour le Wi-Fi en cours, null sinon : on ne cherche jamais ailleurs. */
    private static String reseau(Context c) {
        ConnectivityManager cm = c.getSystemService(ConnectivityManager.class);
        for (Network n : cm.getAllNetworks()) {
            NetworkCapabilities k = cm.getNetworkCapabilities(n);
            LinkProperties l = cm.getLinkProperties(n);
            if (k == null || l == null || !k.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)
                    || k.hasTransport(NetworkCapabilities.TRANSPORT_VPN)) continue;
            for (LinkAddress a : l.getLinkAddresses()) {
                if (a.getAddress() instanceof Inet4Address && a.getAddress().isSiteLocalAddress()) {
                    String ip = a.getAddress().getHostAddress();
                    return ip.substring(0, ip.lastIndexOf('.') + 1);
                }
            }
        }
        return null;
    }
}
