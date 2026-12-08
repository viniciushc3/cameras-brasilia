"""Lê os METAR das últimas 3 horas do Aeroporto de Brasília (SBBR)
e grava status.json com o estado da pista: seco, molhada ou chuva."""
import json
import re
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

URL = "https://aviationweather.gov/api/data/metar?ids=SBBR&format=raw&hours=3"
OUT = "status.json"
BRT = timezone(timedelta(hours=-3))

# Grupo de tempo presente com precipitação (ex.: -RA, +TSRA, SHRA, DZ, VCSH)
WX = re.compile(r"^(\+|-|VC)?(MI|BC|PR|DR|BL|SH|TS|FZ)*(DZ|RA|SN|SG|PL|GR|GS|UP)*$")
PRECIP = ("DZ", "RA", "GR", "GS", "UP")
RECENT = re.compile(r"^RE(SH|TS)?(DZ|RA|GR|GS|UP)+$|^RETS$")


def fetch():
    req = urllib.request.Request(URL, headers={"User-Agent": "cameras-brasilia (github actions)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        text = r.read().decode("utf-8", "replace")
    return [l.strip() for l in text.splitlines() if l.strip().startswith(("METAR", "SPECI"))]


def obs_time(line):
    m = re.search(r"\b(\d{2})(\d{2})(\d{2})Z\b", line)
    now = datetime.now(timezone.utc)
    day, hh, mm = (int(x) for x in m.groups())
    if day <= now.day:
        return now.replace(day=day, hour=hh, minute=mm, second=0, microsecond=0)
    prev = now.replace(day=1) - timedelta(days=1)  # dia maior que hoje: mês anterior
    return prev.replace(day=day, hour=hh, minute=mm, second=0, microsecond=0)


def weather(line):
    """Devolve (chuva_agora, só_nas_proximidades, recente, intensidade, trovoada)."""
    body = line.split(" RMK")[0].split()
    now = vicinity = recent = thunder = False
    intensity = "moderada"
    for tok in body[3:]:
        if RECENT.match(tok):
            recent = True
            continue
        if tok in ("VCSH", "VCTS"):
            vicinity = True
            continue
        if not WX.match(tok) or tok in ("", "-", "+"):
            continue
        if "TS" in tok and not tok.startswith("VC"):
            thunder = True
        if any(p in tok for p in PRECIP) and not tok.startswith("VC"):
            now = True
            intensity = "fraca" if tok.startswith("-") else "forte" if tok.startswith("+") else "moderada"
        elif tok in ("TS",):
            now = True
    return now, vicinity, recent, intensity, thunder


def build(lines):
    lines = sorted(lines, key=obs_time, reverse=True)
    latest = lines[0]
    t = obs_time(latest)
    now, vic, recent, intensity, thunder = weather(latest)
    earlier = [l for l in lines[1:] if weather(l)[0]]

    if now:
        det = f"Chuva {intensity}" + (" com trovoada" if thunder else "") + ". Pista molhada."
        st = {"estado": "chuva", "titulo": "Chovendo agora", "detalhe": det}
    elif vic:
        st = {"estado": "molhada", "titulo": "Chuva por perto",
              "detalhe": "Pancadas nas proximidades. Pista pode estar molhada."}
    elif earlier or recent:
        when = obs_time(earlier[0]) if earlier else t
        hora = when.astimezone(BRT).strftime("%H:%M")
        st = {"estado": "molhada", "titulo": "Pista provavelmente molhada",
              "detalhe": f"Choveu há pouco (por volta das {hora}). Pode haver água na pista."}
    else:
        st = {"estado": "seco", "titulo": "Sem chuva",
              "detalhe": "Nenhuma chuva nas últimas 3 horas. Pista deve estar seca."}
    st["atualizado"] = t.strftime("%Y-%m-%dT%H:%M:%SZ")
    st["metar"] = latest
    return st


def main():
    try:
        lines = fetch()
    except Exception as e:
        print("Falha ao buscar METAR:", e)
        return 0  # mantém o status anterior; a página mostra "Desatualizado"
    if not lines:
        print("Nenhum METAR recebido.")
        return 0
    st = build(lines)
    try:
        old = json.load(open(OUT, encoding="utf-8"))
    except Exception:
        old = None
    if old == st:
        print("Sem mudança.")
        return 0
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print("Atualizado:", st["titulo"], st["atualizado"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
