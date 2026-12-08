# Câmeras de Brasília

Página simples para ver se está chovendo em Brasília e se a pista deve estar molhada, com atalhos para as câmeras ao vivo da Torre de TV (Esplanada, Mané Garrincha e Parque da Cidade, do site Clima ao Vivo).

**Página:** https://viniciushc3.github.io/cameras-brasilia/

## O que mostra

- **Posso sair agora?** Resumo de tudo numa frase: pode sair, espere X min, chuva chegando, vai pegar chuva — com aviso de vento forte.

- **Estado agora:** Sem chuva, Chuva por perto, Pista provavelmente molhada ou Chovendo agora.
- **Temperatura, vento e visibilidade**, com alerta de rajadas a partir de 40 km/h e de neblina ou visibilidade abaixo de 5 km.
- **Secagem da pista:** depois da chuva, considera a pista molhada por 2 h (sol e ar seco), 3 h ou 5 h (noite ou ar úmido).
- **Próximas horas:** previsão oficial do aeroporto (TAF) para as próximas 12 horas, e a previsão da próxima viagem (volta 17h–19h30 ou ida 6h–8h30), com aviso de levar a capa.
- **Alertas oficiais do INMET** (tempestade, chuvas intensas, vendaval, granizo) para o Distrito Federal e o Leste Goiano.
- **Direção da chuva:** comparando o radar de agora com o de 30 min atrás, estima de onde a chuva vem, a velocidade e em quanto tempo chega ou sai do trajeto.
- **Cartões arrastáveis:** segure o ⠿ no canto de cada cartão e arraste para mudar a ordem (fica salva no aparelho; "Restaurar ordem" volta ao padrão).
- **Ações rápidas:** abrir o trajeto no Waze ou Google Maps (ida de manhã, volta à tarde; dá para trocar) e compartilhar o estado no WhatsApp.
- **Histórico do mês:** calendário com o estado da pista na ida e na volta de cada dia (`history.json`).
- **Últimas 12 horas:** uma barra por hora mostrando quando choveu.
- **Seu trajeto:** radar de chuva (RainViewer) com o caminho Valparaíso → BR-040 → DF-001 → EPIA → sede da POUPEX desenhado por cima, animação das últimas 2 horas e aviso de chuva no trajeto ou a até 12 km dele.
- Atalhos para as três câmeras da Torre de TV e para uma webcam sem anúncios do Eixo Monumental.

Tudo vem do Aeroporto de Brasília (SBBR), pelo aviationweather.gov, a cerca de 11 km da Torre de TV. Para ter certeza, confira as câmeras.

## Como funciona

- `index.html` — a página. Lê o `status.json` e atualiza sozinha a cada 5 minutos.
- `status.json` — o estado atual.
- `scripts/update_status.py` — lê METAR e TAF, gera o `status.json` e envia os avisos.
- `.github/workflows/status.yml` — roda o script a cada 15 minutos e faz commit quando algo muda.
- `scripts/radar.py` — lê o radar nos pontos do trajeto (`route.json`) e diz em que trecho está chovendo.
- `route.json` — o trajeto (gerado pelo OSRM a partir do OpenStreetMap).
- `manifest.json` e `icons/` — permitem instalar a página como app no celular.

## Avisos no celular (ntfy)

1. Instale o app **ntfy** (Android ou iPhone) e assine o tópico que está no segredo `NTFY_TOPIC`.
2. No repositório: Settings → Secrets and variables → Actions → New repository secret → nome `NTFY_TOPIC`, valor = o nome do tópico.

Você recebe:
- **Começou a chover** / **Pista provavelmente molhada** / **Pista secando** quando o estado muda (silêncio das 22h às 5h30).
- **Chuva no seu trajeto** quando o radar mostra chuva em cima do caminho.
- **Chuva chegando ao trajeto**, com o tempo estimado.
- **Alertas novos do INMET.**
- **Aviso de chuva parou de atualizar** (se os dados do aeroporto ficarem 1 hora sem chegar ou com mais de 2 horas de atraso).
- **Vento forte** (rajadas a partir de 40 km/h).
- **Resumo** entre 6h30 e 7h30 e entre 17h e 18h, de segunda a sexta, começando pela resposta "posso sair?".

Para mudar os horários, edite `RESUMOS` e `SILENCIO` no começo de `scripts/update_status.py`.

## Instalar como app

- **Android (Chrome):** menu ⋮ → *Instalar app* ou *Adicionar à tela inicial*.
- **iPhone (Safari):** botão Compartilhar → *Adicionar à Tela de Início*.
