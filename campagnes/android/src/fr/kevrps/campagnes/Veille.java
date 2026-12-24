package fr.kevrps.campagnes;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;

import org.json.JSONArray;

import java.util.HashSet;
import java.util.Set;

/** Toutes les 15 minutes environ : y a-t-il un nouveau clip a valider ? */
public class Veille extends JobService {
    static final int NOTIF = 1;

    static void programmer(Context c) {
        JobScheduler js = c.getSystemService(JobScheduler.class);
        if (js.getPendingJob(1) != null) return;
        js.schedule(new JobInfo.Builder(1, new ComponentName(c, Veille.class))
                .setPeriodic(15 * 60 * 1000L)
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setPersisted(true).build());
    }

    @Override
    public boolean onStartJob(JobParameters p) {
        SharedPreferences r = getSharedPreferences(MainActivity.REGLAGES, MODE_PRIVATE);
        String adresse = r.getString(MainActivity.ADRESSE, "");
        if (adresse.isEmpty()) return false;
        new Thread(() -> {
            try {
                verifier(r, adresse);
            } catch (Exception e) {
                // hors de portee du Pi : on reessaiera au prochain passage
            }
            jobFinished(p, false);
        }).start();
        return true;
    }

    @Override
    public boolean onStopJob(JobParameters p) {
        return false;
    }

    private void verifier(SharedPreferences r, String adresse) throws Exception {
        JSONArray liste = new JSONArray(Recherche.lire(adresse + "/api/attente", 10000));
        Set<String> avant = r.getStringSet("vus", new HashSet<>()), vus = new HashSet<>();
        int nouveaux = 0;
        for (int i = 0; i < liste.length(); i++) {
            vus.add(liste.getString(i));
            if (!avant.contains(liste.getString(i))) nouveaux++;
        }
        r.edit().putStringSet("vus", vus).apply();
        if (nouveaux > 0) notifier(liste.length());
    }

    private void notifier(int n) {
        NotificationManager nm = getSystemService(NotificationManager.class);
        nm.createNotificationChannel(new NotificationChannel("clips", "Clips à valider", NotificationManager.IMPORTANCE_HIGH));
        PendingIntent ouvrir = PendingIntent.getActivity(this, 0, new Intent(this, MainActivity.class), PendingIntent.FLAG_IMMUTABLE);
        nm.notify(NOTIF, new Notification.Builder(this, "clips").setSmallIcon(R.drawable.ic_notif)
                .setContentTitle(n > 1 ? n + " clips à valider" : "Un clip à valider")
                .setContentText("Touche pour le regarder").setAutoCancel(true).setContentIntent(ouvrir).build());
    }
}
