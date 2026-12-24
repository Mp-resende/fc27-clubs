---
title: Upzin Clubs Suite
emoji: ⚽
colorFrom: green
colorTo: blue
sdk: docker
app_port: 8000
pinned: false
---

# FC27 Clubs Monitor & Upzin Suite

Aplicação Python que coleta partidas amistosas do EA FC 27 (modo Clubs) via API não oficial, persiste em SQLite e expõe via FastAPI + dashboard Jinja2/HTMX.

## Requisitos

- Python 3.12+
- pip ou uv

## Instalação

```bash
# Clone e entre na pasta
cd fc27-clubs

# Crie o virtualenv
python -m venv .venv
.venv\Scripts\activate   # Windows
# source .venv/bin/activate  # Linux/macOS

# Instale as dependências
pip install -e ".[dev]"
```

## Configuração

Copie `.env.example` para `.env` e ajuste se necessário:

```bash
copy .env.example .env
```

Os valores padrão já apontam para o clube de demonstração (**Clube Demo**, ID `682077`) na plataforma `common-gen5`.

## Como iniciar

### Apenas o servidor web (API + dashboard)

```bash
python __main__.py api
```

### Apenas o worker de ingestão

```bash
python __main__.py worker
```

### Os dois juntos (recomendado para uso local)

```bash
python __main__.py both
```

O worker faz polling a cada ~5 minutos (±30 s de jitter) e salva as partidas (liga, amistoso e playoff, deduplicadas por `matchId`) em `data/fc27_clubs.db`, além de manter o **snapshot de temporada EA** (overallStats, membros, carreiras).

### Ciclo único de sincronização

```bash
python __main__.py sync
```

A análise do time (métricas derivadas, H2H, sessões, telemetria) está documentada em [`docs/ANALYTICS_V2.md`](docs/ANALYTICS_V2.md).

> **Importante:** execute os comandos acima dentro da pasta `fc27-clubs/`. O pacote importável
> chama-se `app`; **não existe** o módulo `fc27_clubs`. Por isso `python -m fc27_clubs ...`
> falha com `No module named fc27_clubs`. Use `python __main__.py ...` (ou `python . both`).

## O que tem

Cada conta acompanha até 5 clubes e só enxerga os próprios ajustes. Sem conta, há busca por nome,
prévia real do clube e uma demonstração. Telas: painel, partidas, jogadores (radar), time da semana,
duplas, comparação, dossiê do adversário, análise, campeonatos, imagens, link público e overlay de OBS.

## API (bot do Telegram)

Gere a chave em *Minha conta* e envie `Authorization: Bearer upz_...`.

```
GET /api/v1/search/suggest?q=nome&type=players
GET /api/v1/players/{id}/profile
GET /api/v1/players/compare?vs=id1,id2
GET /api/v1/analytics/totw
GET /api/v1/clubs/{club_id|active}/lineups
GET /health
```

Publicação, backup, restauração e rollback: [docs/OPERACAO.md](docs/OPERACAO.md).

## Testes

```bash
pytest -v
```

## Migrations (Alembic)

Rodam sozinhas na inicialização (`alembic upgrade head`). Ao mudar `app/db/models.py`, crie uma
revisão nova em `migrations/versions/` (a 0007 usa a cópia congelada `migrations/snapshot_0007.py`).

## Estilos

Depois de mexer em classes nos templates: `sh scripts/build_css.sh` (precisa de Node).

## Aviso sobre os Termos de Serviço da EA

Esta aplicação utiliza a API não oficial `proclubs.ea.com/api/fc`, que **não é suportada ou endossada pela Electronic Arts**. O uso desta API pode violar os Termos de Serviço da EA. Utilize por conta e risco próprios, exclusivamente para fins pessoais e não comerciais.

## Atribuição

Mapeamento de eventos derivado do projeto comunitário [`Interactive-63/eafc-pro-clubs-api-research`](https://github.com/Interactive-63/eafc-pro-clubs-api-research).
