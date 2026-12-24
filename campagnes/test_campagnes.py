"""python campagnes/test_campagnes.py   (aucun reseau, aucune publication)"""
import copy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import choix as CH
import fiche as F
import montage as M
import source as S

NBA, BOX = F.charger("nba-france"), F.charger("boxabl")


def clip(**k):
    return {"titre": "Titre", "score": 80, "plans": [{"debut": 10, "fin": 35}], "textes": [], **k}


class Fiches(unittest.TestCase):
    def test_legendes_propres_a_chaque_campagne(self):
        yt, ig = F.legende(NBA, "youtube", "Titre"), F.legende(NBA, "instagram", "Titre")
        for x in ("#NBA", "#PrimeVideo", "#PrimeVideoSport", "Retrouvez la NBA sur Prime Video."):
            self.assertIn(x, yt)
            self.assertIn(x, ig)
        self.assertTrue(yt.startswith("#ad "))
        self.assertIn("@PrimeVideoSportFR", yt)
        self.assertIn("@primevideosportfr", ig)
        self.assertEqual(F.legende(BOX, "youtube", "Tiny house"), "#ad Tiny house\n@BOXABL")

    def test_arret(self):
        p = "$6,549.41 of $10,000.00 budget left. Status: Accepting clips."
        self.assertIsNone(F.raison_d_arret(NBA, F.lire_etat(p)))
        self.assertIn("budget", F.raison_d_arret(NBA, F.lire_etat(p.replace("6,549.41", "499.00"))))
        self.assertIn("plus de clips", F.raison_d_arret(NBA, F.lire_etat(p.replace("Accepting clips", "Paused"))))
        self.assertIn("illisible", F.raison_d_arret(NBA, F.lire_etat("autre page")))
        self.assertIn("incomplète", F.raison_d_arret(BOX, F.lire_etat(p)))

    def test_coupure_reseau_reessayee(self):
        page = type("R", (), {"ok": True, "text": "$900 of $1,000 budget left. Status: Accepting clips."})
        suite, vrai = [F.requests.ConnectionError(), page], F.requests.get

        def get(*a, **k):
            x = suite.pop(0) if suite else F.requests.ConnectionError()
            if isinstance(x, Exception):
                raise x
            return x
        F.requests.get = get
        try:
            self.assertEqual(F.etat_en_ligne(NBA, 0)["reste"], 900)
            self.assertFalse(F.etat_en_ligne(NBA, 0)["connu"])
        finally:
            F.requests.get = vrai

    def test_fiche_sans_mention_publicitaire_refusee(self):
        f = copy.deepcopy(NBA)
        f["divulgation"]["ecran"] = ""
        with self.assertRaises(F.FicheInvalide):
            F.verifier(f)

    def test_sources(self):
        self.assertTrue(F.source_autorisee(NBA, "https://www.clipro.tv/player?publishJobID=x"))
        for l in ("https://youtube.com/watch?v=x", "https://clipro.tv.pirate.com/x", "http://clipro.tv/x"):
            self.assertFalse(F.source_autorisee(NBA, l), l)


class Controle(unittest.TestCase):
    def rejet(self, f, c):
        bons, rejets = CH.controler(f, [c], 100)
        self.assertEqual(bons, [])
        return rejets[0]

    def test_rejets(self):
        self.assertIn("hors", self.rejet(NBA, clip(plans=[{"debut": 80, "fin": 110}])))
        self.assertIn("duree", self.rejet(NBA, clip(plans=[{"debut": 0, "fin": 5}])))
        self.assertIn("mal formee", self.rejet(NBA, {"titre": "x"}))
        self.assertIn("titre", self.rejet(NBA, clip(titre="")))

    def test_ordre_selon_la_fiche(self):
        c = clip(plans=[{"debut": 50, "fin": 65}, {"debut": 10, "fin": 25}])
        self.assertIn("ordre", self.rejet(NBA, c))
        self.assertEqual(len(CH.controler(BOX, [c], 100)[0]), 1)

    def test_texte_ne_deborde_pas_de_son_plan(self):
        c = clip(plans=[{"debut": 10, "fin": 25}, {"debut": 40, "fin": 50}],
                 textes=[{"debut": 22, "fin": 30, "texte": "A"}, {"debut": 30, "fin": 33, "texte": "hors plan"}])
        t = CH.controler(NBA, [c], 100)[0][0]["textes"]
        self.assertEqual([(x["texte"], x["fin"]) for x in t], [("A", 25)])

    def test_temps_fort_ramene_au_debut(self):
        c = clip(temps_fort=16, textes=[{"debut": 10, "fin": 12, "texte": "trop tot"},
                                        {"debut": 12, "fin": 15, "texte": "decale"},
                                        {"debut": 15, "fin": 17, "texte": "ok"}])
        g = CH.controler(NBA, [c], 100)[0][0]
        self.assertEqual(g["plans"], [(13, 35)])
        self.assertEqual([(t["texte"], t["debut"]) for t in g["textes"]], [("decale", 13), ("ok", 15)])
        deux = [{"debut": 10, "fin": 25}, {"debut": 40, "fin": 50}]
        self.assertIn("temps fort", self.rejet(NBA, clip(plans=deux, temps_fort=45)))

    def test_consigne_vient_de_la_fiche(self):
        self.assertIn("anglais", CH.consigne(BOX, "t", 60, 1))
        self.assertIn("Kanye", CH.consigne(BOX, "t", 60, 1))
        self.assertNotIn("Kanye", CH.consigne(NBA, "t", 60, 1))


class Montage(unittest.TestCase):
    def rendre(self, taille, son):
        with tempfile.TemporaryDirectory() as d:
            src, dst = Path(d) / "s.mp4", Path(d) / "c.mp4"
            cmd = ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=s={taille}:r=30:d=20"]
            if son:
                cmd += ["-f", "lavfi", "-i", "sine=f=300:d=20", "-c:a", "aac"]
            subprocess.run(cmd + ["-c:v", "libx264", "-preset", "ultrafast", str(src)], check=True)
            f = {**BOX, "duree": [5, 20]}
            c = CH.controler(f, [clip(plans=[{"debut": 10, "fin": 14}, {"debut": 2, "fin": 5}], textes=[
                {"debut": 10, "fin": 13, "texte": "A very long hook that must wrap nicely", "fort": True}])], 20)[0][0]
            M.monter(f, src, S.sonder(src), c, dst)
            i = S.sonder(dst)
            self.assertEqual((i["l"], i["h"], i["son"]), (1080, 1920, True))
            self.assertAlmostEqual(i["duree"], 7, delta=0.9)

    def test_source_large_avec_son(self):
        self.rendre("1280x720", True)

    def test_source_verticale_muette(self):
        self.rendre("608x1080", False)



class Coupures(unittest.TestCase):
    """Un serveur qui coupe au milieu, comme le Wi-Fi du Pi."""
    def essai(self, accepte_reprise=True, change=False, coupures=4, code=0, marque=True):
        import os, tempfile, threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from pathlib import Path
        from unittest import mock
        import source
        versions, vus = [os.urandom(3_000_000), os.urandom(3_000_000)], []

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                n = len(vus)
                vus.append(self.headers.get("Range"))
                if code:
                    self.send_error(code)
                    return
                v = 1 if change and n >= 2 else 0
                d, debut = versions[v], 0
                if accepte_reprise and vus[-1] and self.headers.get("If-Range") == (f'"{v}"' if marque else None):
                    debut = int(vus[-1][6:-1])
                self.send_response(206 if debut else 200)
                if debut:
                    self.send_header("Content-Range", f"bytes {debut}-{len(d) - 1}/{len(d)}")
                if marque:
                    self.send_header("ETag", f'"{v}"')
                self.send_header("Content-Length", str(len(d) - debut))
                self.end_headers()
                self.wfile.write(d[debut:debut + 600_000] if n < coupures else d[debut:])

            def log_message(self, *_):
                pass

        s = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        with tempfile.TemporaryDirectory() as t, mock.patch.object(source.time, "sleep", lambda _: None), \
                mock.patch.object(source.shutil, "disk_usage", lambda _: mock.Mock(free=9e9)):   # /tmp est petit sur le Pi
            dst = Path(t) / "v.mp4"
            try:
                source._direct(f"http://127.0.0.1:{s.server_port}/v.mp4", dst)
                return versions.index(dst.read_bytes()), vus
            finally:
                s.shutdown(), s.server_close()
                self.assertFalse(dst.with_suffix(".part").exists())

    def test_reprend_ou_il_en_etait(self):
        v, vus = self.essai()
        self.assertEqual((v, len(vus)), (0, 5))
        self.assertTrue(all(vus[1:]))
        self.assertEqual((lambda r: (r[0], len(r[1])))(self.essai(marque=False)), (0, 5))   # clipro n'a pas d'ETag

    def test_repart_de_zero_si_besoin(self):
        self.assertEqual(self.essai(accepte_reprise=False)[0], 0)
        self.assertEqual(self.essai(change=True)[0], 1)         # jamais un melange des deux fichiers

    def test_reprend_apres_un_redemarrage(self):
        """Le debut est deja sur le disque : seule la suite est demandee, si c'est bien le meme fichier."""
        import json, os, tempfile
        from pathlib import Path
        from unittest import mock
        import requests, source
        tout, url, vus, dits = os.urandom(1_000_000), "https://x.fr/v.mp4", [], []

        def get(u, headers, **_):
            vus.append(headers.get("Range"))
            debut = int(vus[-1][6:-1]) if vus[-1] else 0
            r = mock.MagicMock(status_code=206 if debut else 200)
            r.headers = {"Content-Length": str(len(tout) - debut), "Last-Modified": "hier",
                         "Content-Range": f"bytes {debut}-{len(tout) - 1}/{len(tout)}"}
            r.iter_content = lambda n: [tout[debut:]]
            r.__enter__.return_value = r
            return r

        with tempfile.TemporaryDirectory() as t, mock.patch.object(source.time, "sleep", lambda _: None), \
                mock.patch.object(source.shutil, "disk_usage", lambda _: mock.Mock(free=9e9)):
            dst = Path(t) / "v.mp4"
            part, note = dst.with_suffix(".part"), dst.with_suffix(".part.json")
            for lien, attendu in ((url + "?jeton=2", "bytes=400000-"), ("https://x.fr/autre.mp4", None)):
                part.write_bytes(tout[:400_000])
                note.write_text(json.dumps({"url": url, "marque": "hier", "attendu": len(tout)}))
                vus.clear()
                with mock.patch.object(source.requests, "get", get):
                    source._direct(lien, dst, dits.append)
                self.assertEqual((vus, dst.read_bytes() == tout), ([attendu], True))
                self.assertFalse(part.exists() or note.exists())
            self.assertEqual(dits, [100, 100])
            # reseau mort : ce qui est recu attend le prochain essai
            part.write_bytes(tout[:400_000])
            note.write_text(json.dumps({"url": url, "marque": "hier", "attendu": len(tout)}))
            with mock.patch.object(source.requests, "get", side_effect=requests.ConnectionError), \
                    self.assertRaises(requests.ConnectionError):
                source._direct(url, dst)
            self.assertEqual(part.stat().st_size, 400_000)

    def test_lien_mort_sans_insister(self):
        import requests
        with self.assertRaises(requests.HTTPError):
            self.essai(code=404)


if __name__ == "__main__":
    unittest.main()
