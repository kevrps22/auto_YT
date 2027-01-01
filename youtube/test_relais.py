"""python youtube/test_relais.py   (campagne ou Thinkerview : rien ne sort)"""
import contextlib
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import soir as S
import entretiens as T
import pipeline as PL
import quotidien as Q


class Relais(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.partis = []
        for c in (mock.patch.multiple(S.C, MEDIA=t, OUT=t / "out", SRC=t / "src", OUT_HABILLE=t / "h"),
                  mock.patch.multiple(S, JOURNAL=t / "publies.json", LOG=t / "soir.log", attendre_reseau=lambda *_: True),
                  mock.patch.object(Q.E, "DOSSIER", t / "campagnes"), mock.patch.object(Q.F, "AUTO", t / "auto"),
                  mock.patch.object(Q.CT, "passer", lambda _: None), mock.patch.object(Q.CR, "connecte", lambda: True),
                  mock.patch.object(Q.time, "sleep"), mock.patch.object(S.C, "charger_env"), mock.patch.object(S.C, "publiable", lambda _: True),
                  mock.patch.object(T.P, "publier", lambda vid, n, **k: self.partis.append(f"{vid}_{n}") or "https://youtu.be/x"),
                  mock.patch.object(T, "deja_en_ligne", lambda _: False), mock.patch.dict(os.environ, {"CLIPPER_FORMAT": "brut"})):
            c.start()
            self.addCleanup(c.stop)
        for nom in ("dailymotion", "instagram", "facebook"):
            c = mock.patch.object(__import__(nom), "actif", lambda: False)
            c.start()
            self.addCleanup(c.stop)
        # soir.py, lance comme programme, et le module « soir » des autres sont le meme ici
        (t / "out").mkdir()
        (t / "out" / "abc_1.mp4").write_bytes(b"x")
        (t / "out" / "abc.json").write_text(json.dumps({"id": "abc", "titre": "Invite", "clips": [{"fichier": "abc_1.mp4", "titre": "Idee", "score": 80}]}))

    def lancer(self, *args):
        with mock.patch.object(sys, "argv", ["soir.py", *args]):
            S.main()

    def clip_de_campagne(self):
        d = Q.E.DOSSIER / "nba-france"
        d.mkdir(parents=True)
        (d / "a.mp4").write_bytes(b"x")
        Q.E.ecrire(d / "a.json", {"campagne": "nba-france", "source": "l", "genere": "", "clips": [
            {"fichier": "a.mp4", "titre": "Tir", "score": 90, "jeton": "aaa", "etat": "accepte", "legendes": {}}]})

    def envoyer(self, f, clip, session, campagne, posts):
        self.partis.append("campagne")
        posts["youtube"] = {"url": "u", "soumis": True}

    def test_qui_prend_le_creneau(self):
        self.clip_de_campagne()
        for pret, attendu in (((None, "la campagne n'accepte plus de clips"), ["abc_1"]), (("cmp_1", None), ["campagne"]),
                              (Q.requests.ConnectionError(), ["abc_1"])):
            self.partis.clear()
            effet = {"side_effect": pret} if isinstance(pret, Exception) else {"return_value": pret}
            with mock.patch.object(Q, "_pret", **effet), mock.patch.object(Q, "_envoyer", self.envoyer):
                self.lancer("--publier")
            self.assertEqual(self.partis, attendu)

    def test_sans_clip_de_campagne(self):
        self.lancer("--publier")
        self.assertEqual(self.partis, ["abc_1"])

    def test_deux_par_jour_au_plus(self):
        S.ecrire_journal({str(i): {"date": str(T.date.today())} for i in range(2)})
        self.lancer("--publier")
        self.assertEqual(self.partis, [])

    def test_sans_reseau_rien_ne_bascule(self):
        self.clip_de_campagne()
        with mock.patch.object(S, "attendre_reseau", lambda *_: False):
            self.lancer("--publier")
        self.assertEqual(self.partis, [])

    def test_la_reserve_se_fait_meme_si_les_campagnes_plantent(self):
        fait = []
        with mock.patch.object(Q, "approvisionner", side_effect=ValueError("x")), mock.patch.object(T, "approvisionner", fait.append):
            self.lancer("--approvisionner")
        self.assertEqual(fait, [False])

    def test_reserve(self):
        index = {"clips": [1, 2]}
        with mock.patch.object(T, "candidates", lambda: [{"id": "v", "titre": "t", "vues": 1}]), \
                mock.patch.object(T.shutil, "disk_usage", lambda _: mock.Mock(free=6e9)), \
                mock.patch.multiple(T.G, envoyer=mock.Mock(return_value="v"), suivre=lambda _: {"conclusion": "success"}, recuperer=lambda _: index):
            T.approvisionner()
            self.assertEqual(T.G.envoyer.call_count, 1)
            with mock.patch.object(S, "stock", lambda: [0] * 3):        # la reserve tient : rien a faire
                T.approvisionner()
            self.assertEqual(T.G.envoyer.call_count, 1)

    def test_place_deja_prise_par_le_telechargement_interrompu(self):
        S.C.SRC.mkdir()
        (S.C.SRC / "v.f137.mp4.part").write_bytes(b"x" * 1000)
        (S.C.SRC / "v.words.json").write_bytes(b"x" * 50)
        self.assertEqual(T.deja_recu("v"), 1000)
        for libre, attendu in ((5e9 - 1000, 1), (5e9 - 1001, 0)):
            with mock.patch.object(T, "candidates", lambda: [{"id": "v", "titre": "t", "vues": 1}]), \
                    mock.patch.object(T.shutil, "disk_usage", lambda _: mock.Mock(free=libre)), \
                    mock.patch.multiple(T.G, envoyer=mock.Mock(return_value="v"), suivre=lambda _: {"conclusion": "failure"}):
                T.approvisionner()
                self.assertEqual(T.G.envoyer.call_count, attendu)

    def test_journal_sans_retour_chariot(self):
        S.trace("ECHEC (\x1b[0;31mERROR:\x1b[0m \r[download] Got error)")
        self.assertRegex(S.LOG.read_text(), r"ECHEC \(\s*ERROR:\s+\[download\] Got error\)\n$")


class Coupures(unittest.TestCase):
    """Le Wi-Fi lache en plein transfert : on reprend, sans doublon."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)
        for m in (T.G.time, PL.time):
            c = mock.patch.object(m, "sleep")
            c.start()
            self.addCleanup(c.stop)

    def test_telechargement_repris(self):
        import yt_dlp
        video, recus = os.urandom(3_000_000), []

        class Serveur(BaseHTTPRequestHandler):
            def do_HEAD(self):
                self.do_GET()

            def do_GET(self):
                a = int((self.headers.get("Range") or "bytes=0-").split("=")[1].split("-")[0])
                self.send_response(206 if a else 200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(len(video) - a))
                if a:
                    self.send_header("Content-Range", f"bytes {a}-{len(video) - 1}/{len(video)}")
                self.end_headers()
                if self.command == "GET":
                    recus.append(a)
                    self.wfile.write(video[a:a + 100_000])      # puis la connexion tombe

            def log_message(self, *_):
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Serveur)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        vrai = yt_dlp.YoutubeDL
        with mock.patch.object(PL, "SRC", self.d), mock.patch.object(yt_dlp, "YoutubeDL", lambda o: vrai({**o, "format": "best", "logger": mock.Mock()})):
            dst, _ = PL.telecharger(f"http://127.0.0.1:{srv.server_port}/essai.mp4", lambda *_: None)
        self.assertEqual(dst.read_bytes(), video)
        self.assertGreater(len(recus), 21)                      # plus de coupures que les reprises de yt-dlp seul
        self.assertGreater(max(recus), 2_500_000)

    def test_session_neuve_apres_un_refus(self):
        import yt_dlp
        sessions = []

        class Faux:
            def __init__(self, _):
                sessions.append(self)
                self.refuse = len(sessions) < 4                 # la 1re lit la page, les deux suivantes sont refusees

            __enter__ = lambda s: s
            __exit__ = lambda *_: None
            extract_info = lambda s, *_, **k: {"id": "v", "requested_formats": [{"format_id": "399"}, {"format_id": "140"}]}

            def download(s, _):
                if s.refuse:
                    raise yt_dlp.utils.DownloadError("HTTP Error 403: Forbidden")
                self.assertEqual([f.name for f in self.d.glob("v.f*")], ["v.f399.mp4.part"])
                (self.d / "v.mp4").write_bytes(b"x")

        for n in ("v.f399.mp4.part", "v.f616.mp4.part", "w.f616.mp4.part"):
            (self.d / n).write_bytes(b"x")
        with mock.patch.object(PL, "SRC", self.d), mock.patch.object(yt_dlp, "YoutubeDL", Faux):
            PL.telecharger("u", lambda *_: None)
        self.assertEqual(len(sessions), 4)
        self.assertEqual(sorted(f.name for f in self.d.iterdir()), ["v.info.json", "v.mp4", "w.f616.mp4.part"])

    def test_video_refusee_sans_attendre(self):
        from yt_dlp.utils import DownloadError
        appels = mock.Mock(side_effect=DownloadError("Private video"))
        with self.assertRaises(DownloadError):
            PL._tenace(appels, "timed out")
        self.assertEqual(appels.call_count, 1)

    def test_un_seul_rendu_demande(self):
        demandes = []

        def api(methode, chemin, **_):
            if methode == "POST":
                demandes.append(chemin)
                raise T.requests.ReadTimeout()                  # la demande est passee, pas la reponse
            return mock.Mock(json=lambda: {"workflow_runs": [{"display_title": "Clipper v", "created_at": "9999"}]})

        with mock.patch.object(T.G, "_api", api):
            T.G.lancer("v")
        self.assertEqual(len(demandes), 1)

    def test_clips_repris_et_index_en_dernier(self):
        fichiers = {"v.json": b'{"clips": [1]}', "v_1.mp4": b"a" * 50, "v_2.mp4": b"b" * 50}
        actifs = [{"name": n, "url": n, "size": len(c)} for n, c in fichiers.items()]
        demandes, pannes = [], [1]

        @contextlib.contextmanager
        def get(url, **_):
            demandes.append(url)
            if url == "v_2.mp4" and pannes:
                pannes.pop()
                raise T.requests.ConnectionError()
            yield mock.Mock(iter_content=lambda _: [fichiers[url]])

        with mock.patch.object(T.G, "_api", lambda *a, **k: mock.Mock(status_code=200, json=lambda: {"assets": actifs})), \
                mock.patch.object(T.G, "_h", lambda e: {}), mock.patch.object(T.G.requests, "get", get):
            self.assertEqual(T.G.recuperer("v", self.d), {"clips": [1]})
        self.assertEqual(demandes, ["v_1.mp4", "v_2.mp4", "v_2.mp4", "v.json"])


if __name__ == "__main__":
    unittest.main()
