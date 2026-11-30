"""Travas de banco: cada teste segura o estado em outra transação.

Padrão: a "primeira operação" muda o estado e fica aberta (sem confirmar). O teste
identifica os backends das operações e só libera a primeira transação depois de
observar no PostgreSQL que a segunda está bloqueada por ela. Sem a trava, a
operação testada decide com o estado antigo ou tenta gravar o mesmo registro.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from io import BytesIO
from threading import Event
from time import monotonic, sleep

import pytest
from openpyxl import Workbook
from sqlalchemy import text, update

from app.bets.service import stage_delete_bet
from app.core.numbers import draw_parameters
from app.draws.downloading import DEFAULT_RESULTS_SOURCE_URL
from app.draws.importing import IMPORT_ADVISORY_LOCK_KEY, import_results_from_xlsx
from app.extensions import db
from app.models import Config, Draw, GeneratedBet, User, UserConfig
from app.settings.service import update_generation_values, update_results_source_url

pytestmark = pytest.mark.banco

CONCURSO = 54321
APOSTA = "37,41,43,47,53,59"
DONO = "travas_dono"


def _planilha() -> BytesIO:
    pasta = Workbook()
    folha = pasta.active
    folha.append(["Concurso", "Data Sorteio", "Bola 1", "Bola 2", "Bola 3", "Bola 4", "Bola 5", "Bola 6"])
    folha.append([CONCURSO, "01/08/2026", 1, 2, 3, 4, 5, 6])
    fluxo = BytesIO()
    pasta.save(fluxo)
    pasta.close()
    fluxo.seek(0)
    return fluxo


@pytest.fixture
def aplicacao(app_com_banco):
    def limpar():
        with app_com_banco.app_context():
            db.session.rollback()
            db.session.execute(
                text("TRUNCATE draws, config, generated_bets, user_config RESTART IDENTITY CASCADE")
            )
            User.query.filter_by(username=DONO).delete()
            db.session.commit()

    limpar()
    yield app_com_banco
    limpar()


@pytest.fixture
def dono_id(aplicacao):
    """Conta dona das apostas e dos padrões de geração destes testes."""
    with aplicacao.app_context():
        dono = User(username=DONO, role="operador", is_active_user=True)
        dono.set_password("senha-sintetica-de-teste")
        db.session.add(dono)
        db.session.commit()
        return dono.id


def _com_primeira_operacao_aberta(aplicacao, testada, mexer_no_estado):
    """Roda `testada` enquanto `mexer_no_estado()` segura o estado; devolve (resultado, erro) da testada."""
    preparada, liberar = Event(), Event()
    segunda_iniciada, segunda_finalizada = Event(), Event()
    backends = {}

    def primeira():
        with aplicacao.app_context():
            try:
                mexer_no_estado()
                backends["primeira"] = db.session.execute(text("SELECT pg_backend_pid()")).scalar_one()
                preparada.set()
                assert liberar.wait(timeout=10)
                db.session.commit()
            finally:
                db.session.remove()

    def segunda():
        with aplicacao.app_context():
            try:
                backends["segunda"] = db.session.execute(text("SELECT pg_backend_pid()")).scalar_one()
                segunda_iniciada.set()
                resultado = testada()
                db.session.commit()
                return resultado, None
            except Exception as erro:  # noqa: BLE001 - o teste confere o tipo
                db.session.rollback()
                return None, erro
            finally:
                segunda_finalizada.set()
                db.session.remove()

    def segunda_esta_bloqueada() -> bool:
        prazo = monotonic() + 10
        with aplicacao.app_context(), db.engine.connect() as monitor:
            while monotonic() < prazo:
                if segunda_finalizada.is_set():
                    return False
                bloqueadores = monitor.execute(
                    text("SELECT pg_blocking_pids(:pid)"), {"pid": backends["segunda"]}
                ).scalar_one()
                if backends["primeira"] in bloqueadores:
                    return True
                sleep(0.01)
        return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(primeira)
        assert preparada.wait(timeout=10)
        b = pool.submit(segunda)
        try:
            assert segunda_iniciada.wait(timeout=10)
            # Confirma no PostgreSQL que a segunda sessão espera pela primeira;
            # tempo decorrido sozinho não prova que ela chegou à trava.
            assert segunda_esta_bloqueada()
        finally:
            liberar.set()
        a.result(timeout=10)
        return b.result(timeout=20)


def _importar():
    return import_results_from_xlsx(_planilha())


def test_importacao_espera_a_outra_importacao_e_nao_repete_o_concurso(aplicacao):
    def outra_importacao_em_andamento():
        db.session.execute(text(f"SELECT pg_advisory_xact_lock({IMPORT_ADVISORY_LOCK_KEY})"))
        _inserir_o_concurso()

    resultado, erro = _com_primeira_operacao_aberta(aplicacao, _importar, outra_importacao_em_andamento)

    assert erro is None
    assert resultado == {"imported": 0, "updated": 0, "ignored": 1}
    with aplicacao.app_context():
        assert Draw.query.filter_by(contest=CONCURSO).count() == 1


def _inserir_o_concurso():
    numeros = [1, 2, 3, 4, 5, 6]
    derivados = draw_parameters(numeros)
    db.session.add(
        Draw(
            contest=CONCURSO,
            draw_date=date(2026, 8, 1),
            **{f"n{i}": n for i, n in enumerate(numeros, start=1)},
            total_sum=derivados["total_sum"],
            even_count=derivados["even_count"],
            consecutive_count=derivados["consecutive_count"],
        )
    )
    db.session.flush()


def test_importacao_espera_a_linha_do_concurso_e_decide_sobre_o_estado_novo(aplicacao):
    with aplicacao.app_context():
        assert _importar() == {"imported": 1, "updated": 0, "ignored": 0}

    def outra_transacao_muda_a_data():
        db.session.execute(update(Draw).where(Draw.contest == CONCURSO).values(draw_date=date(2026, 7, 1)))

    resultado, erro = _com_primeira_operacao_aberta(aplicacao, _importar, outra_transacao_muda_a_data)

    assert erro is None
    assert resultado == {"imported": 0, "updated": 1, "ignored": 0}
    with aplicacao.app_context():
        assert Draw.query.filter_by(contest=CONCURSO).one().draw_date == date(2026, 8, 1)


def test_primeiro_salvamento_do_endereco_espera_o_outro_e_atualiza_em_vez_de_inserir(aplicacao):
    primeiro, segundo = f"{DEFAULT_RESULTS_SOURCE_URL}?v=1", f"{DEFAULT_RESULTS_SOURCE_URL}?v=2"
    resultado, erro = _com_primeira_operacao_aberta(
        aplicacao,
        lambda: update_results_source_url(segundo),
        lambda: update_results_source_url(primeiro, commit=False),
    )

    assert erro is None
    assert resultado == segundo
    with aplicacao.app_context():
        assert Config.query.filter_by(key="results_source_url").one().value == segundo


def _padrao(user_id: int, chave: str) -> str:
    return db.session.get(UserConfig, (user_id, chave)).value


def test_primeiro_salvamento_dos_padroes_da_conta_espera_o_outro_e_atualiza(aplicacao, dono_id):
    # Os dois primeiros salvamentos da mesma conta disputam o mesmo INSERT; o
    # `ON CONFLICT` faz o segundo esperar o primeiro e atualizar, sem erro.
    resultado, erro = _com_primeira_operacao_aberta(
        aplicacao,
        lambda: update_generation_values(dono_id, {"bet_quantity": "8"}),
        lambda: update_generation_values(dono_id, {"bet_quantity": "7"}, commit=False),
    )

    assert erro is None
    assert resultado["bet_quantity"] == "8"
    with aplicacao.app_context():
        assert _padrao(dono_id, "bet_quantity") == "8"


def test_salvamento_dos_padroes_espera_a_gravacao_em_andamento_das_linhas_existentes(
    aplicacao, dono_id
):
    with aplicacao.app_context():
        update_generation_values(dono_id, {"bet_quantity": "6"})

    def outra_transacao_grava_a_linha():
        db.session.execute(
            update(UserConfig)
            .where(UserConfig.user_id == dono_id, UserConfig.key == "generation_amount")
            .values(value="9")
        )

    _, erro = _com_primeira_operacao_aberta(
        aplicacao,
        lambda: update_generation_values(dono_id, {"bet_quantity": "8", "generation_amount": "4"}),
        outra_transacao_grava_a_linha,
    )

    assert erro is None
    with aplicacao.app_context():
        assert _padrao(dono_id, "generation_amount") == "4"
        assert _padrao(dono_id, "bet_quantity") == "8"


def test_excluir_aposta_ja_excluida_por_outra_transacao_e_recusado(aplicacao, dono_id):
    with aplicacao.app_context():
        aposta = GeneratedBet(owner_id=dono_id, quantity=6, numbers_csv=APOSTA, score=0)
        db.session.add(aposta)
        db.session.commit()
        aposta_id = aposta.id

    def outra_transacao_exclui():
        db.session.delete(db.session.get(GeneratedBet, aposta_id))
        db.session.flush()

    _, erro = _com_primeira_operacao_aberta(
        aplicacao, lambda: stage_delete_bet(aposta_id, dono_id), outra_transacao_exclui
    )

    assert isinstance(erro, RuntimeError)
    with aplicacao.app_context():
        assert GeneratedBet.query.count() == 0
