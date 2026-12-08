# Câmeras de Brasília

Página simples para ver se está chovendo em Brasília e se a pista deve estar molhada, com atalhos para as câmeras ao vivo da Torre de TV (Esplanada, Mané Garrincha e Parque da Cidade, do site Clima ao Vivo).

## Como funciona

- `index.html` — a página. Lê o `status.json` e atualiza sozinha a cada 5 minutos.
- `status.json` — o estado atual: `seco`, `molhada` ou `chuva`.
- `scripts/update_status.py` — lê as observações meteorológicas (METAR) das últimas 3 horas do Aeroporto de Brasília (SBBR) no aviationweather.gov e gera o `status.json`.
- `.github/workflows/status.yml` — roda o script a cada 30 minutos pelo GitHub Actions e faz commit quando o estado muda.

Regras: chuva na última observação = **Chovendo agora**; pancadas nas proximidades ou chuva nas 3 horas anteriores = **Pista provavelmente molhada**; nada disso = **Sem chuva**. Se o aviso ficar mais de 2h30 sem atualizar, a página mostra "Desatualizado".

O dado vem do aeroporto, a cerca de 11 km da Torre de TV. Para ter certeza, confira as câmeras.

## Publicar

Settings → Pages → Source: *Deploy from a branch* → Branch: `main` / `(root)`.
