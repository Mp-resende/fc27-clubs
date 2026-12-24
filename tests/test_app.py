"""Fluxos do site: isolamento entre contas, segurança, cobrança desligada."""

from __future__ import annotations

import copy
import io
import json
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.deps import get_db
from app.api.main import app
from app.core import ea_public_cache
from app.core.web import reset_limits, sha256
from app.db import migrate
from app.db.models import MatchEvidence, PasswordReset, TrackedClub, User
from app.worker import collect
from app.worker.ingestor import ingest

MINE, RIVAL = "900001", "999999"
PASSWORD = "senha-de-teste-123"


class FakeEA:
    """Responde como a EA; nenhum teste usa a rede."""

    def __init__(self, raws: list[dict], fail: bool = False) -> None:
        self.raws, self.fail = raws, fail

    def get_club_matches(self, club_id, match_type, count=10):
        if self.fail:
            raise ConnectionError("fora do ar")
        if match_type != "friendlyMatch":
            return []
        return [r for r in self.raws if str(club_id) in r["clubs"]]

    def search_club_by_name(self, name, all_columns=False):
        if self.fail:
            raise ConnectionError("fora do ar")
        if "teste" not in name.lower():
            return []
        return [{"clubId": MINE, "clubName": "Time Teste", "currentDivision": "3",
                 "wins": "1", "ties": "0", "losses": "0", "gamesPlayed": "1", "clubInfo": {}}]

    def get_club_overall_stats(self, club_id):
        return [{"wins": "5", "ties": "1", "losses": "2", "gamesPlayed": "8", "skillRating": "1500"}]

    def get_club_details(self, club_id):
        return {}


def _raws(sample: dict) -> list[dict]:
    raws = []
    for index in range(4):
        raw = copy.deepcopy(sample)
        raw["matchId"] = str(1_000_000_000_001 + index)
        raw["timestamp"] = int(time.time()) - 3600 * (index + 1)
        raws.append(raw)
    return raws


@pytest.fixture()
def raws(sample_match_raw):
    return _raws(sample_match_raw)


@pytest.fixture()
def factory(tmp_path, raws, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'app.db'}", connect_args={"check_same_thread": False})
    migrate.upgrade(engine)
    sessions = sessionmaker(bind=engine, autoflush=False)
    fake = FakeEA(raws)
    monkeypatch.setattr(ea_public_cache, "make_client", lambda platform: fake)
    monkeypatch.setattr(collect, "make_client", lambda platform: fake)
    ea_public_cache._CACHE.clear()
    reset_limits()

    def override():
        with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = override
    with sessions() as db:
        ingest(MINE, db, fake, "test", platform="common-gen5")
    sessions.fake = fake
    yield sessions
    app.dependency_overrides.clear()
    engine.dispose()


def _client() -> TestClient:
    return TestClient(app, follow_redirects=False)


def _post(client: TestClient, url: str, data: dict | None = None, **kwargs):
    if "csrf" not in client.cookies:
        client.get("/termos")
    return client.post(url, data={"csrf_token": client.cookies["csrf"], **(data or {})}, **kwargs)


def _account(email: str, club_id: str) -> TestClient:
    client = _client()
    response = _post(client, "/cadastro", {
        "email": email, "password": PASSWORD, "aceite": "1", "club_id": club_id, "platform": "common-gen5"})
    assert response.status_code == 303 and response.headers["location"].startswith("/dashboard")
    return client


def _match_id(raws) -> str:
    return raws[0]["matchId"]


def test_captain_path_from_search_to_shared_link(factory, raws):
    visitor = _client()
    assert "Time Teste" in visitor.get("/scouts?q=teste").text
    preview = visitor.get(f"/clube/common-gen5/{MINE}").text
    assert "Time Teste" in preview and f"clube={MINE}" in preview

    captain = _account("capitao@teste.test", MINE)
    dashboard = captain.get("/dashboard")
    assert dashboard.status_code == 200 and "Time Teste" in dashboard.text
    assert "demonstração" not in dashboard.text

    assert _post(captain, "/compartilhar/link/ativar").status_code == 303
    with factory() as db:
        token = db.query(TrackedClub).one().share_token
    shared = _client().get(f"/p/{token}")
    assert shared.status_code == 200 and f"/p/{token}/og.png" in shared.text
    assert _client().get(f"/p/{token}/og.png").headers["content-type"] == "image/png"
    _post(captain, "/compartilhar/link/desativar")
    assert _client().get(f"/p/{token}").status_code == 404


@pytest.mark.parametrize("url", [
    "/dashboard", "/partidas", "/partidas?filtro=revisar", "/jogadores", "/comparar", "/totw",
    "/entrosamento", "/adversarios", f"/adversarios?id={RIVAL}", "/analise", "/campeonatos",
    "/compartilhar", "/conta", "/meus-clubes", "/conta/exportar",
    "/exportar/partidas.csv", "/exportar/jogadores.csv",
])
def test_pages_render(factory, url):
    assert _account("a@teste.test", MINE).get(url).status_code == 200


def test_player_pages_images_and_overlay(factory, raws):
    captain = _account("a@teste.test", MINE)
    listing = captain.get("/jogadores").text
    key = listing.split('href="/jogadores/')[1].split('"')[0]
    assert "Radar" in captain.get(f"/jogadores/{key}").text
    assert captain.get(f"/comparar?a={key}&b={key}").status_code == 200
    for kind in ("resultado", "craque", "totw"):
        for formato, height in (("feed", 1080), ("story", 1920)):
            response = captain.get(f"/imagens/{kind}.png?formato={formato}")
            assert response.status_code == 200, (kind, response.text)
            assert Image.open(io.BytesIO(response.content)).size == (1080, height)
    _post(captain, "/compartilhar/overlay/ativar")
    with factory() as db:
        token = db.query(TrackedClub).one().overlay_token
    assert "Time Teste" in _client().get(f"/obs/{token}").text


def test_two_accounts_never_see_or_change_each_others_data(factory, raws):
    ana, bia = _account("ana@teste.test", MINE), _account("bia@teste.test", RIVAL)
    match = _match_id(raws)
    original = bia.get(f"/partidas/{match}").text
    assert "1–3" in original

    assert _post(ana, f"/partidas/{match}/acao",
                 {"acao": "placar", "goals_for": "9", "goals_against": "0"}).status_code == 303
    assert "9–0" in ana.get(f"/partidas/{match}").text
    assert "1–3" in bia.get(f"/partidas/{match}").text
    assert _client().get(f"/partidas/{match}").status_code == 303  # sem conta, nada

    created = _post(ana, "/campeonatos", {"name": "Copa da Ana"})
    url = created.headers["location"]
    champ_id = url.rsplit("/", 1)[-1]
    assert bia.get(url).status_code == 404
    assert _post(bia, f"{url}/excluir").status_code == 404
    assert "Copa da Ana" not in bia.get("/campeonatos").text
    assert _post(bia, f"/partidas/{match}/acao",
                 {"acao": "campeonato", "championship_id": champ_id}).status_code == 404

    png = io.BytesIO()
    Image.new("RGB", (40, 40)).save(png, "PNG")
    assert _post(ana, f"/partidas/{match}/print",
                 files={"file": ("p.png", png.getvalue(), "image/png")}).status_code == 303
    with factory() as db:
        evidence = db.query(MatchEvidence).one().id
        ana_club = db.query(TrackedClub).filter(TrackedClub.club_id == MINE).one().id
    assert ana.get(f"/evidencias/{evidence}").status_code == 200
    assert bia.get(f"/evidencias/{evidence}").status_code == 404
    assert _client().get(f"/evidencias/{evidence}").status_code == 303

    assert _post(bia, "/clube-ativo", {"tracked_id": str(ana_club)}).status_code == 404
    assert _post(bia, f"/meus-clubes/remover/{ana_club}").status_code == 404
    assert "Copa da Ana" not in bia.get("/conta/exportar").text


def test_anonymous_cannot_write_or_read_private_data(factory, raws):
    visitor, match = _client(), _match_id(raws)
    for url in ("/dashboard", "/partidas", "/jogadores", "/totw"):
        assert visitor.get(url).headers["location"].startswith("/login"), url
    for url in ("/conta", "/meus-clubes", "/compartilhar", "/exportar/partidas.csv", "/imagens/totw.png"):
        assert visitor.get(url).status_code == 303, url
    assert _post(visitor, f"/partidas/{match}/acao", {"acao": "anular"}).headers["location"].startswith("/login")
    assert _post(visitor, "/sincronizar").headers["location"].startswith("/login")
    for url in ("/api/v1/analytics/totw", "/api/v1/search/suggest?q=st"):
        assert visitor.get(url).status_code == 401
    for url in ("/tarefas/backup",):
        assert visitor.get(url).status_code == 401
    assert visitor.post("/tarefas/coletar").status_code == 401
    for gone in ("/api/v1/matches", "/api/v1/ingest/runs", "/api/v1/championships"):
        assert visitor.get(gone).status_code == 404


def test_billing_is_off(factory):
    captain = _account("a@teste.test", MINE)
    assert captain.get("/planos").status_code == 404
    assert captain.post("/api/v1/payments/webhook", json={}).status_code == 404
    assert captain.post("/api/v1/payments/create-pix", json={}).status_code == 404
    for url in ("/", "/scouts", "/dashboard", "/conta", "/termos", "/partidas"):
        text = _client().get(url).text if url in ("/", "/scouts") else captain.get(url).text
        assert "R$ 39" not in text and "/planos" not in text and "Plano Pro" not in text, url


def test_post_without_csrf_is_refused(factory):
    client = _client()
    assert client.post("/login", data={"email": "a@b.co", "password": "x"}).status_code == 403
    assert client.post("/cadastro", data={"email": "a@b.co", "password": PASSWORD}).status_code == 403


def test_rate_limits(factory):
    client = _client()
    codes = [_post(client, "/login", {"email": "a@b.co", "password": "errada"}).status_code for _ in range(12)]
    assert codes[0] == 401 and codes[-1] == 429
    codes = [_post(client, "/cadastro", {"email": "x", "password": "y"}).status_code for _ in range(7)]
    assert codes[-1] == 429


def test_signup_requires_terms(factory):
    response = _post(_client(), "/cadastro", {"email": "c@teste.test", "password": PASSWORD})
    assert response.status_code == 400 and "aceite" in response.text


def test_password_reset_is_single_use(factory, monkeypatch):
    from app.dashboard import account

    sent: list[str] = []
    monkeypatch.setattr(account, "email_enabled", lambda: True)
    monkeypatch.setattr(account, "send_email", lambda to, subject, text: sent.append(text))
    old_session = _account("a@teste.test", MINE)
    client = _client()
    known = _post(client, "/recuperar-senha", {"email": "a@teste.test"}).text
    unknown = _post(client, "/recuperar-senha", {"email": "ninguem@teste.test"}).text
    assert known == unknown and len(sent) == 1
    path = "/redefinir/" + sent[0].split("/redefinir/")[1].split()[0]
    assert client.get(path).status_code == 200
    assert _post(client, path, {"password": "outra-senha-456"}).status_code == 303
    assert client.get(path).headers["location"].startswith("/recuperar-senha")
    assert old_session.get("/conta").status_code == 303  # sessões antigas caem
    assert _post(client, "/login", {"email": "a@teste.test", "password": "outra-senha-456"}).status_code == 303


def test_expired_reset_link_is_refused(factory):
    _account("a@teste.test", MINE)
    with factory() as db:
        db.add(PasswordReset(token_hash=sha256("velho"), user_id=db.query(User).one().id,
                             expires_at="2000-01-01T00:00:00Z"))
        db.commit()
    assert _client().get("/redefinir/velho").status_code == 303


def test_account_export_and_deletion(factory, raws):
    captain = _account("a@teste.test", MINE)
    _post(captain, f"/partidas/{_match_id(raws)}/acao", {"acao": "anular"})
    export = json.loads(captain.get("/conta/exportar").text)
    assert export["conta"]["email"] == "a@teste.test" and len(export["revisoes"]) == 1
    assert "password" not in json.dumps(export)
    assert _post(captain, "/conta/excluir", {"password": "errada-123"}).headers["location"].startswith("/conta")
    assert _post(captain, "/conta/excluir", {"password": PASSWORD}).status_code == 303
    with factory() as db:
        assert db.query(User).count() == 0 and db.query(TrackedClub).count() == 0
    assert len(_client().get("/partidas").text) > 0


def test_api_key_scopes_the_bot_to_its_team(factory, raws):
    captain = _account("a@teste.test", MINE)
    page = _post(captain, "/conta/chave").text
    key = page.split('value="upz_')[1].split('"')[0]
    bot, auth = _client(), {"Authorization": f"Bearer upz_{key}"}
    players = bot.get("/api/v1/search/suggest?q=Striker&type=players", headers=auth).json()
    assert players and players[0]["label"].startswith("Striker")
    pid = players[0]["id"]
    assert bot.get(f"/api/v1/players/{pid}/profile", headers=auth).status_code == 200
    others = bot.get("/api/v1/search/suggest?q=Mid&type=players", headers=auth).json()
    compare = bot.get(f"/api/v1/players/compare?vs={pid},{others[0]['id']}", headers=auth).json()
    assert compare["player_a"] and compare["player_b"]
    assert "starting_eleven" in bot.get("/api/v1/analytics/totw", headers=auth).json()
    assert bot.get(f"/api/v1/clubs/{MINE}/lineups", headers=auth).json()["club_name"]
    assert bot.get("/api/v1/clubs/active/lineups", headers=auth).json()["club_id"] == MINE
    assert bot.get(f"/api/v1/clubs/{RIVAL}/lineups", headers=auth).status_code == 404


def test_ea_down_keeps_saved_data_and_backs_off(factory):
    captain = _account("a@teste.test", MINE)
    factory.fake.fail = True
    ea_public_cache._CACHE.clear()
    assert "não respondeu" in _client().get("/scouts?q=outro").text
    with factory() as db:
        state = collect.sync_state(db, MINE, "common-gen5")
        state.next_attempt_at = None
        db.commit()
        assert collect.collect_club(db, MINE, "common-gen5") == "error"
        state = collect.sync_state(db, MINE, "common-gen5")
        assert state.failures == 1 and state.last_success_at
        assert collect.collect_club(db, MINE, "common-gen5") == "wait"
    assert "3–1" in captain.get("/partidas").text


def test_health_reports_db_and_collection(factory):
    body = _client().get("/health").json()
    assert body["db"] == "ok" and body["coleta"]["clubs"] == 0  # nenhum time sem conta


def test_video_link_only_youtube_or_twitch(factory, raws):
    captain, match = _account("a@teste.test", MINE), _match_id(raws)
    for bad in ("http://youtube.com/x", "https://evil.example/x", "javascript:alert(1)",
                "https://youtube.com@evil.example/x"):
        location = _post(captain, f"/partidas/{match}/acao", {"acao": "video", "video_url": bad})
        assert "erro=" in location.headers["location"], bad
    _post(captain, f"/partidas/{match}/acao", {"acao": "video", "video_url": "https://youtu.be/abc"})
    assert "https://youtu.be/abc" in captain.get(f"/partidas/{match}").text


def test_result_letters_are_portuguese(factory, raws):
    captain = _account("a@teste.test", MINE)
    match = _match_id(raws)
    for score, letter in ((("2", "0"), "V"), (("1", "1"), "E"), (("0", "2"), "D")):
        _post(captain, f"/partidas/{match}/acao",
              {"acao": "placar", "goals_for": score[0], "goals_against": score[1]})
        row = captain.get("/partidas").text.split(f'href="/partidas/{match}"')[1].split("</a>")[0]
        assert f'badge-{letter}">{letter}<' in row, score
