"""Radar (RainViewer) no trajeto Valparaíso → BR-040 → EPIA → SMU.

- Diz se há chuva em cima do trajeto, e em que trecho.
- Estima direção e velocidade da chuva comparando o radar de agora com o de ~30 min atrás
  (correlação de fase) e calcula em quanto tempo ela chega ao trajeto ou sai dele.
"""
import io
import json
import math
import urllib.request

import numpy as np
from PIL import Image

MAPS = "https://api.rainviewer.com/public/weather-maps.json"
Z = 7            # zoom máximo liberado no plano gratuito
SIZE = 512       # tile de 512 px = ~600 m por pixel em Brasília
COLOR = 2        # Universal Blue (único esquema disponível)
ALPHA_MIN = 140  # pixels quase opacos = chuva de verdade (translúcidos = garoa/ruído)
MARGEM_KM = 45   # área analisada em volta do trajeto
PERTO_KM = 12

TRECHOS = [  # (limite norte da latitude, nome) — do sul para o norte
    (-16.000, "Valparaíso (BR-040)"),
    (-15.945, "BR-040, divisa com Santa Maria"),
    (-15.890, "DF-001, Park Way"),
    (-15.800, "EPIA, Núcleo Bandeirante / Guará"),
    (99.0, "Setor Militar Urbano"),
]
RUMOS = ["norte", "nordeste", "leste", "sudeste", "sul", "sudoeste", "oeste", "noroeste"]


def trecho(lat):
    for lim, nome in TRECHOS:
        if lat < lim:
            return nome
    return TRECHOS[-1][1]


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "cameras-brasilia (github actions)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def pixel(lat, lon):
    """Coordenada global em pixels no zoom Z (Web Mercator)."""
    n = 2 ** Z * SIZE
    x = (lon + 180) / 360 * n
    s = math.sin(math.radians(lat))
    y = (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * n
    return x, y


def mascara(host, path, x0, y0, x1, y1):
    """Matriz booleana (linhas = y, colunas = x) com True onde chove."""
    w, h = x1 - x0, y1 - y0
    out = np.zeros((h, w), dtype=bool)
    for tx in range(x0 // SIZE, (x1 - 1) // SIZE + 1):
        for ty in range(y0 // SIZE, (y1 - 1) // SIZE + 1):
            url = f"{host}{path}/{SIZE}/{Z}/{tx}/{ty}/{COLOR}/1_0.png"
            a = np.asarray(Image.open(io.BytesIO(get(url))).convert("RGBA"))[:, :, 3] >= ALPHA_MIN
            gx0, gy0 = tx * SIZE, ty * SIZE
            sx0, sy0 = max(x0, gx0), max(y0, gy0)
            sx1, sy1 = min(x1, gx0 + SIZE), min(y1, gy0 + SIZE)
            out[sy0 - y0:sy1 - y0, sx0 - x0:sx1 - x0] = a[sy0 - gy0:sy1 - gy0, sx0 - gx0:sx1 - gx0]
    return out


def deslocamento(antes, agora):
    """Deslocamento (dx, dy) em pixels de 'antes' para 'agora' por correlação de fase."""
    if antes.sum() < 25 or agora.sum() < 25:
        return None
    a = antes.astype(float) - antes.mean()
    b = agora.astype(float) - agora.mean()
    win = np.outer(np.hanning(a.shape[0]), np.hanning(a.shape[1]))
    F = np.fft.fft2(b * win) * np.conj(np.fft.fft2(a * win))
    F /= np.abs(F) + 1e-9
    r = np.real(np.fft.ifft2(F))
    dy, dx = np.unravel_index(np.argmax(r), r.shape)
    h, w = r.shape
    if dy > h // 2:
        dy -= h
    if dx > w // 2:
        dx -= w
    return int(dx), int(dy)


def rumo(dx, dy):
    """Rumo (graus, 0 = norte) de um vetor em pixels (y cresce para o sul)."""
    return (math.degrees(math.atan2(dx, -dy)) + 360) % 360


def nome_rumo(graus):
    return RUMOS[int((graus + 22.5) // 45) % 8]


def checar(route):
    meta = json.loads(get(MAPS))
    frames = meta["radar"]["past"]
    if not frames:
        return None
    host, atual = meta["host"], frames[-1]

    km_px = 40075 * math.cos(math.radians(route[0][0])) / (2 ** Z * SIZE)
    m = int(MARGEM_KM / km_px)
    pts = [(lat, *pixel(lat, lon)) for lat, lon in route]
    x0 = int(min(p[1] for p in pts)) - m
    x1 = int(max(p[1] for p in pts)) + m
    y0 = int(min(p[2] for p in pts)) - m
    y1 = int(max(p[2] for p in pts)) + m
    rota = np.array([(int(x) - x0, int(y) - y0) for _, x, y in pts])  # (col, lin)
    nomes = [trecho(lat) for lat, _, _ in pts]

    agora = mascara(host, atual["path"], x0, y0, x1, y1)
    h, w = agora.shape

    def trechos_com_chuva(mask, folga=1):
        achou = []
        for (cx, cy), nome in zip(rota, nomes):
            ya, yb = max(cy - folga, 0), min(cy + folga + 1, h)
            xa, xb = max(cx - folga, 0), min(cx + folga + 1, w)
            if mask[ya:yb, xa:xb].any():
                achou.append(nome)
        return list(dict.fromkeys(achou))

    trechos = trechos_com_chuva(agora)

    ys, xs = np.nonzero(agora)
    menor = None
    if len(xs) and not trechos:
        d = np.hypot(xs[:, None] - rota[None, :, 0], ys[:, None] - rota[None, :, 1]).min() * km_px
        menor = float(d)

    # movimento: compara com o quadro de ~30 min atrás
    mov = None
    alvo = atual["time"] - 1800
    antigo = min(frames[:-1], key=lambda f: abs(f["time"] - alvo)) if len(frames) > 1 else None
    if antigo is not None:
        minutos = (atual["time"] - antigo["time"]) / 60
        try:
            antes = mascara(host, antigo["path"], x0, y0, x1, y1)
            d = deslocamento(antes, agora)
        except Exception as e:
            print("Falha no movimento:", e)
            d = None
        if d and minutos > 0:
            vx, vy = d[0] / minutos, d[1] / minutos  # px por minuto
            vel = math.hypot(vx, vy) * km_px * 60
            if vel <= 90:
                mov = {"vx": vx, "vy": vy, "kmh": vel}

    def mover(t):
        """Máscara da chuva atual deslocada t minutos à frente."""
        out = np.zeros_like(agora)
        if not len(xs):
            return out
        nx = np.round(xs + mov["vx"] * t).astype(int)
        ny = np.round(ys + mov["vy"] * t).astype(int)
        ok = (nx >= 0) & (nx < w) & (ny >= 0) & (ny < h)
        out[ny[ok], nx[ok]] = True
        return out

    tendencia = None
    chega_min = chega_trecho = sai_min = None
    if mov and mov["kmh"] >= 5:
        de = nome_rumo((rumo(mov["vx"], mov["vy"]) + 180) % 360)
        base = f"Chuva vindo do {de}, a uns {round(mov['kmh'])} km/h"
        if trechos:
            sai = next((t for t in range(10, 125, 5) if not trechos_com_chuva(mover(t))), None)
            sai_min = sai
            tendencia = base + (f"; deve sair do trajeto em ~{sai} min." if sai else "; pode durar mais de 2 h no trajeto.")
        elif menor is not None:
            chega = None
            for t in range(5, 95, 5):
                tr = trechos_com_chuva(mover(t))
                if tr:
                    chega = (t, tr[0])
                    break
            if chega:
                chega_min, chega_trecho = chega
                tendencia = base + f"; deve chegar em ~{chega[0]} min ({chega[1]})."
            else:
                tendencia = base + "; não deve passar pelo trajeto na próxima hora e meia."
    elif mov and (trechos or menor is not None):
        tendencia = "Chuva quase parada."

    if trechos:
        estado = "chuva"
        texto = "Chuva no trajeto: " + ", ".join(trechos) + "."
    elif menor is not None and menor <= PERTO_KM:
        estado = "perto"
        texto = f"Chuva a cerca de {max(1, round(menor))} km do trajeto."
    else:
        estado = "seco"
        texto = "Sem chuva no radar ao longo do trajeto."
    return {"estado": estado, "texto": texto, "trechos": trechos, "tendencia": tendencia,
            "chega_min": chega_min, "chega_trecho": chega_trecho, "sai_min": sai_min}


if __name__ == "__main__":
    import os
    route = json.load(open(os.path.join(os.path.dirname(__file__), "..", "route.json")))
    print(checar(route))
