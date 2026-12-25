package fr.kevrps.campagnes;

import android.app.Activity;
import android.app.DownloadManager;
import android.app.NotificationManager;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.webkit.URLUtil;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;

import java.io.IOException;

/**
 * La page est embarquee dans l'appli : la chaine s'affiche partout, meme loin du Pi.
 * Elle est servie sous l'adresse du Pi (voir shouldInterceptRequest), donc ses
 * demandes de clips vont droit au Pi, sans ouvrir celui-ci aux autres sites.
 */
public class MainActivity extends Activity {
    static final String REGLAGES = "reglages", ADRESSE = "adresse";
    /** Tant que le Pi n'est pas connu : un nom qui n'existe pas, par construction. */
    static final String SANS_PI = "http://campagnes.invalid";
    private WebView vue;

    @Override
    protected void onCreate(Bundle etat) {
        super.onCreate(etat);
        getWindow().setStatusBarColor(Color.parseColor("#09090B"));
        getWindow().setNavigationBarColor(Color.parseColor("#0F0F12"));
        vue = new WebView(this);
        vue.setBackgroundColor(Color.parseColor("#09090B"));
        setContentView(vue);
        WebSettings r = vue.getSettings();
        r.setJavaScriptEnabled(true);
        r.setDomStorageEnabled(true);
        r.setAllowFileAccess(false);
        r.setAllowContentAccess(false);
        r.setUserAgentString(r.getUserAgentString() + " AppliCampagnes/1");
        vue.setWebViewClient(new Client());
        vue.setDownloadListener((url, agent, disposition, type, taille) -> enregistrer(url, disposition, type));
        ouvrir("");
        if (Build.VERSION.SDK_INT >= 33) {
            requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, 1);
        }
        Veille.programmer(this);
    }

    private String adresse() {
        return getSharedPreferences(REGLAGES, MODE_PRIVATE).getString(ADRESSE, SANS_PI);
    }

    private void ouvrir(String onglet) {
        vue.loadUrl(adresse() + "/" + onglet);
    }

    private void retenir(String a) {
        if (a.equals(adresse())) {              // meme adresse : la page est deja la bonne
            vue.evaluateJavascript("trouve()", null);
            return;
        }
        getSharedPreferences(REGLAGES, MODE_PRIVATE).edit().putString(ADRESSE, a).apply();
        ouvrir("#clips");
    }

    private void chercher(String saisie) {
        new Thread(() -> {
            String a = saisie == null ? Recherche.surLeWifi(this) : Recherche.insister(normaliser(saisie)) ? normaliser(saisie) : null;
            runOnUiThread(() -> {
                if (isDestroyed()) return;
                if (a != null) retenir(a);
                else vue.evaluateJavascript("introuvable()", null);
            });
        }).start();
    }

    /** « 192.168.0.20 » suffit : http et le port sont ajoutes. */
    static String normaliser(String saisie) {
        String s = saisie.trim();
        if (!s.startsWith("http://") && !s.startsWith("https://")) s = "http://" + s;
        Uri u = Uri.parse(s);
        if (u.getHost() == null || u.getHost().isEmpty()) return "";
        int port = u.getPort() > 0 ? u.getPort() : "https".equals(u.getScheme()) ? 443 : 8770;
        return u.getScheme() + "://" + u.getHost() + ":" + port;
    }

    private void enregistrer(String url, String disposition, String type) {
        if (!url.startsWith(adresse() + "/")) return;
        try {
            String nom = URLUtil.guessFileName(url, disposition, type);
            DownloadManager.Request d = new DownloadManager.Request(Uri.parse(url));
            d.setTitle(nom).setMimeType(type);
            d.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
            d.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, nom);
            getSystemService(DownloadManager.class).enqueue(d);
            Toast.makeText(this, "Enregistrement dans Téléchargements", Toast.LENGTH_LONG).show();
        } catch (RuntimeException e) {
            Toast.makeText(this, "Enregistrement impossible", Toast.LENGTH_LONG).show();
        }
    }

    @Override
    protected void onActivityResult(int demande, int resultat, Intent d) {
        super.onActivityResult(demande, resultat, d);
        if (demande == 2 && resultat == RESULT_OK) vue.evaluateJavascript("rejointe()", null);
    }

    @Override
    protected void onResume() {
        super.onResume();
        vue.onResume();
        getSystemService(NotificationManager.class).cancel(Veille.NOTIF);
    }

    @Override
    protected void onPause() {
        vue.onPause();
        super.onPause();
    }

    private class Client extends WebViewClient {
        @Override
        public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest q) {
            Uri u = q.getUrl();
            if ("campagnes".equals(u.getScheme()) && "rejoindre".equals(u.getHost())) {
                startActivityForResult(new Intent(MainActivity.this, Inscription.class).putExtra("id", u.getQueryParameter("id")), 2);
                return true;
            }
            if ("campagnes".equals(u.getScheme())) {
                chercher("adresse".equals(u.getHost()) ? String.valueOf(u.getQueryParameter("v")) : null);
                return true;
            }
            if (u.toString().startsWith(adresse() + "/")) return false;
            if ("https".equals(u.getScheme()) || "http".equals(u.getScheme())) {
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, u));
                } catch (ActivityNotFoundException e) {
                    Toast.makeText(MainActivity.this, "Aucun navigateur", Toast.LENGTH_SHORT).show();
                }
            }
            return true;
        }

        @Override
        public WebResourceResponse shouldInterceptRequest(WebView v, WebResourceRequest q) {
            Uri u = q.getUrl();
            if (!"/".equals(u.getPath()) || !u.toString().startsWith(adresse() + "/")) return null;
            try {
                return new WebResourceResponse("text/html", "utf-8", getAssets().open("index.html"));
            } catch (IOException e) {
                return null;
            }
        }
    }
}
