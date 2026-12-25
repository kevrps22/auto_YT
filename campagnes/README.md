# Campagnes Content Rewards

Une fiche par campagne. Le code ne connaît aucune campagne en particulier : les fiches
s'écrivent toutes seules (voir ci-dessous). Une fiche faite à la main dans `fiches/`
passe toujours devant.

```bash
python campagnes/creer.py --liste
python campagnes/creer.py nba-france "<lien d'une vidéo fournie>"
python campagnes/test_campagnes.py
python campagnes/test_appli.py
python campagnes/test_quotidien.py
python campagnes/test_decouverte.py
python campagnes/test_controle.py
```

- **Publier sans me demander** (réglage de l'appli, actif par défaut) : Gemini relit chaque clip fini
  (`controle.py`) et écarte ceux qui ont un vrai problème. Sans réponse de Gemini, le clip attend.
  Réglage coupé : rien n'est publié sans ton OK. Les clips sortent dans `media/campagnes/`.
- Le programme s'arrête si la campagne est fermée, si son état est illisible, ou si
  le budget passe sous `budget_min_restant`.
- Il refuse les vidéos qui ne viennent pas de `sources_autorisees`.
- La mention publicitaire, l'appel à l'action, les comptes et les hashtags viennent
  de la fiche et sont posés par le code, jamais par Gemini.
- `active: false` met une fiche en pause ; `note` dit pourquoi.

## Trouver des campagnes

`decouverte.py`, chaque matin et quand on ouvre l'onglet « Campagnes » :

1. **Proposer** : il lit la liste publique de Content Rewards (une centaine de campagnes),
   écarte celles sur candidature, sans YouTube ni Instagram, presque vides, ou sur un sujet
   trop encadré en France (jeux d'argent, crypto, placements, minceur, adulte). Gemini juge
   le reste, puis la page de chaque candidate est contrôlée : tarif réel **pour des vues de
   France**, minimum de vues (5 000 au plus), budget restant par plateforme.
2. **Rejoindre** : dans l'appli Android, qui ouvre la page de la campagne. Tu te connectes une fois
   (code reçu par e-mail) et tu rejoins toi-même ; l'appli envoie alors les règles et les liens au Pi.
3. **Préparer** : il repère la campagne rejointe, lit son brief (et les Google Docs et pages Notion
   publics joints, relus chaque matin : `documents.py`), et écrit sa fiche dans `media/fiches_auto/`. Liens, comptes et hashtags doivent
   figurer mot pour mot dans le brief, sinon ils sont ignorés. Une campagne impossible
   (voix off, public américain…) est mise de côté, et l'appli dit pourquoi.
4. **Coller les règles à la main** reste possible si l'appli n'a pas pu les lire
   (`media/fiches_auto/<id>.txt`).

Chaînes, playlists et dossiers du brief sont dépliés (15 vidéos récentes). D'une vidéo de
plus de 40 minutes, il ne prend que la demi-heure la plus revue.

```bash
python campagnes/decouverte.py            # les propositions du moment
python campagnes/decouverte.py --fiches   # relit les briefs des campagnes rejointes
```

## Les posts quotidiens

`quotidien.py`, lancé par `youtube/soir.py` (mêmes horaires qu'avant) :

- **le matin**, s'il reste moins de 4 clips, il prend la prochaine vidéo de chaque campagne à
  tour de rôle et fait créer deux clips. Pour une fiche faite à la main, `videos` dans la fiche sert de réserve si le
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
- **Gains** (en haut de « Chaîne ») : semaine, mois, total, à retirer. Lus sur le Pi avec ton
  compte Content Rewards (`gains.py`), jamais envoyés sur GitHub.
- **Clips** : coller un lien, regarder les clips, en retirer un avant son départ.
  Les clips acceptés partent tout seuls. Sur le Wi-Fi de la maison.
- **Campagnes** : budget et règles des campagnes rejointes, et celles à rejoindre.

Installer : ouvrir `http://<adresse du Pi>:8770` sur le téléphone et toucher
« Installer l'appli Android ». Ensuite l'appli trouve le Pi toute seule (« Chercher le Pi »).

Il n'y a pas de mot de passe : le serveur ne répond qu'au réseau local, et toute personne
sur ce Wi-Fi peut ouvrir la page, gains compris.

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
