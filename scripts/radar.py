"""Verifica no radar (RainViewer) se há chuva no trajeto Valparaíso → BR-040 → EPIA → SMU."""
import io
import json
import math
import urllib.request

from PIL import Image

MAPS = "https://api.rainviewer.com/public/weather-maps.json"
Z = 7          # zoom máximo liberado no plano gratuito
SIZE = 512     # tile de 512 px = ~600 m por pixel em Brasília
COLOR = 2      # Universal Blue (único esquema disponível)
ALPHA_MIN = 140  # pixels quase opacos = chuva de verdade (os translúcidos são garoa/ruído)

TRECHOS = [  # (limite norte da latitude, nome) — do sul para o norte
    (-16.000, "Valparaíso (BR-040)"),
    (-15.945, "BR-040, divisa com Santa Maria"),
    (-15.890, "DF-001, Park Way"),
    (-15.800, "EPIA, Núcleo Bandeirante / Guará"),
    (99.0, "Setor Militar Urbano"),
]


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


def checar(route, raio_perto_km=12):
    meta = json.loads(get(MAPS))
    frames = meta["radar"]["past"]
    if not frames:
        return None
    host, frame = meta["host"], frames[-1]

    pts = [(lat, lon, *pixel(lat, lon)) for lat, lon in route]
    km_px = 40075 * math.cos(math.radians(route[0][0])) / (2 ** Z * SIZE)
    r_perto = int(raio_perto_km / km_px) + 1
    xs = [p[2] for p in pts]
    ys = [p[3] for p in pts]
    x0, x1 = int(min(xs)) - r_perto, int(max(xs)) + r_perto
    y0, y1 = int(min(ys)) - r_perto, int(max(ys)) + r_perto

    tiles = {}
    for tx in range(x0 // SIZE, x1 // SIZE + 1):
        for ty in range(y0 // SIZE, y1 // SIZE + 1):
            url = f"{host}{frame['path']}/{SIZE}/{Z}/{tx}/{ty}/{COLOR}/1_0.png"
            tiles[(tx, ty)] = Image.open(io.BytesIO(get(url))).convert("RGBA")

    def chove(px, py):
        t = tiles.get((px // SIZE, py // SIZE))
        if t is None:
            return False
        return t.getpixel((px % SIZE, py % SIZE))[3] >= ALPHA_MIN

    # 1) chuva em cima do trajeto (com 1 pixel de folga, ~600 m)
    com_chuva = []
    for lat, lon, x, y in pts:
        xi, yi = int(x), int(y)
        if any(chove(xi + dx, yi + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)):
            com_chuva.append(trecho(lat))
    trechos = list(dict.fromkeys(com_chuva))

    # 2) chuva perto do trajeto: menor distância até algum pixel com chuva
    menor = None
    if not trechos:
        rota_px = [(int(x), int(y)) for _, _, x, y in pts[::3]]
        for px in range(x0, x1 + 1):
            for py in range(y0, y1 + 1):
                if chove(px, py):
                    d = min(math.hypot(px - a, py - b) for a, b in rota_px) * km_px
                    if menor is None or d < menor:
                        menor = d

    if trechos:
        estado = "chuva"
        texto = "Chuva no trajeto: " + ", ".join(trechos) + "."
    elif menor is not None and menor <= raio_perto_km:
        estado = "perto"
        texto = f"Chuva a cerca de {max(1, round(menor))} km do trajeto."
    else:
        estado = "seco"
        texto = "Sem chuva no radar ao longo do trajeto."
    return {"estado": estado, "texto": texto, "trechos": trechos}


if __name__ == "__main__":
    import os
    route = json.load(open(os.path.join(os.path.dirname(__file__), "..", "route.json")))
    print(checar(route))
