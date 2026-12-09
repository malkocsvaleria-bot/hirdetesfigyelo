"""Hardverapró hirdetésfigyelő: új konzol- és kontrollerhirdetésekről Telegram-üzenetet küld."""

import json
import os
import re
import sys
import time

import requests
from bs4 import BeautifulSoup

MAPPA = os.path.dirname(os.path.abspath(__file__))
BEALLITASOK = os.path.join(MAPPA, "beallitasok.json")
LATOTT = os.path.join(MAPPA, "latott.json")
LATOTT_MAX = 5000  # ennyi hirdetésazonosítót jegyez meg

FEJLEC = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
    "Accept-Language": "hu-HU,hu;q=0.9",
}


def ar_szamkent(szoveg):
    """'210 000 Ft' -> 210000. Ha nincs benne szám (pl. 'Csere'), None."""
    szamok = re.sub(r"[^\d]", "", szoveg or "")
    return int(szamok) if szamok else None


def hirdetesek_az_oldalon(html):
    """Kiszedi a hirdetéseket egy Hardverapró listaoldalról."""
    leves = BeautifulSoup(html, "html.parser")
    talalatok = []
    for elem in leves.select("li.media[data-uadid]"):
        cim_link = elem.select_one(".uad-title a") or elem.select_one("h1 a")
        if not cim_link:
            continue
        ar_elem = elem.select_one(".uad-price")
        hely_elem = elem.select_one(".uad-cities") or elem.select_one(".uad-light")
        linkek = [a.get("href", "") for a in elem.find_all("a")]
        # Magánszemély: profil link /tag/... ; üzleti előfizető: /aprok/hirdeto/...
        van_profil = any("/tag/" in h for h in linkek)
        van_bolt = any("/aprok/hirdeto/" in h for h in linkek)
        link = cim_link.get("href", "")
        if link.startswith("/"):
            link = "https://hardverapro.hu" + link
        talalatok.append(
            {
                "id": elem["data-uadid"],
                "cim": cim_link.get_text(" ", strip=True),
                "ar_szoveg": ar_elem.get_text(" ", strip=True) if ar_elem else "",
                "ar": ar_szamkent(ar_elem.get_text() if ar_elem else ""),
                "hely": hely_elem.get_text(" ", strip=True) if hely_elem else "",
                "link": link,
                "uzleti": van_bolt and not van_profil,
            }
        )
    return talalatok


def illik_ra(h, szabaly, tiltott, csak_magan):
    cim = h["cim"].lower()
    if h["ar"] is None or h["ar"] > szabaly["max_ar"]:
        return False
    if h["ar"] < szabaly.get("min_ar", 0):
        return False
    if csak_magan and h["uzleti"]:
        return False
    if any(sz in cim for sz in tiltott):
        return False
    if any(sz in cim for sz in szabaly.get("cimben_ne_legyen", [])):
        return False
    kell = szabaly.get("cimben_legyen")
    if kell and not any(sz in cim for sz in kell):
        return False
    return True


def telegram(szoveg):
    token = os.environ.get("TELEGRAM_TOKEN")
    chat = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        print("[nincs Telegram beállítva] " + szoveg.replace("\n", " | "))
        return
    v = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data={"chat_id": chat, "text": szoveg, "disable_web_page_preview": "false"},
        timeout=20,
    )
    if not v.ok:
        print("Telegram hiba:", v.status_code, v.text)
    time.sleep(1)


def main():
    with open(BEALLITASOK, encoding="utf-8") as f:
        cfg = json.load(f)
    tiltott = [s.lower() for s in cfg.get("tiltott_szavak", [])]
    csak_magan = cfg.get("csak_maganszemely", True)

    elso_futas = not os.path.exists(LATOTT)
    latott = []
    if not elso_futas:
        with open(LATOTT, encoding="utf-8") as f:
            latott = json.load(f)
    latott_halmaz = set(latott)

    oldalak = {}  # egy oldalt csak egyszer töltünk le futásonként
    uj_kuldes = 0
    elkuldve = set()  # egy hirdetésről csak egyszer szólunk
    hibak = 0
    for szabaly in cfg["szabalyok"]:
        url = szabaly["oldal"]
        if url not in oldalak:
            try:
                v = requests.get(url, headers=FEJLEC, timeout=30)
                v.raise_for_status()
                oldalak[url] = hirdetesek_az_oldalon(v.text)
            except Exception as e:  # noqa: BLE001
                print(f"Nem sikerült letölteni: {url} ({e})")
                oldalak[url] = None
                hibak += 1
            time.sleep(2)
        lista = oldalak[url]
        if lista is None:
            continue
        uzleti = sum(1 for h in lista if h["uzleti"])
        print(f"{szabaly['nev']}: {len(lista)} hirdetés az oldalon, ebből {uzleti} üzleti")

        for h in lista:
            if h["id"] in latott_halmaz or h["id"] in elkuldve:
                continue
            if illik_ra(h, szabaly, tiltott, csak_magan) and not elso_futas:
                uzenet = f"🎮 {szabaly['nev']}\n{h['cim']}\n💰 {h['ar_szoveg']}"
                if h["hely"]:
                    uzenet += f"\n📍 {h['hely']}"
                uzenet += f"\n{h['link']}"
                telegram(uzenet)
                elkuldve.add(h["id"])
                uj_kuldes += 1

    # Minden most látott hirdetést megjegyzünk (azokat is, amik nem illettek rá)
    for lista in oldalak.values():
        for h in lista or []:
            if h["id"] not in latott_halmaz:
                latott.append(h["id"])
                latott_halmaz.add(h["id"])
    latott = latott[-LATOTT_MAX:]
    with open(LATOTT, "w", encoding="utf-8") as f:
        json.dump(latott, f)

    if elso_futas:
        telegram(
            f"✅ A hirdetésfigyelő elindult. {len(latott)} meglévő hirdetést "
            "megjegyeztem, mostantól csak az újakról szólok."
        )
    print(f"Kész. Elküldött értesítések: {uj_kuldes}")
    if hibak == len(oldalak) and oldalak:
        sys.exit("Egyik oldalt sem sikerült letölteni.")


if __name__ == "__main__":
    main()
