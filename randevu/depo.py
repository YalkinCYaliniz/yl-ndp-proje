import json
import os
import sqlite3
from abc import ABC, abstractmethod
from contextlib import closing
from datetime import datetime, time

from randevu.guvenlik import Sifre
from randevu.kullanici import (Hasta, Misafir, Doktor, Yonetici, HastaneYoneticisi,
                               KlinikYoneticisi, Asistan, Hemsire, Teknisyen)
from randevu.kurum import Hastane, Klinik, Muayene, Radyoloji, Laboratuvar
from randevu.randevu import Randevu, RandevuDurumu
from randevu.recete import Recete
from randevu.uygulama import Uygulama, VARSAYILAN_SIFRE


class DepoTabani(ABC):
    """Uygulama verisini kaydetme ve geri yükleme işinin ortak iskeleti.

    Nesneleri sözlüğe çevirme ve sözlükten nesne kurma bu sınıfta bir kez yazılıdır.
    Alt sınıflar sadece verinin NEREYE yazılıp NEREDEN okunacağını belirler
    (şablon yöntem): JsonDepo bir dosyaya, SqliteDepo bir veritabanına.
    """

    @abstractmethod
    def var_mi(self) -> bool:
        """Kayıtlı veri var mı?"""

    @abstractmethod
    def _yaz(self, veri: dict) -> None:
        """Hazırlanan sözlüğü saklama yerine yazar."""

    @abstractmethod
    def _oku(self) -> dict:
        """Saklama yerinden sözlüğü okur."""

    # ---------------- KAYDET ----------------
    def kaydet(self, uyg: Uygulama) -> None:
        self._yaz(self._veri_olustur(uyg))

    def _veri_olustur(self, uyg: Uygulama) -> dict:
        return {
            "kurum": uyg.kurum.ad,
            "kullanicilar": [k.sozluge() for k in uyg.kullanicilar],
            "hastaneler": [self._hastane_sozluge(h) for h in uyg.kurum.hastaneler],
            "randevular": [self._randevu_sozluge(r) for r in uyg.sistem.randevular],
            "gorevler": uyg.gorevler,
        }

    def _hastane_sozluge(self, h) -> dict:
        return {
            "ad": h.ad, "acilis": h.acilis.isoformat(), "kapanis": h.kapanis.isoformat(),
            "klinikler": [{
                "ad": k.ad,
                "hizmetler": [s.sozluge() for s in k.hizmetler],   # çok biçimlilik
                "doktorlar": [d.tc_no for d in k.doktorlar],
                "personel": [p.tc_no for p in k.personeller],
                # sadece hizmet seçimi yapmış doktorlar: {tc: [hizmet adları]}
                "doktor_hizmetleri": {
                    d.tc_no: [s.ad for s in d.ozel_hizmetler(k)]
                    for d in k.doktorlar if d.ozel_hizmetler(k) is not None},
            } for k in h.klinikler],
        }

    def _randevu_sozluge(self, r) -> dict:
        return {
            "id": r.id,
            "hasta": r.hasta.tc_no, "hastane": r.hastane.ad, "klinik": r.klinik.ad,
            "doktor": r.doktor.tc_no, "hizmet": r.hizmet.ad,
            "baslangic": r.baslangic.isoformat(), "durum": r.durum.name,
            "odenen_tutar": r.odenen_tutar,
            "recete": r.recete.sozluge() if r.recete else None,
            "kabul_zamani": r.kabul_zamani.isoformat() if r.kabul_zamani else None,
            "kabul_eden": r.kabul_eden.tc_no if hasattr(r.kabul_eden, "tc_no") else (str(r.kabul_eden) if r.kabul_eden else None),
            "gelmedi": r.gelmedi_mi,
        }

    # ---------------- YÜKLE ----------------
    def yukle(self) -> Uygulama:
        return self._uygulama_kur(self._oku())

    def _uygulama_kur(self, veri: dict) -> Uygulama:
        uyg = Uygulama()
        uyg.kurum.ad = veri["kurum"]
        varsayilan = Sifre.olustur(VARSAYILAN_SIFRE)     # eski kayıtlarda şifre yoksa
        for k in veri["kullanicilar"]:
            kisi = self._kullanici_olustur(k)
            self._kimlik_yukle(kisi, k, varsayilan)
            uyg.kullanici_ekle(kisi)
        kisiler = {k.tc_no: k for k in uyg.kullanicilar}

        for h in veri["hastaneler"]:
            hastane = Hastane(h["ad"], time.fromisoformat(h["acilis"]), time.fromisoformat(h["kapanis"]))
            uyg.kurum.hastane_ekle(hastane)
            for k in h["klinikler"]:
                klinik = Klinik(k["ad"])
                hastane.klinik_ekle(klinik)
                for s in k["hizmetler"]:
                    klinik.hizmet_ekle(self._hizmet_olustur(s))
                for tc in k["doktorlar"]:
                    klinik.doktor_yukle(kisiler[tc])
                for tc in k.get("personel", []):
                    klinik.personel_ekle(kisiler[tc])
                for tc, adlar in k.get("doktor_hizmetleri", {}).items():
                    kisiler[tc].hizmet_tanimla(
                        klinik, [s for s in klinik.hizmetler if s.ad in adlar])

        # Asistan-doktor ve hastane/klinik yöneticisi bağlantıları kurulduktan sonra atanır
        for k in veri["kullanicilar"]:
            if k["tur"] == "Asistan" and k.get("doktor"):
                kisiler[k["tc_no"]].doktora_bagla(kisiler[k["doktor"]])
            elif k["tur"] == "HastaneYoneticisi" and k.get("hastane"):
                kisiler[k["tc_no"]].hastane_ata(uyg.kurum.hastane_bul(k["hastane"]))
            elif k["tur"] == "KlinikYoneticisi" and k.get("hastane") and k.get("klinik"):
                hastane = uyg.kurum.hastane_bul(k["hastane"])
                kisiler[k["tc_no"]].klinik_ata(hastane, hastane.klinik_bul(k["klinik"]))

        # Doktorların müsaitliklerindeki hastane adlarını kurumdaki gerçek Hastane nesnelerine bağla
        for k in uyg.kullanicilar:
            if isinstance(k, Doktor):
                k.hastane_referanslarini_bagla(uyg.kurum)

        for r in veri["randevular"]:
            hastane = uyg.kurum.hastane_bul(r["hastane"])
            if not hastane:
                continue
            klinik = hastane.klinik_bul(r["klinik"])
            if not klinik:
                continue
            hizmetler = [s for s in klinik.hizmetler if s.ad == r["hizmet"]]
            if not hizmetler:
                continue
            hizmet = hizmetler[0]
            kabul_zamani = datetime.fromisoformat(r["kabul_zamani"]) if r.get("kabul_zamani") else None
            kabul_eden = kisiler.get(r.get("kabul_eden")) if r.get("kabul_eden") else None
            gelmedi = bool(r.get("gelmedi", False))
            uyg.sistem.randevu_yukle(Randevu(
                kisiler[r["hasta"]], hastane, klinik, kisiler[r["doktor"]], hizmet,
                datetime.fromisoformat(r["baslangic"]),
                RandevuDurumu[r["durum"]], r["odenen_tutar"],
                Recete.sozlukten(r["recete"]) if r.get("recete") else None,
                kabul_zamani=kabul_zamani, kabul_eden=kabul_eden, gelmedi=gelmedi,
                id=r.get("id")))

        if "gorevler" in veri and isinstance(veri["gorevler"], dict):
            for tur, liste in veri["gorevler"].items():
                if tur in uyg.gorevler:
                    for g in liste:
                        if not any(mevcut.lower() == g.lower() for mevcut in uyg.gorevler[tur]):
                            uyg.gorevler[tur].append(g)

        return uyg

    def _kimlik_yukle(self, kisi, k: dict, varsayilan) -> None:
        """Kullanıcı adı, e-posta ve şifreyi geri yükler."""
        if k.get("kullanici_adi"):
            kisi.kullanici_adi = k["kullanici_adi"]
        if k.get("eposta"):
            kisi.eposta = k["eposta"]
        if k.get("sifre"):
            kisi.sifre_belirle(Sifre.sozlukten(k["sifre"]))
        elif kisi.kayitli_mi:
            kisi.sifre_belirle(varsayilan)
        if k.get("ceza_bitis") and hasattr(kisi, "ceza_bitis_yukle"):
            kisi.ceza_bitis_yukle(datetime.fromisoformat(k["ceza_bitis"]))

    def _kullanici_olustur(self, k: dict):
        tur = k["tur"]
        if tur == "Misafir":
            return Misafir(k["ad"], k["soyad"], k["tc_no"])
        if tur == "Hasta":
            return Hasta(k["ad"], k["soyad"], k["tc_no"])
        if tur == "Yonetici":
            return Yonetici(k["ad"], k["soyad"], k["tc_no"])
        if tur == "HastaneYoneticisi":
            return HastaneYoneticisi(k["ad"], k["soyad"], k["tc_no"])
        if tur == "KlinikYoneticisi":
            return KlinikYoneticisi(k["ad"], k["soyad"], k["tc_no"])
        if tur == "Asistan":
            return Asistan(k["ad"], k["soyad"], k["tc_no"], k["uzmanlik"])
        if tur == "Teknisyen":
            return Teknisyen(k["ad"], k["soyad"], k["tc_no"], k["uzmanlik"], k["cihaz"])
        if tur == "Hemsire":
            return Hemsire(k["ad"], k["soyad"], k["tc_no"], k["uzmanlik"])
        doktor = Doktor(k["ad"], k["soyad"], k["tc_no"], k["uzmanlik"])
        for m in k.get("musaitlik", []):
            b = datetime.fromisoformat(m[0])
            s = datetime.fromisoformat(m[1])
            h = m[2] if len(m) >= 3 else None
            doktor.musaitlik_yukle(b, s, h)
        return doktor

    def _hizmet_olustur(self, s: dict):
        if s["tur"] == "Radyoloji":
            return Radyoloji(s["ad"], s["sure_dk"], s["taban_ucret"], s["cihaz_ucreti"])
        if s["tur"] == "Laboratuvar":
            return Laboratuvar(s["ad"], s["sure_dk"], s["taban_ucret"], s["tahlil_sayisi"])
        return Muayene(s["ad"], s["sure_dk"], s["taban_ucret"])


class JsonDepo(DepoTabani):
    """Uygulama verisini bir JSON dosyasına yazar ve oradan geri okur."""

    def __init__(self, dosya: str):
        self._dosya = dosya

    def var_mi(self) -> bool:
        return os.path.exists(self._dosya)

    def _yaz(self, veri: dict) -> None:
        with open(self._dosya, "w", encoding="utf-8") as f:
            json.dump(veri, f, ensure_ascii=False, indent=2)

    def _oku(self) -> dict:
        with open(self._dosya, encoding="utf-8") as f:
            return json.load(f)


# Eski ad: önceden tek depo JSON idi
Depo = JsonDepo


class SqliteDepo(DepoTabani):
    """Uygulama verisini bir SQLite veritabanına yazar ve oradan geri okur.

    Her işlemden sonra tüm durum tek bir işlemde (transaction) yeniden yazılır; yazma sırasında
    hata olursa veritabanı eski hâliyle kalır. İlişkiler ortak anahtarlarla kurulur
    (kullanıcılar için tc_no, hastane için ad, klinik için id).
    """

    ADLAR = ("randevu_ilac", "randevular", "doktor_hizmet", "musaitlik", "klinik_doktor", "klinik_personel",
             "hizmetler", "klinikler", "hastaneler", "kullanicilar", "gorevler", "meta")

    SEMA = """
    CREATE TABLE IF NOT EXISTS meta (
        anahtar TEXT PRIMARY KEY, deger TEXT);
    CREATE TABLE IF NOT EXISTS kullanicilar (
        sira INTEGER NOT NULL, tc_no TEXT PRIMARY KEY, tur TEXT NOT NULL,
        ad TEXT NOT NULL, soyad TEXT NOT NULL, kullanici_adi TEXT, eposta TEXT,
        sifre_tuz TEXT, sifre_ozet TEXT, ceza_bitis TEXT,
        uzmanlik TEXT, cihaz TEXT, doktor_tc TEXT, hastane_ad TEXT, klinik_ad TEXT);
    CREATE TABLE IF NOT EXISTS hastaneler (
        sira INTEGER NOT NULL, ad TEXT PRIMARY KEY, acilis TEXT NOT NULL, kapanis TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS klinikler (
        id INTEGER PRIMARY KEY AUTOINCREMENT, hastane_ad TEXT NOT NULL, sira INTEGER NOT NULL,
        ad TEXT NOT NULL, UNIQUE (hastane_ad, ad));
    CREATE TABLE IF NOT EXISTS hizmetler (
        id INTEGER PRIMARY KEY AUTOINCREMENT, klinik_id INTEGER NOT NULL, sira INTEGER NOT NULL,
        tur TEXT NOT NULL, ad TEXT NOT NULL, sure_dk INTEGER NOT NULL, taban_ucret REAL NOT NULL,
        cihaz_ucreti REAL, tahlil_sayisi INTEGER);
    CREATE TABLE IF NOT EXISTS klinik_doktor (
        klinik_id INTEGER NOT NULL, sira INTEGER NOT NULL, tc_no TEXT NOT NULL, PRIMARY KEY (klinik_id, tc_no));
    CREATE TABLE IF NOT EXISTS klinik_personel (
        klinik_id INTEGER NOT NULL, sira INTEGER NOT NULL, tc_no TEXT NOT NULL, PRIMARY KEY (klinik_id, tc_no));
    CREATE TABLE IF NOT EXISTS doktor_hizmet (
        klinik_id INTEGER NOT NULL, tc_no TEXT NOT NULL, sira INTEGER NOT NULL, hizmet_ad TEXT NOT NULL,
        PRIMARY KEY (klinik_id, tc_no, hizmet_ad));
    CREATE TABLE IF NOT EXISTS musaitlik (
        id INTEGER PRIMARY KEY AUTOINCREMENT, tc_no TEXT NOT NULL, sira INTEGER NOT NULL,
        baslangic TEXT NOT NULL, bitis TEXT NOT NULL, hastane_ad TEXT);
    CREATE TABLE IF NOT EXISTS randevular (
        sira INTEGER NOT NULL, id TEXT PRIMARY KEY, hasta_tc TEXT NOT NULL, hastane_ad TEXT NOT NULL,
        klinik_ad TEXT NOT NULL, doktor_tc TEXT NOT NULL, hizmet_ad TEXT NOT NULL, baslangic TEXT NOT NULL,
        durum TEXT NOT NULL, odenen_tutar REAL, recete_not TEXT, recete_tarih TEXT,
        kabul_zamani TEXT, kabul_eden TEXT, gelmedi INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS randevu_ilac (
        randevu_id TEXT NOT NULL, sira INTEGER NOT NULL, ilac TEXT NOT NULL, PRIMARY KEY (randevu_id, sira));
    CREATE TABLE IF NOT EXISTS gorevler (
        tur TEXT NOT NULL, sira INTEGER NOT NULL, ad TEXT NOT NULL, PRIMARY KEY (tur, ad));
    """

    def __init__(self, dosya: str):
        self._dosya = dosya

    def var_mi(self) -> bool:
        if not os.path.exists(self._dosya):
            return False
        try:
            with closing(sqlite3.connect(self._dosya)) as b:
                return b.execute("SELECT 1 FROM meta WHERE anahtar = 'kurum'").fetchone() is not None
        except sqlite3.Error:
            return False

    # ---------------- YAZ ----------------
    def _yaz(self, veri: dict) -> None:
        with closing(sqlite3.connect(self._dosya)) as b:
            b.executescript(self.SEMA)
            with b:                                  # tek işlem: hata olursa hiçbir şey değişmez
                for tablo in self.ADLAR:
                    b.execute(f"DELETE FROM {tablo}")
                b.execute("INSERT INTO meta VALUES ('kurum', ?)", (veri["kurum"],))
                self._kullanicilari_yaz(b, veri["kullanicilar"])
                self._hastaneleri_yaz(b, veri["hastaneler"])
                self._randevulari_yaz(b, veri["randevular"])
                for tur, liste in veri["gorevler"].items():
                    for sira, ad in enumerate(liste):
                        b.execute("INSERT INTO gorevler VALUES (?, ?, ?)", (tur, sira, ad))

    def _kullanicilari_yaz(self, b, kullanicilar: list) -> None:
        for sira, k in enumerate(kullanicilar):
            sifre = k.get("sifre") or {}
            b.execute("INSERT INTO kullanicilar VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                sira, k["tc_no"], k["tur"], k["ad"], k["soyad"], k.get("kullanici_adi"), k.get("eposta"),
                sifre.get("tuz"), sifre.get("ozet"), k.get("ceza_bitis"),
                k.get("uzmanlik"), k.get("cihaz"), k.get("doktor"), k.get("hastane"), k.get("klinik")))
            for ms, m in enumerate(k.get("musaitlik", [])):
                b.execute("INSERT INTO musaitlik (tc_no, sira, baslangic, bitis, hastane_ad) VALUES (?,?,?,?,?)",
                          (k["tc_no"], ms, m[0], m[1], m[2] if len(m) > 2 else None))

    def _hastaneleri_yaz(self, b, hastaneler: list) -> None:
        for hs, h in enumerate(hastaneler):
            b.execute("INSERT INTO hastaneler VALUES (?,?,?,?)", (hs, h["ad"], h["acilis"], h["kapanis"]))
            for ks, k in enumerate(h["klinikler"]):
                kid = b.execute("INSERT INTO klinikler (hastane_ad, sira, ad) VALUES (?,?,?)",
                                (h["ad"], ks, k["ad"])).lastrowid
                for sira, s in enumerate(k["hizmetler"]):
                    b.execute("INSERT INTO hizmetler (klinik_id, sira, tur, ad, sure_dk, taban_ucret,"
                              " cihaz_ucreti, tahlil_sayisi) VALUES (?,?,?,?,?,?,?,?)",
                              (kid, sira, s["tur"], s["ad"], s["sure_dk"], s["taban_ucret"],
                               s.get("cihaz_ucreti"), s.get("tahlil_sayisi")))
                for sira, tc in enumerate(k["doktorlar"]):
                    b.execute("INSERT INTO klinik_doktor VALUES (?,?,?)", (kid, sira, tc))
                for sira, tc in enumerate(k.get("personel", [])):
                    b.execute("INSERT INTO klinik_personel VALUES (?,?,?)", (kid, sira, tc))
                for tc, adlar in k.get("doktor_hizmetleri", {}).items():
                    for sira, ad in enumerate(adlar):
                        b.execute("INSERT INTO doktor_hizmet VALUES (?,?,?,?)", (kid, tc, sira, ad))

    def _randevulari_yaz(self, b, randevular: list) -> None:
        for sira, r in enumerate(randevular):
            recete = r.get("recete")
            b.execute("INSERT INTO randevular VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                sira, r["id"], r["hasta"], r["hastane"], r["klinik"], r["doktor"], r["hizmet"],
                r["baslangic"], r["durum"], r["odenen_tutar"],
                recete["doktor_notu"] if recete else None, recete["tarih"] if recete else None,
                r.get("kabul_zamani"), r.get("kabul_eden"), 1 if r.get("gelmedi") else 0))
            for isira, ilac in enumerate(recete["ilaclar"] if recete else []):
                b.execute("INSERT INTO randevu_ilac VALUES (?,?,?)", (r["id"], isira, ilac))

    # ---------------- OKU ----------------
    def _oku(self) -> dict:
        with closing(sqlite3.connect(self._dosya)) as b:
            b.row_factory = sqlite3.Row
            kurum = b.execute("SELECT deger FROM meta WHERE anahtar = 'kurum'").fetchone()["deger"]
            return {
                "kurum": kurum,
                "kullanicilar": self._kullanicilari_oku(b),
                "hastaneler": self._hastaneleri_oku(b),
                "randevular": self._randevulari_oku(b),
                "gorevler": self._gorevleri_oku(b),
            }

    def _kullanicilari_oku(self, b) -> list:
        musaitlik = {}
        for m in b.execute("SELECT * FROM musaitlik ORDER BY tc_no, sira"):
            musaitlik.setdefault(m["tc_no"], []).append([m["baslangic"], m["bitis"], m["hastane_ad"]])
        sonuc = []
        for r in b.execute("SELECT * FROM kullanicilar ORDER BY sira"):
            tur = r["tur"]
            k = {"tur": tur, "ad": r["ad"], "soyad": r["soyad"], "tc_no": r["tc_no"],
                 "kullanici_adi": r["kullanici_adi"], "eposta": r["eposta"],
                 "sifre": {"tuz": r["sifre_tuz"], "ozet": r["sifre_ozet"]} if r["sifre_tuz"] else None}
            if tur in ("Hasta", "Misafir"):
                k["ceza_bitis"] = r["ceza_bitis"]
            if tur in ("Doktor", "Asistan", "Hemsire", "Teknisyen"):
                k["uzmanlik"] = r["uzmanlik"]
            if tur == "Doktor":
                k["musaitlik"] = musaitlik.get(r["tc_no"], [])
            if tur == "Asistan":
                k["doktor"] = r["doktor_tc"]
            if tur == "Teknisyen":
                k["cihaz"] = r["cihaz"]
            if tur in ("HastaneYoneticisi", "KlinikYoneticisi"):
                k["hastane"] = r["hastane_ad"]
            if tur == "KlinikYoneticisi":
                k["klinik"] = r["klinik_ad"]
            sonuc.append(k)
        return sonuc

    def _hastaneleri_oku(self, b) -> list:
        hastaneler = []
        for h in b.execute("SELECT * FROM hastaneler ORDER BY sira"):
            klinikler = []
            for k in b.execute("SELECT * FROM klinikler WHERE hastane_ad = ? ORDER BY sira", (h["ad"],)):
                kid = k["id"]
                hizmetler = []
                for s in b.execute("SELECT * FROM hizmetler WHERE klinik_id = ? ORDER BY sira", (kid,)):
                    hizmet = {"tur": s["tur"], "ad": s["ad"], "sure_dk": s["sure_dk"], "taban_ucret": s["taban_ucret"]}
                    if s["tur"] == "Radyoloji":
                        hizmet["cihaz_ucreti"] = s["cihaz_ucreti"]
                    if s["tur"] == "Laboratuvar":
                        hizmet["tahlil_sayisi"] = s["tahlil_sayisi"]
                    hizmetler.append(hizmet)
                secimler = {}
                for d in b.execute("SELECT * FROM doktor_hizmet WHERE klinik_id = ? ORDER BY tc_no, sira", (kid,)):
                    secimler.setdefault(d["tc_no"], []).append(d["hizmet_ad"])
                klinikler.append({
                    "ad": k["ad"], "hizmetler": hizmetler,
                    "doktorlar": [x["tc_no"] for x in b.execute(
                        "SELECT tc_no FROM klinik_doktor WHERE klinik_id = ? ORDER BY sira", (kid,))],
                    "personel": [x["tc_no"] for x in b.execute(
                        "SELECT tc_no FROM klinik_personel WHERE klinik_id = ? ORDER BY sira", (kid,))],
                    "doktor_hizmetleri": secimler,
                })
            hastaneler.append({"ad": h["ad"], "acilis": h["acilis"], "kapanis": h["kapanis"], "klinikler": klinikler})
        return hastaneler

    def _randevulari_oku(self, b) -> list:
        ilaclar = {}
        for i in b.execute("SELECT * FROM randevu_ilac ORDER BY randevu_id, sira"):
            ilaclar.setdefault(i["randevu_id"], []).append(i["ilac"])
        sonuc = []
        for r in b.execute("SELECT * FROM randevular ORDER BY sira"):
            recete = None
            if r["recete_tarih"] is not None:
                recete = {"ilaclar": ilaclar.get(r["id"], []), "doktor_notu": r["recete_not"],
                          "tarih": r["recete_tarih"]}
            sonuc.append({
                "id": r["id"], "hasta": r["hasta_tc"], "hastane": r["hastane_ad"], "klinik": r["klinik_ad"],
                "doktor": r["doktor_tc"], "hizmet": r["hizmet_ad"], "baslangic": r["baslangic"],
                "durum": r["durum"], "odenen_tutar": r["odenen_tutar"], "recete": recete,
                "kabul_zamani": r["kabul_zamani"], "kabul_eden": r["kabul_eden"], "gelmedi": bool(r["gelmedi"]),
            })
        return sonuc

    def _gorevleri_oku(self, b) -> dict:
        gorevler = {}
        for g in b.execute("SELECT * FROM gorevler ORDER BY tur, sira"):
            gorevler.setdefault(g["tur"], []).append(g["ad"])
        return gorevler
