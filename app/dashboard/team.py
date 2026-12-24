"""Telas do time ativo."""

from __future__ import annotations

import csv
import io
import secrets
import tempfile
from pathlib import Path
from urllib.parse import quote, urlparse

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm.attributes import set_committed_value

from app.config import settings
from app.core import analytics, insights
from app.core.analytics import MatchFilters, position_group
from app.core.championships import build_campaign
from app.core.evidence import extract_summary
from app.core.images import prepare_upload, result_card, star_card, totw_card
from app.core.review import STATUS_LABELS, now_iso
from app.core.scope import all_rows, club_name, club_names, counted_rows
from app.core.track import track
from app.core.web import csrf_protect, limit, public_url
from app.dashboard.common import Ctx, owner, pt_letter, redirect, viewer
from app.db.models import (
    Championship,
    Classification,
    ClubMember,
    ClubOverallStats,
    Match,
    MatchEvidence,
    MatchOverride,
    PlayerLink,
    PlayerMatchStats,
)
from app.worker.collect import collect_club, sync_state

router = APIRouter(dependencies=[Depends(csrf_protect)])


def _names(ctx: Ctx, rows: list) -> dict[str, str]:
    return club_names(ctx.db, rows)


def _overall(ctx: Ctx, club_id: str) -> ClubOverallStats | None:
    return ctx.db.get(ClubOverallStats, {"club_id": club_id, "platform": ctx.scope.platform})


def _match_cards(ctx: Ctx, rows: list) -> list[dict]:
    names = _names(ctx, rows)
    videos = set()
    if ctx.scope.tracked_id:
        videos = {o.match_id for o in ctx.db.query(MatchOverride).filter(
            MatchOverride.tracked_id == ctx.scope.tracked_id, MatchOverride.video_url.is_not(None))}
    cards = []
    for cm, m in rows:
        other = analytics.opponent_id(m, ctx.scope.club_id)
        cards.append({
            "id": m.match_id, "played_at": m.played_at, "opponent_id": other,
            "opponent": names.get(other, other), "goals_for": cm.goals_for,
            "goals_against": cm.goals_against, "letter": pt_letter(analytics.result_letter(cm)),
            "type": analytics.match_type_label(m.match_type_code),
            "status": m.review_status, "status_label": STATUS_LABELS.get(m.review_status, ""),
            "ignored": bool(cm.is_ignored), "video": m.match_id in videos,
        })
    return cards


@router.get("/dashboard")
def dashboard(request: Request, ctx: Ctx = Depends(viewer)):
    rows = counted_rows(ctx.db, ctx.scope)
    names = _names(ctx, rows)
    players = analytics.player_aggregates(ctx.db, ctx.scope.club_id, rows)
    overall = _overall(ctx, ctx.scope.club_id)
    state = sync_state(ctx.db, ctx.scope.club_id, ctx.scope.platform)
    if ctx.user:
        track(ctx.db, "visit", ctx.user.id)
        track(ctx.db, "dashboard", ctx.user.id)
    return ctx.page(
        request, "app/dashboard.html", active="dashboard",
        local=analytics.local_summary(rows), recent=_match_cards(ctx, rows[:8]),
        official=analytics.official_summary(overall, names), top=players[:5], sync=state,
        pending=sum(1 for _, m in all_rows(ctx.db, ctx.scope) if m.review_status == "needs_review"),
    )


@router.post("/sincronizar")
def sync_now(request: Request, ctx: Ctx = Depends(owner)):
    limit(request, "sync", str(ctx.user.id))
    outcome = collect_club(ctx.db, ctx.scope.club_id, ctx.scope.platform, manual=True)
    message = {
        "ok": "Partidas atualizadas.",
        "wait": "Já atualizamos há pouco. Tente de novo em alguns minutos.",
        "busy": "A atualização já está em andamento.",
        "error": "A EA não respondeu agora. Mostrando os últimos dados salvos.",
    }[outcome]
    return redirect(f"/dashboard?msg={quote(message)}")


@router.get("/partidas")
def matches(request: Request, filtro: str = "", ctx: Ctx = Depends(viewer)):
    rows = all_rows(ctx.db, ctx.scope)
    if filtro == "revisar":
        rows = [(cm, m) for cm, m in rows if m.review_status in ("needs_review", "ignored")]
    else:
        filtered = MatchFilters.from_query(request.query_params)
        if filtered.is_active:
            rows = analytics.filtered_after(rows, ctx.scope.club_id, filtered)
    return ctx.page(request, "app/matches.html", active="matches",
                    matches=_match_cards(ctx, rows[:200]), filtro=filtro,
                    tipo=request.query_params.get("tipo", ""))


def _row(ctx: Ctx, match_id: str):
    """A partida precisa ser do time ativo; senão, não existe para esta conta."""
    for row in all_rows(ctx.db, ctx.scope):
        if row[1].match_id == match_id:
            return row
    raise HTTPException(404, "Partida não encontrada.")


@router.get("/partidas/{match_id}")
def match_detail(match_id: str, request: Request, ctx: Ctx = Depends(viewer)):
    cm, m = _row(ctx, match_id)
    other = analytics.opponent_id(m, ctx.scope.club_id)
    stats = ctx.db.query(PlayerMatchStats).filter(PlayerMatchStats.match_id == match_id).all()
    stats.sort(key=lambda s: s.rating or 0, reverse=True)
    override = classification = None
    championships: list[Championship] = []
    evidence: list[MatchEvidence] = []
    if ctx.scope.tracked_id:
        key = {"tracked_id": ctx.scope.tracked_id, "match_id": match_id}
        override = ctx.db.get(MatchOverride, key)
        classification = ctx.db.get(Classification, key)
        championships = ctx.db.query(Championship).filter(
            Championship.tracked_id == ctx.scope.tracked_id,
            Championship.status != "archived").order_by(Championship.name).all()
        evidence = ctx.db.query(MatchEvidence).filter(
            MatchEvidence.tracked_id == ctx.scope.tracked_id,
            MatchEvidence.match_id == match_id).all()
    return ctx.page(
        request, "app/match.html", active="matches", card=_match_cards(ctx, [(cm, m)])[0],
        match=m, opponent_id=other, override=override, classification=classification,
        championships=championships, evidence=evidence,
        mine=[s for s in stats if s.club_id == ctx.scope.club_id],
        theirs=[s for s in stats if s.club_id == other],
    )


def valid_video(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    allowed = ("youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be",
               "twitch.tv", "www.twitch.tv", "clips.twitch.tv")
    return parsed.scheme == "https" and host in allowed and "@" not in parsed.netloc and len(url) < 300


def _override(ctx: Ctx, match_id: str) -> MatchOverride:
    key = {"tracked_id": ctx.scope.tracked_id, "match_id": match_id}
    row = ctx.db.get(MatchOverride, key)
    if row is None:
        row = MatchOverride(**key, updated_at=now_iso(), is_wo=0)
        ctx.db.add(row)
    return row


@router.post("/partidas/{match_id}/acao")
def match_action(
    match_id: str,
    acao: str = Form(...),
    goals_for: int | None = Form(None),
    goals_against: int | None = Form(None),
    note: str = Form(""),
    video_url: str = Form(""),
    championship_id: str = Form(""),
    stage: str = Form(""),
    ctx: Ctx = Depends(owner),
):
    _row(ctx, match_id)
    back = f"/partidas/{match_id}"
    message = "Salvo. A mudança vale só para o seu time."
    if acao == "desfazer":
        row = ctx.db.get(MatchOverride, {"tracked_id": ctx.scope.tracked_id, "match_id": match_id})
        if row:
            ctx.db.delete(row)
        message = "Voltamos ao resultado original da EA."
    elif acao == "campeonato":
        key = {"tracked_id": ctx.scope.tracked_id, "match_id": match_id}
        current = ctx.db.get(Classification, key)
        if not championship_id:
            if current:
                ctx.db.delete(current)
        else:
            champ = ctx.db.get(Championship, int(championship_id)) if championship_id.isdigit() else None
            if champ is None or champ.tracked_id != ctx.scope.tracked_id:
                raise HTTPException(404, "Campeonato não encontrado.")
            if current is None:
                current = Classification(**key, championship_id=champ.id, updated_at=now_iso())
                ctx.db.add(current)
            current.championship_id, current.stage = champ.id, stage.strip()[:60] or None
            current.updated_at = now_iso()
    else:
        row = _override(ctx, match_id)
        row.updated_at = now_iso()
        if note.strip():
            row.note = note.strip()[:500]
        if acao == "anular":
            row.status, row.is_wo, row.goals_for, row.goals_against = "ignored", 0, None, None
        elif acao == "confirmar":
            row.status = "corrected" if row.goals_for is not None else "valid"
        elif acao in ("wo_favor", "wo_contra"):
            row.status, row.is_wo = "corrected", 1
            row.goals_for, row.goals_against = (3, 0) if acao == "wo_favor" else (0, 3)
        elif acao == "placar":
            if goals_for is None or goals_against is None or not (0 <= goals_for <= 99 and 0 <= goals_against <= 99):
                return redirect(back + "?erro=" + quote("Informe os dois placares, de 0 a 99."))
            row.status, row.is_wo = "corrected", 0
            row.goals_for, row.goals_against = goals_for, goals_against
        elif acao == "video":
            url = video_url.strip()
            if url and not valid_video(url):
                return redirect(back + "?erro=" + quote("Use um link https do YouTube ou da Twitch."))
            row.video_url = url or None
        else:
            raise HTTPException(400, "Ação desconhecida.")
    ctx.db.commit()
    return redirect(f"{back}?msg={quote(message)}")


@router.post("/partidas/{match_id}/print")
async def upload_print(match_id: str, file: UploadFile = File(...), ctx: Ctx = Depends(owner)):
    _cm, m = _row(ctx, match_id)
    back = f"/partidas/{match_id}"
    count = ctx.db.query(MatchEvidence).filter(
        MatchEvidence.tracked_id == ctx.scope.tracked_id, MatchEvidence.match_id == match_id).count()
    try:
        if count >= 3:
            raise ValueError("Limite de 3 prints por partida.")
        content = prepare_upload(await file.read(settings.EVIDENCE_MAX_BYTES + 1), settings.EVIDENCE_MAX_BYTES)
    except ValueError as exc:
        return redirect(f"{back}?erro={quote(str(exc))}")
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "print.jpg"
        path.write_bytes(content)
        extraction = extract_summary(path, settings, content_type="image/jpeg")
    ctx.db.add(MatchEvidence(
        match_id=match_id, tracked_id=ctx.scope.tracked_id, content=content, stored_path="",
        content_type="image/jpeg", size_bytes=len(content), extractor=extraction.extractor,
        created_at=now_iso()))
    ctx.db.commit()
    message = "Print salvo. Só o seu time consegue ver."
    if extraction.has_score:
        message += f" Placar lido: {extraction.data['club_a_goals']} x {extraction.data['club_b_goals']}."
    return redirect(f"{back}?msg={quote(message)}")


@router.get("/evidencias/{evidence_id}")
def evidence_file(evidence_id: int, ctx: Ctx = Depends(owner)) -> Response:
    row = ctx.db.get(MatchEvidence, evidence_id)
    if row is None or row.tracked_id != ctx.scope.tracked_id or not row.content:
        raise HTTPException(404, "Arquivo não encontrado.")
    return Response(row.content, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})


def _apply_links(ctx: Ctx, members: list[ClubMember]) -> None:
    if not ctx.scope.tracked_id:
        return
    links = {x.alias: x.player_key for x in ctx.db.query(PlayerLink).filter(
        PlayerLink.tracked_id == ctx.scope.tracked_id)}
    for member in members:
        if member.name in links:
            set_committed_value(member, "player_key", links[member.name])


@router.get("/jogadores")
def players(request: Request, ctx: Ctx = Depends(viewer)):
    rows = counted_rows(ctx.db, ctx.scope, MatchFilters.from_query(request.query_params))
    items = analytics.sort_players(
        analytics.player_aggregates(ctx.db, ctx.scope.club_id, rows),
        request.query_params.get("ordem", "power"))
    members = ctx.db.query(ClubMember).filter(
        ClubMember.club_id == ctx.scope.club_id, ClubMember.platform == ctx.scope.platform
    ).order_by(ClubMember.games_played.desc()).all()
    _apply_links(ctx, members)
    return ctx.page(request, "app/players.html", active="players", players=items, members=members,
                    ordem=request.query_params.get("ordem", "power"))


@router.post("/jogadores/vincular")
def link_player(membro: str = Form(...), player_key: str = Form(""), ctx: Ctx = Depends(owner)):
    member = ctx.db.get(ClubMember, {"club_id": ctx.scope.club_id, "platform": ctx.scope.platform, "name": membro})
    rows = counted_rows(ctx.db, ctx.scope)
    known = {s.player_key for s in insights.team_stats(ctx.db, ctx.scope.club_id, rows)}
    if member is None or (player_key and player_key not in known):
        raise HTTPException(404, "Jogador não encontrado no seu time.")
    key = {"tracked_id": ctx.scope.tracked_id, "alias": membro}
    link = ctx.db.get(PlayerLink, key)
    if not player_key:
        if link:
            ctx.db.delete(link)
    elif link:
        link.player_key = player_key
    else:
        ctx.db.add(PlayerLink(**key, player_key=player_key))
    ctx.db.commit()
    return redirect("/jogadores?msg=" + quote("Vínculo salvo."))


@router.get("/jogadores/{player_key}")
def player_detail(player_key: str, request: Request, ctx: Ctx = Depends(viewer)):
    rows = counted_rows(ctx.db, ctx.scope)
    summary = next((p for p in analytics.player_aggregates(ctx.db, ctx.scope.club_id, rows)
                    if p["player_key"] == player_key), None)
    if summary is None:
        raise HTTPException(404, "Este jogador não tem partidas pelo seu time.")
    radar = insights.radar(ctx.db, ctx.scope.club_id, rows, player_key)
    by_match = {s.match_id: s for s in insights.team_stats(ctx.db, ctx.scope.club_id, rows)
                if s.player_key == player_key}
    history = [(card, by_match[card["id"]]) for card in _match_cards(ctx, rows) if card["id"] in by_match]
    return ctx.page(request, "app/player.html", active="players", player=summary, radar=radar,
                    points=insights.radar_points(radar["axes"]), history=history[:15])


@router.get("/comparar")
def compare(request: Request, a: str = "", b: str = "", ctx: Ctx = Depends(viewer)):
    rows = counted_rows(ctx.db, ctx.scope)
    items = sorted(analytics.player_aggregates(ctx.db, ctx.scope.club_id, rows),
                   key=lambda p: p["playername"].casefold())
    by_key = {p["player_key"]: p for p in items}
    pair = [by_key[k] for k in (a, b) if k in by_key]
    radars = [insights.radar(ctx.db, ctx.scope.club_id, rows, p["player_key"]) for p in pair]
    return ctx.page(request, "app/compare.html", active="compare", players=items, pair=pair,
                    radars=radars, points=[insights.radar_points(r["axes"]) for r in radars],
                    a=a, b=b)


@router.get("/totw")
def team_of_week(request: Request, ctx: Ctx = Depends(viewer)):
    data = insights.totw(ctx.db, ctx.scope.club_id, counted_rows(ctx.db, ctx.scope))
    return ctx.page(request, "app/totw.html", active="totw", totw=data)


@router.get("/entrosamento")
def chemistry(request: Request, ctx: Ctx = Depends(viewer)):
    data = insights.chemistry(ctx.db, ctx.scope.club_id, counted_rows(ctx.db, ctx.scope))
    return ctx.page(request, "app/chemistry.html", active="chemistry", data=data)


@router.get("/adversarios")
def opponents(request: Request, id: str = "", ctx: Ctx = Depends(viewer)):
    rows = counted_rows(ctx.db, ctx.scope)
    names = _names(ctx, rows)
    counts: dict[str, int] = {}
    for _cm, m in rows:
        other = analytics.opponent_id(m, ctx.scope.club_id)
        counts[other] = counts.get(other, 0) + 1
    options = sorted(((cid, names.get(cid, cid), n) for cid, n in counts.items()), key=lambda x: x[1].casefold())
    dossier = None
    if id in counts:
        dossier = {
            "name": names.get(id, id), "id": id,
            "h2h": analytics.h2h_summary(rows, ctx.scope.club_id, id),
            "threats": insights.opponent_threats(ctx.db, id),
            "official": analytics.official_summary(_overall(ctx, id), {id: names.get(id, id)}),
        }
    return ctx.page(request, "app/opponents.html", active="opponents", options=options, dossier=dossier)


@router.post("/adversarios/{opponent_id}/atualizar")
def refresh_opponent(opponent_id: str, request: Request, ctx: Ctx = Depends(owner)):
    from app.core.ea_public_cache import make_client
    from app.worker.ingestor import sync_club_profile

    limit(request, "sync", str(ctx.user.id))
    faced = any(analytics.opponent_id(m, ctx.scope.club_id) == opponent_id
                for _, m in counted_rows(ctx.db, ctx.scope))
    if not faced:
        raise HTTPException(404, "Adversário não encontrado.")
    message = "Temporada do adversário atualizada."
    try:
        sync_club_profile(opponent_id, ctx.db, make_client(ctx.scope.platform), platform=ctx.scope.platform)
        ctx.db.commit()
    except Exception:  # noqa: BLE001 - rede
        ctx.db.rollback()
        message = "A EA não respondeu. Tente mais tarde."
    return redirect(f"/adversarios?id={quote(opponent_id)}&msg={quote(message)}")


@router.get("/analise")
def analysis(request: Request, ctx: Ctx = Depends(viewer)):
    filters = MatchFilters.from_query(request.query_params)
    rows = counted_rows(ctx.db, ctx.scope, filters)
    items = analytics.player_aggregates(ctx.db, ctx.scope.club_id, rows)
    profile = analytics.team_profile(ctx.db, ctx.scope.club_id, rows, items)
    totals = sorted(
        ((analytics.METRIC_LABELS.get(k, k), v) for k, v in (profile.get("totals") or {}).items() if v),
        key=lambda x: -x[1])[:16]
    return ctx.page(request, "app/analysis.html", active="analysis",
                    local=analytics.local_summary(rows), totals=totals,
                    sessions=analytics.session_reports(ctx.db, ctx.scope.club_id, rows)[:12],
                    tipo=filters.match_type or "")


# ── Campeonatos ──────────────────────────────────────────────────────────


def _champ(ctx: Ctx, championship_id: int) -> Championship:
    row = ctx.db.get(Championship, championship_id)
    if row is None or row.tracked_id != ctx.scope.tracked_id:
        raise HTTPException(404, "Campeonato não encontrado.")
    return row


def _champ_rows(ctx: Ctx, championship_id: int, rows: list) -> list:
    ids = {c.match_id for c in ctx.db.query(Classification).filter(
        Classification.tracked_id == ctx.scope.tracked_id,
        Classification.championship_id == championship_id)}
    return [(cm, m) for cm, m in rows if m.match_id in ids]


@router.get("/campeonatos")
def championships(request: Request, ctx: Ctx = Depends(viewer)):
    items = []
    if ctx.scope.tracked_id:
        rows = counted_rows(ctx.db, ctx.scope)
        for champ in ctx.db.query(Championship).filter(
                Championship.tracked_id == ctx.scope.tracked_id).order_by(Championship.id.desc()):
            items.append((champ, build_campaign(_champ_rows(ctx, champ.id, rows))))
    return ctx.page(request, "app/championships.html", active="championships", items=items)


@router.post("/campeonatos")
def create_championship(name: str = Form(...), ctx: Ctx = Depends(owner)):
    name = name.strip()[:80]
    if not name:
        return redirect("/campeonatos?erro=" + quote("Dê um nome ao campeonato."))
    champ = Championship(name=name, tracked_id=ctx.scope.tracked_id, format="league",
                         status="active", created_at=now_iso(), updated_at=now_iso())
    ctx.db.add(champ)
    ctx.db.commit()
    return redirect(f"/campeonatos/{champ.id}")


@router.get("/campeonatos/{championship_id}")
def championship(championship_id: int, request: Request, ctx: Ctx = Depends(owner)):
    champ = _champ(ctx, championship_id)
    rows = _champ_rows(ctx, champ.id, counted_rows(ctx.db, ctx.scope))
    return ctx.page(request, "app/championship.html", active="championships", champ=champ,
                    campaign=build_campaign(rows), matches=_match_cards(ctx, rows),
                    top=analytics.player_aggregates(ctx.db, ctx.scope.club_id, rows)[:8])


@router.post("/campeonatos/{championship_id}/{action}")
def championship_action(championship_id: int, action: str, name: str = Form(""), ctx: Ctx = Depends(owner)):
    champ = _champ(ctx, championship_id)
    if action == "excluir":
        ctx.db.query(Classification).filter(
            Classification.tracked_id == ctx.scope.tracked_id,
            Classification.championship_id == champ.id).delete()
        ctx.db.delete(champ)
        ctx.db.commit()
        return redirect("/campeonatos?msg=" + quote("Campeonato excluído."))
    if action == "renomear" and name.strip():
        champ.name = name.strip()[:80]
    elif action == "arquivar":
        champ.status = "archived" if champ.status != "archived" else "active"
    champ.updated_at = now_iso()
    ctx.db.commit()
    return redirect(f"/campeonatos/{champ.id}")


# ── Compartilhar, imagens e exportação ──────────────────────────────────


@router.get("/compartilhar")
def share(request: Request, ctx: Ctx = Depends(owner)):
    base = public_url(request)
    tracked = ctx.scope.tracked
    rows = counted_rows(ctx.db, ctx.scope)
    return ctx.page(
        request, "app/share.html", active="share",
        share_url=f"{base}/p/{tracked.share_token}" if tracked.share_token else None,
        overlay_url=f"{base}/obs/{tracked.overlay_token}" if tracked.overlay_token else None,
        recent=_match_cards(ctx, rows[:5]))


@router.post("/compartilhar/{kind}/{action}")
def share_toggle(kind: str, action: str, ctx: Ctx = Depends(owner)):
    field = {"link": "share_token", "overlay": "overlay_token"}.get(kind)
    if not field or action not in ("ativar", "desativar"):
        raise HTTPException(404)
    setattr(ctx.scope.tracked, field, secrets.token_urlsafe(18) if action == "ativar" else None)
    ctx.db.commit()
    if action == "ativar":
        track(ctx.db, f"share_{kind}", ctx.user.id)
    return redirect("/compartilhar")


@router.get("/imagens/{kind}.png")
def image(kind: str, request: Request, formato: str = "feed", partida: str = "", ctx: Ctx = Depends(owner)):
    rows = counted_rows(ctx.db, ctx.scope)
    site = public_url(request).split("://", 1)[-1]
    size = (1080, 1920) if formato == "story" else (1080, 1080)
    if kind == "totw":
        data = insights.totw(ctx.db, ctx.scope.club_id, rows)
        if not data["ready"]:
            raise HTTPException(404, "Ainda não há jogos suficientes.")
        content = totw_card(ctx.scope.name, data, size, site)
    else:
        row = next((r for r in rows if r[1].match_id == partida), rows[0] if rows else None)
        if row is None:
            raise HTTPException(404, "Ainda não há partidas.")
        card = _match_cards(ctx, [row])[0]
        if kind == "resultado":
            content = result_card(ctx.scope.name, card, size, site)
        elif kind == "craque":
            stats = [s for s in insights.team_stats(ctx.db, ctx.scope.club_id, [row]) if s.rating]
            if not stats:
                raise HTTPException(404, "A EA não informou notas nesta partida.")
            content = star_card(ctx.scope.name, card, max(stats, key=lambda s: s.rating), size, site)
        else:
            raise HTTPException(404)
    track(ctx.db, "share_image", ctx.user.id)
    return Response(content, media_type="image/png", headers={
        "Content-Disposition": f'inline; filename="upzin-{kind}-{formato}.png"',
        "Cache-Control": "private, no-store"})


def _csv(rows: list[list], filename: str) -> Response:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    for row in rows:
        # impede fórmulas maliciosas ao abrir no Excel
        writer.writerow([f"'{v}" if isinstance(v, str) and v[:1] in "=+-@" else v for v in row])
    return Response(buffer.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/exportar/partidas.csv")
def export_matches(ctx: Ctx = Depends(owner)) -> Response:
    rows = all_rows(ctx.db, ctx.scope)
    data = [["match_id", "data_utc", "adversario", "gols_pro", "gols_contra", "resultado", "tipo", "situacao"]]
    data += [[c["id"], c["played_at"], c["opponent"], c["goals_for"], c["goals_against"],
              c["letter"], c["type"], c["status"]] for c in _match_cards(ctx, rows)]
    return _csv(data, f"upzin_{ctx.scope.club_id}_partidas.csv")


@router.get("/exportar/jogadores.csv")
def export_players(ctx: Ctx = Depends(owner)) -> Response:
    rows = counted_rows(ctx.db, ctx.scope)
    dates = {m.match_id: m.played_at for _, m in rows}
    data = [["match_id", "data_utc", "jogador", "posicao", "nota", "gols", "assistencias",
             "chutes", "passes", "passes_tentados", "desarmes", "defesas"]]
    data += [[s.match_id, dates[s.match_id], s.playername, position_group(s.position), s.rating,
              s.goals, s.assists, s.shots, s.passes_made, s.pass_attempts, s.tackles_made, s.saves]
             for s in insights.team_stats(ctx.db, ctx.scope.club_id, rows)]
    return _csv(data, f"upzin_{ctx.scope.club_id}_jogadores.csv")


for _old, _new in (("/revisao", "/partidas?filtro=revisar"), ("/h2h", "/adversarios"),
                   ("/telemetria", "/analise"), ("/status", "/dashboard")):
    router.add_api_route(_old, lambda target=_new: redirect(target), methods=["GET"])
