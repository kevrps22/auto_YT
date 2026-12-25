package fr.kevrps.campagnes;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.ViewGroup;
import android.webkit.CookieManager;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

import org.json.JSONObject;
import org.json.JSONTokener;

import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;

/**
 * La page d'une campagne, ouverte dans l'appli. Tu te connectes et tu rejoins toi-meme ;
 * des que tu es inscrit, ses regles et ses liens partent au Pi. Le compte reste dans ce
 * navigateur : ni le code recu ni la connexion ne sont lus ou envoyes.
 */
public class Inscription extends Activity {
    static final String SITE = "https://contentrewards.com/c/campaigns/";
    /** Lit la page affichee, sans rien y toucher. Renvoie un texte JSON. */
    private static final String LIRE = "(()=>{const m=document.querySelector('main'),h=m&&m.querySelector('h1');"
            + "const anonyme=!!document.querySelector('a[href^=\"/login\"]');if(!h)return JSON.stringify({anonyme,inscrit:false,texte:''});"
            + "const b=[...m.querySelectorAll('button')].map(x=>x.innerText.trim());let t=m.innerText;"
            + "t=t.slice(Math.max(0,t.indexOf(h.innerText))).split(/\\n(?:Meilleurs clippeurs|Top clippers)/i)[0].trim();"
            + "const l=[...m.querySelectorAll('a[href]')].map(a=>[a.innerText.trim().slice(0,80),a.href])"
            + ".filter(x=>/^https:/.test(x[1])&&!/^https:\\/\\/([\\w-]+\\.)?contentrewards\\.com/.test(x[1]));"
            + "return JSON.stringify({anonyme,inscrit:b.some(x=>/^(soumettre|submit)\\b/i.test(x)),texte:t+'\\n\\n'+l.map(x=>x.join(' : ')).join('\\n')})})()";

    private final Handler main = new Handler(Looper.getMainLooper());
    private WebView vue;
    private TextView info;
    private String id, pi, precedent = "";
    private boolean envoi, fini;

    @Override
    protected void onCreate(Bundle etat) {
        super.onCreate(etat);
        id = String.valueOf(getIntent().getStringExtra("id"));
        pi = getSharedPreferences(MainActivity.REGLAGES, MODE_PRIVATE).getString(MainActivity.ADRESSE, "");
        if (!id.matches("[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}") || pi.isEmpty()) {
            finish();
            return;
        }
        getWindow().setStatusBarColor(Color.parseColor("#09090B"));
        getWindow().setNavigationBarColor(Color.parseColor("#09090B"));
        int m = Math.round(12 * getResources().getDisplayMetrics().density);
        LinearLayout tout = new LinearLayout(this), barre = new LinearLayout(this);
        tout.setOrientation(LinearLayout.VERTICAL);
        tout.setBackgroundColor(Color.parseColor("#09090B"));
        barre.setGravity(Gravity.CENTER_VERTICAL);
        barre.setPadding(m, m / 2, m / 2, m / 2);
        info = new TextView(this);
        info.setTextColor(Color.WHITE);
        info.setTextSize(15);
        info.setText("Ouverture de la campagne…");
        barre.addView(info, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1));
        barre.addView(bouton("Campagne", () -> vue.loadUrl(SITE + id)));
        barre.addView(bouton("Fermer", this::finish));
        vue = new WebView(this);
        WebSettings r = vue.getSettings();
        r.setJavaScriptEnabled(true);
        r.setDomStorageEnabled(true);
        r.setAllowFileAccess(false);
        r.setAllowContentAccess(false);
        CookieManager.getInstance().setAcceptThirdPartyCookies(vue, true);      // leur connexion passe par deux de leurs adresses
        vue.setWebViewClient(new Client());
        tout.addView(barre);
        tout.addView(vue, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1));
        setContentView(tout);
        vue.loadUrl(SITE + id);
        main.postDelayed(this::regarder, 2000);
    }

    private Button bouton(String nom, Runnable action) {
        Button b = new Button(this, null, android.R.attr.borderlessButtonStyle);
        b.setText(nom);
        b.setTextColor(Color.parseColor("#FF6B81"));
        b.setAllCaps(false);
        b.setOnClickListener(v -> action.run());
        return b;
    }

    private void regarder() {
        if (fini || isDestroyed()) return;
        String u = String.valueOf(vue.getUrl());
        if (envoi) {
            main.postDelayed(this::regarder, 2000);
        } else if (u.startsWith(SITE + id)) {
            vue.evaluateJavascript(LIRE, x -> {
                lu(x);
                main.postDelayed(this::regarder, 2000);
            });
        } else {
            info.setText(u.contains("/login") ? "Connecte-toi avec ton e-mail et le code reçu (« Google » ne marche pas ici)" : "Rejoins, puis touche « Campagne »");
            main.postDelayed(this::regarder, 2000);
        }
    }

    private void lu(String brut) {
        if (fini || envoi || isDestroyed()) return;
        try {
            JSONObject d = new JSONObject((String) new JSONTokener(brut).nextValue());
            String texte = d.getString("texte");
            if (!d.getBoolean("inscrit")) {
                info.setText(d.getBoolean("anonyme") ? "Connecte-toi, puis rejoins la campagne" : "Touche « Rejoindre la campagne »");
            } else if (texte.length() > 40 && texte.equals(precedent)) {      // deux fois pareil : la page a fini de charger
                envoyer(texte);
            } else {
                info.setText("Tu es inscrit, lecture des règles…");
            }
            precedent = texte;
        } catch (Exception e) {
            // page en cours de chargement : on relit dans deux secondes
        }
    }

    private void envoyer(String texte) {
        envoi = true;
        info.setText("Envoi des règles au Pi…");
        new Thread(() -> {
            boolean ok = false;
            for (int i = 0; i < 4 && !ok && !isDestroyed(); i++) ok = poster(texte);
            boolean recu = ok;
            runOnUiThread(() -> {
                if (isDestroyed()) return;
                envoi = false;
                if (recu) {
                    fini = true;
                    setResult(RESULT_OK);
                    finish();
                } else {
                    info.setText("Le Pi ne répond pas. Vérifie le Wi-Fi de la maison, je réessaie…");
                }
            });
        }).start();
    }

    private boolean poster(String texte) {
        HttpURLConnection h = null;
        try {
            byte[] corps = new JSONObject().put("page", id).put("texte", texte.substring(0, Math.min(texte.length(), 60000)))
                    .toString().getBytes("UTF-8");
            h = (HttpURLConnection) new URL(pi + "/api/rejointe").openConnection();
            h.setConnectTimeout(15000);
            h.setReadTimeout(20000);
            h.setRequestMethod("POST");
            h.setDoOutput(true);
            h.setRequestProperty("Content-Type", "application/json");
            try (OutputStream o = h.getOutputStream()) {
                o.write(corps);
            }
            return h.getResponseCode() == 200;
        } catch (Exception e) {
            return false;
        } finally {
            if (h != null) h.disconnect();
        }
    }

    @Override
    public void onBackPressed() {
        if (vue != null && vue.canGoBack()) vue.goBack();
        else super.onBackPressed();
    }

    @Override
    protected void onPause() {
        CookieManager.getInstance().flush();        // rester connecte la prochaine fois
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        main.removeCallbacksAndMessages(null);
        if (vue != null) vue.destroy();
        super.onDestroy();
    }

    private class Client extends WebViewClient {
        @Override
        public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest q) {
            Uri u = q.getUrl();
            String hote = String.valueOf(u.getHost());
            if (!q.isForMainFrame()) return false;
            if ("https".equals(u.getScheme()) && hote.matches("(.+\\.)?(contentrewards|whop)\\.com")) return false;
            if ("https".equals(u.getScheme())) {
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, u));
                } catch (ActivityNotFoundException e) {
                    info.setText("Aucun navigateur pour ouvrir ce lien");
                }
            }
            return true;
        }
    }
}
