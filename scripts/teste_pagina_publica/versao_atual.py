"""Parte A: a versão do `fli` que o robô usa hoje recebe mesmo o erro 13?

Faz no máximo 2 consultas, uma por endpoint, e registra só o código HTTP, o
código de erro da resposta e se veio dado. Erro 13 NÃO para o teste: é o que
queremos confirmar. Bloqueio de verdade para tudo, Parte B incluída (o passo
seguinte do workflow não roda depois de uma saída diferente de zero).
"""
import json
import sys
import time

from comum import (
    ClienteContado,
    ParadaDoTeste,
    conferir_versao,
    diagnostico,
    nova_sessao,
    registrar,
    registrar_parada,
)

COMMIT = "121d34fea056dc513258958c4262cb5a4cc033c1"  # o mesmo de requirements.txt
LIMITE_DE_CONSULTAS = 2
PAUSA_SEGUNDOS = 10
ORIGEM, DESTINO = "GIG", "BSB"
DATA_DO_VOO = "2027-07-30"
BLOCO = ("2027-07-02", "2027-08-31")


def ler_resposta(texto: str) -> dict | None:
    """{'codigo_erro', 'com_dados'} de uma resposta `wrb.fr`; None se o corpo
    nem tem esse formato (página HTML no lugar da resposta).

    A recusa do Google chega como HTTP 200 com
    `["wrb.fr", null, null, null, null, [13]]`; a versão atual do `fli` lê
    isso como "nenhum voo"."""
    decodificador = json.JSONDecoder()
    codigo, com_dados, achou = None, False, False
    posicao = texto.find("[")
    while posicao != -1:
        try:
            bloco, fim = decodificador.raw_decode(texto, posicao)
        except ValueError:
            posicao = texto.find("\n[", posicao + 1)
            posicao = posicao + 1 if posicao != -1 else -1
            continue
        for linha in bloco:
            if not isinstance(linha, list) or not linha or linha[0] != "wrb.fr":
                continue
            achou = True
            if len(linha) > 2 and isinstance(linha[2], str) and linha[2]:
                com_dados = True
            elif len(linha) > 5 and isinstance(linha[5], list) and linha[5] and codigo is None:
                codigo = linha[5][0]
        posicao = texto.find("[", fim)
    return {"codigo_erro": codigo, "com_dados": com_dados} if achou else None


def buscar_voos(cliente) -> None:
    from fli.models import Airport, FlightSearchFilters, FlightSegment, PassengerInfo, SeatType, TripType
    from fli.search.flights import SearchFlights

    busca = SearchFlights()
    busca.client = cliente
    busca.search(FlightSearchFilters(
        trip_type=TripType.ONE_WAY,
        passenger_info=PassengerInfo(adults=1),
        flight_segments=[FlightSegment(
            departure_airport=[[Airport[ORIGEM], 0]], arrival_airport=[[Airport[DESTINO], 0]],
            travel_date=DATA_DO_VOO,
        )],
        seat_type=SeatType.ECONOMY,
    ), currency="BRL", language="pt-BR", country="BR")


def buscar_calendario(cliente) -> None:
    from fli.models import Airport, DateSearchFilters, FlightSegment, PassengerInfo, SeatType, TripType
    from fli.search.dates import SearchDates

    busca = SearchDates()
    busca.client = cliente
    busca.search(DateSearchFilters(
        trip_type=TripType.ONE_WAY,
        passenger_info=PassengerInfo(adults=1),
        flight_segments=[FlightSegment(
            departure_airport=[[Airport[ORIGEM], 0]], arrival_airport=[[Airport[DESTINO], 0]],
            travel_date=BLOCO[0],
        )],
        seat_type=SeatType.ECONOMY,
        from_date=BLOCO[0], to_date=BLOCO[1],
    ), currency="BRL", language="pt-BR", country="BR")


CONSULTAS = (
    (f"GetShoppingResults {ORIGEM}→{DESTINO} {DATA_DO_VOO}", buscar_voos),
    (f"GetCalendarGraph {ORIGEM}→{DESTINO} {BLOCO[0]}..{BLOCO[1]}", buscar_calendario),
)


def executar(cliente, dormir=time.sleep) -> int:
    try:
        for i, (nome, buscar) in enumerate(CONSULTAS):
            if i:
                dormir(PAUSA_SEGUNDOS)
            try:
                buscar(cliente)
            except ParadaDoTeste:
                raise
            except Exception as erro:
                # A leitura da biblioteca falhou, mas a resposta chegou: o que
                # interessa (códigos) é lido abaixo, direto do texto.
                registrar(f"A | {nome} | leitura do fli falhou", {"erro": type(erro).__name__})
            if cliente.parada is not None:
                raise cliente.parada
            if cliente.ultima is None or cliente.acessos != i + 1:
                raise cliente.parar("numero_de_acessos_inesperado", {"esperado": i + 1})
            lido = ler_resposta(cliente.ultima.text)
            if lido is None:
                raise cliente.parar("resposta_fora_do_formato", diagnostico(cliente.ultima))
            registrar(f"A | {nome}", {"http": cliente.ultima.status_code, **lido})
            if not lido["com_dados"]:
                registrar(f"A | {nome} | sem dados", diagnostico(cliente.ultima))
    except ParadaDoTeste as parada:
        registrar_parada(parada, cliente)
        return 2
    registrar("A | fim", {"consultas_feitas": cliente.acessos})
    return 0


def main() -> int:
    print(f"[teste] Parte A, {conferir_versao(COMMIT)}")
    return executar(ClienteContado(LIMITE_DE_CONSULTAS, nova_sessao()))


if __name__ == "__main__":
    sys.exit(main())
