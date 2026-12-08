"""Gera status.json para a página Câmeras de Brasília e envia avisos pelo ntfy.

Fontes (aviationweather.gov, Aeroporto de Brasília - SBBR):
- METAR das últimas 12 horas: estado atual, temperatura, visibilidade e linha do tempo.
- TAF: previsão oficial do aeroporto para as próximas horas.

Avisos (opcional): defina o segredo NTFY_TOPIC no repositório.
- Quando o estado muda (começou a chover, pista molhada, secou).
- Resumo de manhã e no fim da tarde.
"""
import json
import os
import re
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

BASE = "https://aviationweather.gov/api/data/"
METAR_URL = BASE + "metar?ids=SBBR&format=raw&hours=12"
TAF_URL = BASE + "taf?ids=SBBR&format=raw"
OUT = "status.json"
ROUTE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "route.json")
PAGE = "https://viniciushc3.github.io/cameras-brasilia/"
BRT = timezone(timedelta(hours=-3))

# Janelas do resumo (horário de Brasília): (nome, início, fim)
RESUMOS = [("manha", "06:30", "07:30"), ("tarde", "17:00", "18:00")]
SILENCIO = ("22:00", "05:30")  # sem avisos de mudança nesse intervalo

WX = re.compile(r"^(\+|-|VC)?(MI|BC|PR|DR|BL|SH|TS|FZ)*(DZ|RA|SN|SG|PL|GR|GS|UP|BR|FG|HZ|FU|DU)*$")
PRECIP = ("DZ", "RA", "GR", "GS", "UP")
RECENT = re.compile(r"^RE(SH|TS)?(DZ|RA|GR|GS|UP)+$|^RETS$")
DESC_VIS = {"FG": "nevoeiro", "BR": "névoa", "HZ": "névoa seca", "FU": "fumaça", "DU": "poeira"}


# ---------- utilidades ----------
def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "cameras-brasilia (github actions)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


def now_utc():
    fake = os.environ.get("FAKE_NOW")  # para testes
    return datetime.fromisoformat(fake) if fake else datetime.now(timezone.utc)


def ddhh(day, hour, minute=0):
    """Converte dia/hora UTC de um boletim em datetime, acertando a virada de mês."""
    now = now_utc()
    base = now.replace(hour=0, minute=0, second=0, microsecond=0)
    for delta in (0, -1, 1):
        y, m = base.year, base.month + delta
        if m == 0:
            y, m = y - 1, 12
        elif m == 13:
            y, m = y + 1, 1
        try:
            t = datetime(y, m, day, tzinfo=timezone.utc) + timedelta(hours=hour, minutes=minute)
        except ValueError:
            continue
        if abs(t - now) < timedelta(days=15):
            return t
    return base


def hm(t):
    return t.astimezone(BRT).strftime("%H:%M")


def hora(t):
    return t.astimezone(BRT).strftime("%Hh")


def in_window(local, ini, fim):
    a, b = ini.replace(":", ""), fim.replace(":", "")
    x = local.strftime("%H%M")
    return a <= x < b if a < b else (x >= a or x < b)


# ---------- METAR ----------
def obs_time(line):
    d, h, m = (int(x) for x in re.search(r"\b(\d{2})(\d{2})(\d{2})Z\b", line).groups())
    return ddhh(d, h, m)


def weather(tokens):
    """Analisa grupos de tempo presente. Devolve dict com chuva, perto, recente, intensidade, trovoada, vis."""
    r = {"chuva": False, "perto": False, "recente": False, "intensidade": "moderada",
         "trovoada": False, "fenomeno": None}
    for tok in tokens:
        if RECENT.match(tok):
            r["recente"] = True
            continue
        if tok in ("VCSH", "VCTS"):
            r["perto"] = True
            continue
        if tok in ("", "-", "+") or not WX.match(tok) or not re.search(r"[A-Z]{2}", tok):
            continue
        if re.fullmatch(r"\d+", tok):
            continue
        if "TS" in tok and not tok.startswith("VC"):
            r["trovoada"] = True
            r["chuva"] = True
        if any(p in tok for p in PRECIP) and not tok.startswith("VC"):
            r["chuva"] = True
            r["intensidade"] = "fraca" if tok.startswith("-") else "forte" if tok.startswith("+") else "moderada"
        for k, v in DESC_VIS.items():
            if k in tok and not tok.startswith("VC"):
                r["fenomeno"] = v
    return r


def parse_metar(line):
    body = line.split(" RMK")[0].split()
    toks = body[3:]
    w = weather(toks)
    vis = None
    if "CAVOK" in toks:
        vis = 10000
    else:
        for t in toks:
            if re.fullmatch(r"\d{4}", t):
                vis = int(t)
                break
    temp = None
    for t in toks:
        m = re.fullmatch(r"(M?\d{2})/(M?\d{2})?", t)
        if m:
            temp = int(m.group(1).replace("M", "-"))
            break
    return {"t": obs_time(line), "raw": line, "w": w, "vis": vis, "temp": temp}


def estado_obs(o):
    if o["w"]["chuva"]:
        return "chuva"
    if o["w"]["perto"]:
        return "perto"
    return "seco"


# ---------- TAF ----------
def parse_taf(text):
    """Devolve janelas com chuva prevista: [{ini, fim, tipo, trovoada, forte}]."""
    text = " ".join(text.split())
    text = text.split(" RMK")[0]
    m = re.search(r"\b(\d{2})(\d{2})/(\d{2})(\d{2})\b", text)
    if not m:
        return []
    v_ini, v_fim = ddhh(int(m.group(1)), int(m.group(2))), ddhh(int(m.group(3)), int(m.group(4)))
    parts = re.split(r"(?<!PROB\d\d)\s(?=(?:PROB\d{2}\s+TEMPO|PROB\d{2}|TEMPO|BECMG|FM\d{6})\b)", text[m.end():])
    janelas = []
    base_toks = parts[0].split()
    fms = [p.split()[0][2:] for p in parts[1:] if p.startswith("FM")]
    base_fim = ddhh(int(fms[0][:2]), int(fms[0][2:4]), int(fms[0][4:6])) if fms else v_fim
    if weather(base_toks)["chuva"]:
        w = weather(base_toks)
        janelas.append({"ini": v_ini, "fim": base_fim, "tipo": "prevista", "trovoada": w["trovoada"],
                        "forte": w["intensidade"] == "forte"})
    for p in parts[1:]:
        toks = p.split()
        tipo = "prevista"
        if toks[0].startswith("PROB"):
            pct = toks[0][4:]
            tipo = f"chance de {pct}%"
            toks = toks[1:]
            if toks and toks[0] == "TEMPO":
                toks = toks[1:]
        elif toks[0] == "TEMPO":
            tipo = "temporária"
            toks = toks[1:]
        elif toks[0] == "BECMG":
            toks = toks[1:]
        elif toks[0].startswith("FM"):
            f = toks[0][2:]
            ini = ddhh(int(f[:2]), int(f[2:4]), int(f[4:6]))
            w = weather(toks[1:])
            if w["chuva"]:
                janelas.append({"ini": ini, "fim": v_fim, "tipo": "prevista",
                                "trovoada": w["trovoada"], "forte": w["intensidade"] == "forte"})
            continue
        if not toks:
            continue
        mm = re.fullmatch(r"(\d{2})(\d{2})/(\d{2})(\d{2})", toks[0])
        if not mm:
            continue
        ini = ddhh(int(mm.group(1)), int(mm.group(2)))
        fim = ddhh(int(mm.group(3)), int(mm.group(4)))
        w = weather(toks[1:])
        if w["chuva"]:
            janelas.append({"ini": ini, "fim": fim, "tipo": tipo,
                            "trovoada": w["trovoada"], "forte": w["intensidade"] == "forte"})
    return janelas


def previsao(janelas, horas=12):
    agora = now_utc()
    limite = agora + timedelta(hours=horas)
    prox = [j for j in janelas if j["fim"] > agora and j["ini"] < limite]
    prox.sort(key=lambda j: j["ini"])
    if not prox:
        return {"texto": f"Sem chuva prevista nas próximas {horas} horas.", "chuva": False}
    j = prox[0]
    ini = max(j["ini"], agora)
    o_que = "Trovoada" if j["trovoada"] else "Chuva forte" if j["forte"] else "Chuva"
    if j["tipo"].startswith("chance"):
        txt = f"{o_que} possível entre {hora(ini)} e {hora(j['fim'])} ({j['tipo']})."
    elif j["tipo"] == "temporária":
        txt = f"{o_que} em pancadas entre {hora(ini)} e {hora(j['fim'])}."
    else:
        txt = f"{o_que} prevista entre {hora(ini)} e {hora(j['fim'])}."
    return {"texto": txt, "chuva": True}


# ---------- montagem ----------
def build(metar_lines, taf_text):
    obs = sorted((parse_metar(l) for l in metar_lines), key=lambda o: o["t"], reverse=True)
    latest = obs[0]
    t = latest["t"]
    w = latest["w"]
    ult3 = [o for o in obs[1:] if t - o["t"] <= timedelta(hours=3) and o["w"]["chuva"]]

    if w["chuva"]:
        det = f"Chuva {w['intensidade']}" + (" com trovoada" if w["trovoada"] else "") + ". Pista molhada."
        st = {"estado": "chuva", "titulo": "Chovendo agora", "detalhe": det}
    elif w["perto"]:
        st = {"estado": "molhada", "titulo": "Chuva por perto",
              "detalhe": "Pancadas nas proximidades. Pista pode estar molhada."}
    elif ult3 or w["recente"]:
        quando = ult3[0]["t"] if ult3 else t
        st = {"estado": "molhada", "titulo": "Pista provavelmente molhada",
              "detalhe": f"Choveu há pouco (por volta das {hm(quando)}). Pode haver água na pista."}
    else:
        st = {"estado": "seco", "titulo": "Sem chuva",
              "detalhe": "Nenhuma chuva nas últimas 3 horas. Pista deve estar seca."}

    st["atualizado"] = t.strftime("%Y-%m-%dT%H:%M:%SZ")
    st["temp"] = latest["temp"]
    vis = latest["vis"]
    st["vis_m"] = vis
    fen = w["fenomeno"]
    if vis is not None:
        st["vis_txt"] = "10 km ou mais" if vis >= 9999 else (f"{vis/1000:.0f} km" if vis >= 1000 else f"{vis} m")
    else:
        st["vis_txt"] = None
    st["vis_alerta"] = bool((vis is not None and vis < 5000) or fen == "nevoeiro")
    st["fenomeno"] = fen

    # linha do tempo: uma entrada por hora, da mais antiga para a mais nova
    por_hora = {}
    for o in obs:
        k = o["t"].replace(minute=0)
        por_hora.setdefault(k, o)
    st["linha"] = [{"h": hora(k), "e": estado_obs(o)} for k, o in sorted(por_hora.items())][-12:]

    try:
        st["previsao"] = previsao(parse_taf(taf_text)) if taf_text else None
    except Exception as e:  # previsão é extra: não derruba o resto
        print("Falha ao ler TAF:", e)
        st["previsao"] = None
    try:
        import radar
        st["rota"] = radar.checar(json.load(open(ROUTE)))
    except Exception as e:  # radar é extra: não derruba o resto
        print("Falha ao ler radar:", e)
        st["rota"] = None
    st["metar"] = latest["raw"]
    return st


# ---------- avisos ----------
def ntfy(title, message, tags, priority=3):
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        return False
    data = json.dumps({"topic": topic, "title": title, "message": message, "tags": tags,
                       "priority": priority, "click": PAGE}).encode("utf-8")
    req = urllib.request.Request("https://ntfy.sh/", data=data, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=20).read()
        return True
    except Exception as e:
        print("Falha ao enviar aviso:", e)
        return False


TAGS = {"chuva": ["cloud_with_rain"], "molhada": ["droplet"], "seco": ["sunny"]}


def mensagem(st):
    linhas = [st["detalhe"]]
    extra = []
    if st.get("temp") is not None:
        extra.append(f"{st['temp']}°C")
    if st.get("vis_alerta") and st.get("vis_txt"):
        extra.append(f"visibilidade {st['vis_txt']}" + (f" ({st['fenomeno']})" if st.get("fenomeno") else ""))
    if extra:
        linhas.append(" · ".join(extra))
    if st.get("rota"):
        linhas.append("Trajeto: " + st["rota"]["texto"])
    if st.get("previsao"):
        linhas.append(st["previsao"]["texto"])
    return "\n".join(linhas)


def avisos(old, st):
    local = now_utc().astimezone(BRT)
    hoje = local.strftime("%Y-%m-%d")
    enviados = dict((old or {}).get("resumos") or {})

    # 1) mudança de estado
    antes = (old or {}).get("estado")
    if antes and antes != st["estado"] and not in_window(local, *SILENCIO):
        if st["estado"] == "chuva":
            ntfy("Começou a chover", mensagem(st), TAGS["chuva"], 4)
        elif st["estado"] == "molhada" and antes == "seco":
            ntfy(st["titulo"], mensagem(st), TAGS["molhada"], 4)
        elif st["estado"] == "seco":
            ntfy("Pista secando", "Sem chuva nas últimas 3 horas.", TAGS["seco"], 2)

    # 1b) chuva no trajeto (radar)
    rota_antes = ((old or {}).get("rota") or {}).get("estado")
    rota = (st.get("rota") or {}).get("estado")
    if rota == "chuva" and rota_antes and rota_antes != "chuva" and not in_window(local, *SILENCIO):
        ntfy("Chuva no seu trajeto", st["rota"]["texto"], ["motorway", "cloud_with_rain"], 4)

    # 2) resumo nos horários de saída
    for nome, ini, fim in RESUMOS:
        if in_window(local, ini, fim) and enviados.get(nome) != hoje:
            ok = ntfy(st["titulo"], mensagem(st), TAGS.get(st["estado"], []), 3)
            if ok or not os.environ.get("NTFY_TOPIC"):
                enviados[nome] = hoje
    st["resumos"] = enviados


def main():
    try:
        metar = [l.strip() for l in get(METAR_URL).splitlines() if l.strip().startswith(("METAR", "SPECI"))]
    except Exception as e:
        print("Falha ao buscar METAR:", e)
        return 0  # mantém o status anterior; a página mostra "Desatualizado"
    if not metar:
        print("Nenhum METAR recebido.")
        return 0
    try:
        taf = get(TAF_URL)
    except Exception as e:
        print("Falha ao buscar TAF:", e)
        taf = ""
    st = build(metar, taf)
    try:
        old = json.load(open(OUT, encoding="utf-8"))
    except Exception:
        old = None
    avisos(old, st)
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
