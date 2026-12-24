# Campagnes Content Rewards

Une fiche par campagne dans `fiches/`. Le code ne connaît aucune campagne en
particulier : pour en ajouter une, copier une fiche existante et la remplir avec
le brief.

```bash
python campagnes/creer.py --liste
python campagnes/creer.py nba-france "<lien d'une vidéo fournie>"
python campagnes/test_campagnes.py
python campagnes/test_appli.py
python campagnes/test_quotidien.py
```

- **Rien n'est publié sans ton OK** dans l'appli. Les clips sortent dans `media/campagnes/`,
  à l'état `a_valider`.
- Le programme s'arrête si la campagne est fermée, si son état est illisible, ou si
  le budget passe sous `budget_min_restant`.
- Il refuse les vidéos qui ne viennent pas de `sources_autorisees`.
- La mention publicitaire, l'appel à l'action, les comptes et les hashtags viennent
  de la fiche et sont posés par le code, jamais par Gemini.
- `active: false` met une fiche en pause ; `note` dit pourquoi.

## Les posts quotidiens

`quotidien.py`, lancé par `youtube/soir.py` (mêmes horaires qu'avant) :

- **le matin**, s'il reste moins de 4 clips, il relit le brief de la campagne, prend le
  prochain match et fait créer deux clips. `videos` dans la fiche sert de réserve si le
  brief n'est pas lisible, `videos_exclues` liste celles à ne jamais reprendre ;
- **à 12 h et 19 h**, il publie le meilleur clip accepté sur les plateformes de la fiche
  (YouTube avec la case « promotion payée », Instagram), puis le soumet aussitôt.

Il ne publie pas si le post ne pouvait pas être soumis : pas connecté, campagne fermée,
budget sous la limite, trop de soumissions en attente.

Connexion à Content Rewards, une fois puis tous les 90 jours, **sur le Pi** :

```bash
.venv/bin/python campagnes/contentrewards.py --connexion
```

`contentrewards.json` ne doit servir que sur un seul appareil : ne pas le copier.

Pour Instagram, le clip passe par une release GitHub publique, effacée juste après.

## L'appli Android

- **Chaîne** : vues, abonnés, derniers Shorts et état du Pi, lus dans le `stats.json`
  public de GitHub. Marche de partout, sans compte ni code.
- **Clips** : coller un lien, regarder les clips, répondre **OK** ou **Refuser**.
  Les clips acceptés partent tout seuls. Sur le Wi-Fi de la maison.
- **Campagnes** : budget restant et état de chaque campagne.

Installer : ouvrir `http://<adresse du Pi>:8770` sur le téléphone et toucher
« Installer l'appli Android ». Ensuite l'appli trouve le Pi toute seule (« Chercher le Pi »).

Il n'y a pas de mot de passe : le serveur ne répond qu'au réseau local, et toute personne
sur ce Wi-Fi peut ouvrir la page.

**Ne pas ouvrir le port 8770 sur Internet** : il n'y a ni mot de passe ni
chiffrement. Pour les clips hors de la maison, passer par un VPN comme Tailscale.

Fabriquer l'APK (SDK Android 35 et JDK) : `bash campagnes/android/construire.sh`.
Garder `campagnes/android/cle.keystore`, hors de Git : sans cette clé, Android refuse
les mises à jour de l'appli.

## Sur le Pi

```bash
cd ~/auto_YT && git pull && bash campagnes/installer_pi.sh
```

Le script installe les bibliothèques, lance les tests, puis crée et démarre le service
`clipper-campagnes`. On peut le relancer après chaque mise à jour. `--montrer` affiche
le service sans rien installer. Le journal : `journalctl -u clipper-campagnes -n 50`.

Un montage prend environ 450 Mo de mémoire. Si elle manque, c'est lui qui est arrêté,
pas la publication du soir.

`Campagnes.apk` n'est pas dans Git : pour le proposer au téléchargement depuis le Pi,
le copier dans `campagnes/android/`.
