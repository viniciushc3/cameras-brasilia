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
ALERTAS_URL = "https://apiprevmet3.inmet.gov.br/avisos/rss"
AREAS = ("Distrito Federal", "Leste Goiano")  # mesorregiões do trajeto (DF e Valparaíso)
EVENTOS = ("Tempestade", "Chuva", "Vendaval", "Granizo", "Vento", "Acumulado")
HIST = "history.json"
OUT = "status.json"
ROUTE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "route.json")
PAGE = "https://viniciushc3.github.io/cameras-brasilia/"
BRT = timezone(timedelta(hours=-3))

# Janelas do resumo (horário de Brasília): (nome, início, fim)
RESUMOS = [("manha", "06:30", "07:30"), ("tarde", "17:00", "18:00")]
IDA = ("06:00", "08:30")    # janela da ida (para histórico e previsão)
VOLTA = ("17:00", "19:30")  # janela da volta
SILENCIO = ("22:00", "05:30")  # sem avisos de mudança nesse intervalo
VENTO_ALERTA_KMH = 40   # rajada (ou vento médio a partir de 30 km/h) que gera alerta
DURACAO_VIAGEM = 40     # minutos, Valparaíso → POUPEX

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
    temp = orvalho = None
    for t in toks:
        m = re.fullmatch(r"(M?\d{2})/(M?\d{2})?", t)
        if m:
            temp = int(m.group(1).replace("M", "-"))
            orvalho = int(m.group(2).replace("M", "-")) if m.group(2) else None
            break
    vento = None
    for t in toks:
        m = re.fullmatch(r"(\d{3}|VRB)(\d{2,3})(?:G(\d{2,3}))?(KT|MPS)", t)
        if m:
            f = 1.852 if m.group(4) == "KT" else 3.6
            vento = {"dir": m.group(1), "kmh": round(int(m.group(2)) * f),
                     "rajada_kmh": round(int(m.group(3)) * f) if m.group(3) else None}
            break
    return {"t": obs_time(line), "raw": line, "w": w, "vis": vis, "temp": temp, "orvalho": orvalho,
            "vento": vento}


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
        return [], None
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
    return janelas, v_fim


def descreve(j, ini, fim):
    o_que = "Trovoada" if j["trovoada"] else "Chuva forte" if j["forte"] else "Chuva"
    if j["tipo"].startswith("chance"):
        return f"{o_que} possível entre {hora(ini)} e {hora(fim)} ({j['tipo']})."
    if j["tipo"] == "temporária":
        return f"{o_que} em pancadas entre {hora(ini)} e {hora(fim)}."
    return f"{o_que} prevista entre {hora(ini)} e {hora(fim)}."


def janela_viagem(janelas, v_fim):
    """Previsão para a próxima viagem: volta de hoje ou ida de amanhã."""
    local = now_utc().astimezone(BRT)
    def em(dia, hhmm):
        h, m = map(int, hhmm.split(":"))
        return dia.replace(hour=h, minute=m, second=0, microsecond=0)
    if local < em(local, VOLTA[1]):
        nome, ini, fim = "Volta", em(local, VOLTA[0]), em(local, VOLTA[1])
    else:
        amanha = local + timedelta(days=1)
        nome, ini, fim = "Ida amanhã", em(amanha, IDA[0]), em(amanha, IDA[1])
    rotulo = f"{nome} ({ini.strftime('%Hh%M').replace('h00', 'h')}–{fim.strftime('%Hh%M').replace('h00', 'h')})"
    if v_fim is None or v_fim < ini:
        return {"nome": rotulo, "texto": "Previsão do aeroporto ainda não cobre esse horário.", "chuva": None}
    hit = [j for j in janelas if j["ini"] < fim and j["fim"] > ini]
    if not hit:
        return {"nome": rotulo, "texto": "Sem chuva prevista.", "chuva": False}
    j = sorted(hit, key=lambda j: j["ini"])[0]
    return {"nome": rotulo, "texto": descreve(j, max(j["ini"], ini), min(j["fim"], fim)) + " Leve a capa de chuva.",
            "chuva": True}


def previsao(janelas, horas=12):
    agora = now_utc()
    limite = agora + timedelta(hours=horas)
    prox = [j for j in janelas if j["fim"] > agora and j["ini"] < limite]
    prox.sort(key=lambda j: j["ini"])
    if not prox:
        return {"texto": f"Sem chuva prevista nas próximas {horas} horas.", "chuva": False}
    j = prox[0]
    return {"texto": descreve(j, max(j["ini"], agora), j["fim"]), "chuva": True}


# ---------- alertas oficiais (INMET) ----------
def parse_alertas(xml_text):
    import xml.etree.ElementTree as ET
    agora = now_utc()
    out = []
    root = ET.fromstring(xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text)
    for it in root.iter("item"):
        desc = it.findtext("description") or ""
        campo = lambda nome: (re.search(rf"<th[^>]*>{nome}</th><td>(.*?)</td>", desc, re.S) or [None, ""])[1].strip()
        area = campo("Área")
        evento = campo("Evento")
        if not any(a in area for a in AREAS) or not any(e in evento for e in EVENTOS):
            continue
        try:
            ini = datetime.strptime(campo("Início")[:16], "%Y-%m-%d %H:%M").replace(tzinfo=BRT)
            fim = datetime.strptime(campo("Fim")[:16], "%Y-%m-%d %H:%M").replace(tzinfo=BRT)
        except ValueError:
            continue
        if fim < agora or ini > agora + timedelta(hours=24):
            continue
        link = it.findtext("link") or ""
        out.append({"id": link.rstrip("/").split("/")[-1], "evento": evento, "grau": campo("Severidade"),
                    "ini": ini.isoformat(), "fim": fim.isoformat(),
                    "quando": ("até " + fim.strftime("%Hh%M") if ini <= agora else
                               f"{ini.strftime('%d/%m %Hh%M')} a {fim.strftime('%Hh%M')}").replace("h00", "h"),
                    "descricao": re.sub(r"^INMET publica aviso iniciando em: [^.]*\.\s*", "", campo("Descrição"))})
    nivel = {"Grande Perigo": 3, "Perigo": 2, "Perigo Potencial": 1}
    out.sort(key=lambda a: (-nivel.get(a["grau"], 0), a["ini"]))
    return out


# ---------- montagem ----------
def build(metar_lines, taf_text):
    obs = sorted((parse_metar(l) for l in metar_lines), key=lambda o: o["t"], reverse=True)
    latest = obs[0]
    t = latest["t"]
    w = latest["w"]
    # quanto tempo a pista leva para secar: depende de sol, temperatura e umidade
    local_h = t.astimezone(BRT).hour
    noite = local_h >= 18 or local_h < 7
    spread = (latest["temp"] - latest["orvalho"]) if latest["temp"] is not None and latest["orvalho"] is not None else 5
    if noite or spread <= 3:
        secagem, horas_sec = "lenta", 5
    elif spread >= 8 and (latest["temp"] or 0) >= 24:
        secagem, horas_sec = "rápida", 2
    else:
        secagem, horas_sec = "normal", 3
    ult3 = [o for o in obs[1:] if t - o["t"] <= timedelta(hours=horas_sec) and o["w"]["chuva"]]
    motivo_sec = {"lenta": "noite" if noite else "ar úmido", "rápida": "sol e ar seco", "normal": ""}[secagem]

    if w["chuva"]:
        det = f"Chuva {w['intensidade']}" + (" com trovoada" if w["trovoada"] else "") + ". Pista molhada."
        st = {"estado": "chuva", "titulo": "Chovendo agora", "detalhe": det}
    elif w["perto"]:
        st = {"estado": "molhada", "titulo": "Chuva por perto",
              "detalhe": "Pancadas nas proximidades. Pista pode estar molhada."}
    elif ult3 or w["recente"]:
        quando = ult3[0]["t"] if ult3 else t
        extra = {"lenta": f" Secagem lenta ({motivo_sec}): a pista pode continuar molhada por horas.",
                 "rápida": f" Secagem rápida ({motivo_sec}).", "normal": ""}[secagem]
        st = {"estado": "molhada", "titulo": "Pista provavelmente molhada",
              "detalhe": f"Choveu por volta das {hm(quando)}. Pode haver água na pista.{extra}"}
    else:
        st = {"estado": "seco", "titulo": "Sem chuva",
              "detalhe": f"Nenhuma chuva nas últimas {horas_sec} horas. Pista deve estar seca."}
    st["secagem"] = secagem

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
    v = latest["vento"]
    if v:
        forte = (v["rajada_kmh"] or 0) >= VENTO_ALERTA_KMH or v["kmh"] >= 30
        dirs = ["norte", "nordeste", "leste", "sudeste", "sul", "sudoeste", "oeste", "noroeste"]
        de = "variável" if v["dir"] == "VRB" else dirs[int((int(v["dir"]) + 22.5) // 45) % 8]
        st["vento"] = {**v, "de": de, "alerta": forte}
    else:
        st["vento"] = None
    st["fenomeno"] = fen

    # linha do tempo: uma entrada por hora, da mais antiga para a mais nova
    por_hora = {}
    for o in obs:
        k = o["t"].replace(minute=0)
        por_hora.setdefault(k, o)
    st["linha"] = [{"h": hora(k), "e": estado_obs(o)} for k, o in sorted(por_hora.items())][-12:]

    try:
        janelas, v_fim = parse_taf(taf_text) if taf_text else ([], None)
        st["previsao"] = previsao(janelas) if taf_text else None
        st["janela"] = janela_viagem(janelas, v_fim) if taf_text else None
    except Exception as e:  # previsão é extra: não derruba o resto
        print("Falha ao ler TAF:", e)
        st["previsao"] = st["janela"] = None
    st["dados_atrasados"] = now_utc() - t > timedelta(hours=2)
    try:
        import radar
        st["rota"] = radar.checar(json.load(open(ROUTE)))
    except Exception as e:  # radar é extra: não derruba o resto
        print("Falha ao ler radar:", e)
        st["rota"] = None
    st["decisao"] = decisao(st)
    st["metar"] = latest["raw"]
    return st


def decisao(st):
    """Resume tudo em: posso sair agora?"""
    agora = now_utc().astimezone(BRT)
    rota = st.get("rota") or {}
    vento = st.get("vento") or {}
    hhmm = lambda mins: (agora + timedelta(minutes=mins)).strftime("%Hh%M").replace("h00", "h")
    if rota.get("estado") == "chuva":
        sai = rota.get("sai_min")
        if sai is not None and sai <= 45:
            d = {"nivel": "espera", "titulo": f"Espere uns {sai} min",
                 "texto": f"Chuva no trajeto agora; deve sair por volta das {hhmm(sai)}."}
        else:
            d = {"nivel": "chuva", "titulo": "Vai pegar chuva",
                 "texto": "Chuva no trajeto (" + ", ".join(rota.get("trechos") or []) + ") sem previsão de parar logo. "
                          "Se sair, leve a capa e vá com calma."}
    elif rota.get("chega_min") is not None:
        c = rota["chega_min"]
        if c <= DURACAO_VIAGEM:
            d = {"nivel": "atencao", "titulo": "Chuva chegando",
                 "texto": f"Deve chegar ao trajeto em ~{c} min ({rota.get('chega_trecho')}). "
                          "Saindo agora, pode pegar chuva no caminho; esperar a chuva passar também é uma opção."}
        else:
            d = {"nivel": "ok", "titulo": "Saia logo",
                 "texto": f"Trajeto seco, mas a chuva deve chegar em ~{c} min."}
    elif st["estado"] == "chuva" and not rota:
        d = {"nivel": "chuva", "titulo": "Chovendo agora",
             "texto": "Chuva no aeroporto e radar indisponível. Confira as câmeras antes de sair."}
    elif st["estado"] == "chuva":
        d = {"nivel": "atencao", "titulo": "Chovendo no aeroporto",
             "texto": "O radar não mostra chuva no trajeto, mas está chovendo na região. Confira as câmeras."}
    elif st["estado"] == "molhada":
        d = {"nivel": "atencao", "titulo": "Pode sair, com cuidado",
             "texto": "Sem chuva no trajeto agora, mas a pista pode estar molhada."}
    else:
        d = {"nivel": "ok", "titulo": "Pode sair", "texto": "Sem chuva no trajeto agora."}
    if vento.get("alerta"):
        raj = vento.get("rajada_kmh")
        d["texto"] += f" Vento forte: {vento['kmh']} km/h" + (f", rajadas de {raj} km/h." if raj else ".")
        if d["nivel"] == "ok":
            d["nivel"] = "atencao"
            d["titulo"] += ", atenção ao vento"
    return d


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


def mensagem(st, resumo=False):
    linhas = []
    if resumo and st.get("decisao"):
        linhas.append(f"{st['decisao']['titulo']}: {st['decisao']['texto']}")
    linhas.append(st["detalhe"])
    extra = []
    if st.get("temp") is not None:
        extra.append(f"{st['temp']}°C")
    if st.get("vis_alerta") and st.get("vis_txt"):
        extra.append(f"visibilidade {st['vis_txt']}" + (f" ({st['fenomeno']})" if st.get("fenomeno") else ""))
    if (st.get("vento") or {}).get("alerta"):
        v = st["vento"]
        extra.append(f"vento {v['kmh']} km/h" + (f", rajadas {v['rajada_kmh']} km/h" if v.get("rajada_kmh") else ""))
    if extra:
        linhas.append(" · ".join(extra))
    if st.get("rota"):
        linhas.append("Trajeto: " + st["rota"]["texto"])
        if st["rota"].get("tendencia"):
            linhas.append(st["rota"]["tendencia"])
    if st.get("previsao"):
        linhas.append(st["previsao"]["texto"])
    if resumo and st.get("janela"):
        linhas.append(f"{st['janela']['nome']}: {st['janela']['texto']}")
    for a in st.get("alertas") or []:
        linhas.append(f"⚠ INMET: {a['evento']} ({a['grau']}), {a['quando']}.")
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
        txt = st["rota"]["texto"] + ("\n" + st["rota"]["tendencia"] if st["rota"].get("tendencia") else "")
        ntfy("Chuva no seu trajeto", txt, ["motorway", "cloud_with_rain"], 4)
    elif (rota == "perto" and rota_antes == "seco" and "deve chegar" in (st["rota"].get("tendencia") or "")
          and not in_window(local, *SILENCIO)):
        ntfy("Chuva chegando ao trajeto", st["rota"]["tendencia"], ["motorway", "hourglass"], 3)

    # 1b2) vento forte
    if ((st.get("vento") or {}).get("alerta") and not ((old or {}).get("vento") or {}).get("alerta")
            and not in_window(local, *SILENCIO)):
        v = st["vento"]
        ntfy("Vento forte em Brasília", f"Vento {v['kmh']} km/h do {v['de']}" +
             (f", rajadas de {v['rajada_kmh']} km/h" if v.get("rajada_kmh") else "") +
             ". Atenção na BR-040, principalmente de moto.", ["dash", "warning"], 4)

    # 1c) alertas oficiais novos
    avisados = list((old or {}).get("alertas_avisados") or [])
    for a in st.get("alertas") or []:
        if a["id"] not in avisados:
            prio = {"Grande Perigo": 5, "Perigo": 4}.get(a["grau"], 3)
            ntfy(f"INMET: {a['evento']} ({a['grau']})", f"{a['quando']}. {a['descricao']}", ["warning"], prio)
            avisados.append(a["id"])
    st["alertas_avisados"] = avisados[-40:]

    # 1d) dados do aeroporto atrasados
    if st.get("dados_atrasados") and not (old or {}).get("dados_atrasados"):
        ntfy("Aviso de chuva desatualizado", "O aeroporto não publica observação há mais de 2 horas. "
             "Confira as câmeras e o radar.", ["warning"], 3)

    # 2) resumo nos horários de saída
    util = local.weekday() < 5  # resumo só de segunda a sexta
    for nome, ini, fim in RESUMOS:
        if util and in_window(local, ini, fim) and enviados.get(nome) != hoje:
            ok = ntfy(st["titulo"], mensagem(st, resumo=True), TAGS.get(st["estado"], []), 3)
            if ok or not os.environ.get("NTFY_TOPIC"):
                enviados[nome] = hoje
    st["resumos"] = enviados


def carregar(path):
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:
        return None


def salvar(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")


def falhou(motivo):
    """Conta falhas seguidas; depois de ~1 h sem conseguir dados, avisa uma vez."""
    print(motivo)
    old = carregar(OUT) or {}
    old["falhas"] = old.get("falhas", 0) + 1
    if old["falhas"] == 4:
        ntfy("Aviso de chuva parou de atualizar", "Não consigo ler os dados do aeroporto há cerca de 1 hora. "
             "Confira as câmeras e o radar.", ["warning"], 3)
    salvar(OUT, old)
    return 0


def historico(st):
    """Guarda, por dia, o pior estado visto na ida e na volta (últimos 62 dias)."""
    local = now_utc().astimezone(BRT)
    qual = "ida" if in_window(local, *IDA) else "volta" if in_window(local, *VOLTA) else None
    if not qual:
        return
    rota = (st.get("rota") or {}).get("estado")
    e = "chuva" if st["estado"] == "chuva" or rota == "chuva" else "molhada" if st["estado"] == "molhada" else "seco"
    ordem = {"seco": 0, "molhada": 1, "chuva": 2}
    h = carregar(HIST) or {}
    dia = h.setdefault(local.strftime("%Y-%m-%d"), {})
    if ordem.get(dia.get(qual), -1) < ordem[e]:
        dia[qual] = e
        for k in sorted(h)[:-62]:
            del h[k]
        salvar(HIST, h)


def main():
    try:
        metar = [l.strip() for l in get(METAR_URL).splitlines() if l.strip().startswith(("METAR", "SPECI"))]
    except Exception as e:
        return falhou(f"Falha ao buscar METAR: {e}")
    if not metar:
        return falhou("Nenhum METAR recebido.")
    try:
        taf = get(TAF_URL)
    except Exception as e:
        print("Falha ao buscar TAF:", e)
        taf = ""
    st = build(metar, taf)
    try:
        st["alertas"] = parse_alertas(get(ALERTAS_URL))
    except Exception as e:
        print("Falha ao ler alertas do INMET:", e)
        st["alertas"] = None
    old = carregar(OUT)
    avisos(old, st)
    historico(st)
    if old == st:
        print("Sem mudança.")
        return 0
    salvar(OUT, st)
    print("Atualizado:", st["titulo"], st["atualizado"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
