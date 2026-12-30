"""Parte B: a página pública, lida pela v0.11.0 do `fli`, traz preço real?

6 datas pendentes, GIG e SDU na mesma consulta, uma por vez. Sem
`SearchDates` (na v0.11.0 ele abre 1 página por data, em paralelo). Qualquer
sinal de bloqueio para tudo na hora: nada de nova tentativa, nada de limpar
cookies (é o que a v0.11.1 faz, e por isso ela não é usada).
"""
import json
import os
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

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src"))
from links import google_flights_link  # noqa: E402

COMMIT = "99693fa2a149452a564ae110541daa4bd117e2e0"  # v0.11.0; NUNCA a v0.11.1
LIMITE_DE_CONSULTAS = 6
PAUSA_SEGUNDOS = 10
MAX_VAZIAS_SEGUIDAS = 2
RIO = ("GIG", "SDU")
BSB = "BSB"
DATAS = (
    ("ida", "2027-07-30"),
    ("volta", "2027-07-25"),
    ("ida", "2027-09-10"),
    ("volta", "2027-09-12"),
    ("ida", "2027-10-15"),
    ("volta", "2027-10-03"),
)


def montar_filtros(direcao: str, data: str):
    from fli.models import Airport, FlightSearchFilters, FlightSegment, PassengerInfo, SeatType, TripType

    rio = [[Airport[a], 0] for a in RIO]
    brasilia = [[Airport[BSB], 0]]
    origem, destino = (rio, brasilia) if direcao == "ida" else (brasilia, rio)
    return FlightSearchFilters(
        trip_type=TripType.ONE_WAY,
        passenger_info=PassengerInfo(adults=1),
        flight_segments=[FlightSegment(departure_airport=origem, arrival_airport=destino, travel_date=data)],
        seat_type=SeatType.ECONOMY,
    )


def problema_da_pagina(resposta) -> tuple[str, dict] | None:
    """(regra, diagnóstico) se a página não trouxe o bloco de resultados;
    None se trouxe. Só olha marcas de bloqueio quando o bloco falta."""
    from fli.search._tfs import extract_payload

    dados = extract_payload(resposta.text)
    diag = diagnostico(resposta)
    if dados is None:
        return ("+".join(diag["marcas"]) or "pagina_sem_resultados"), diag
    if "ErrorResponse" in json.dumps(dados):
        codigo = dados[0] if isinstance(dados, list) and dados and isinstance(dados[0], int) else None
        return "erro_do_google_no_lugar_dos_voos", {**diag, "codigo_erro": codigo}
    return None


def aeroporto_do_rio(voo, direcao: str) -> str:
    if not voo.legs:
        return "?"
    trecho = voo.legs[0].departure_airport if direcao == "ida" else voo.legs[-1].arrival_airport
    return trecho.name.removeprefix("_")


def resumir_voos(voos: list, direcao: str, data: str) -> dict:
    """Quantos voos vieram e o mais barato de cada aeroporto do Rio."""
    por_aeroporto: dict[str, list] = {}
    for voo in voos:
        por_aeroporto.setdefault(aeroporto_do_rio(voo, direcao), []).append(voo)
    resumo = {
        "voos": len(voos),
        "sem_preco": sum(1 for v in voos if v.price is None),
        "por_aeroporto": {a: len(lista) for a, lista in sorted(por_aeroporto.items())},
        "mais_baratos": [],
    }
    for aeroporto, lista in sorted(por_aeroporto.items()):
        com_preco = [v for v in lista if v.price is not None]
        if not com_preco:
            continue
        melhor = min(com_preco, key=lambda v: v.price)
        origem, destino = (aeroporto, BSB) if direcao == "ida" else (BSB, aeroporto)
        resumo["mais_baratos"].append({
            "aeroporto": aeroporto,
            "preco": melhor.price,
            "moeda": melhor.currency,
            "companhia": melhor.primary_airline_name,
            "saida": melhor.legs[0].departure_datetime.isoformat() if melhor.legs else None,
            "chegada": melhor.legs[-1].arrival_datetime.isoformat() if melhor.legs else None,
            "escalas": melhor.stops,
            "conferir": google_flights_link(origem, destino, data),
        })
    return resumo


def executar(cliente, dormir=time.sleep) -> int:
    from fli.search import _tfs
    from fli.search.flights import SearchFlights

    _tfs.PAGE_FETCH_ATTEMPTS = 1  # segunda camada de novas tentativas da v0.11.0
    vazias_seguidas = 0
    try:
        for i, (direcao, data) in enumerate(DATAS):
            if i:
                dormir(PAUSA_SEGUNDOS)
            nome = f"B | {direcao} {data}"
            busca = SearchFlights()
            busca.client = cliente
            voos, erro_de_leitura = None, None
            try:
                voos = busca.search(montar_filtros(direcao, data), currency="BRL", language="pt-BR", country="BR")
            except ParadaDoTeste:
                raise
            except Exception as erro:
                erro_de_leitura = type(erro).__name__
            if cliente.parada is not None:
                raise cliente.parada
            if cliente.ultima is None or cliente.acessos != i + 1:
                raise cliente.parar("numero_de_acessos_inesperado", {"esperado": i + 1, "erro": erro_de_leitura})

            problema = problema_da_pagina(cliente.ultima)
            if problema is not None:
                raise cliente.parar(*problema)
            if erro_de_leitura is not None:
                raise cliente.parar("leitura_falhou", {**diagnostico(cliente.ultima), "erro": erro_de_leitura})

            if not voos:
                vazias_seguidas += 1
                registrar(f"{nome} | sem voos", diagnostico(cliente.ultima))
                if vazias_seguidas >= MAX_VAZIAS_SEGUIDAS:
                    raise cliente.parar("paginas_vazias_seguidas", diagnostico(cliente.ultima))
                continue
            vazias_seguidas = 0
            registrar(nome, {
                "http": cliente.ultima.status_code,
                "tamanho_bytes": len(cliente.ultima.content),
                **resumir_voos(voos, direcao, data),
            })
    except ParadaDoTeste as parada:
        registrar_parada(parada, cliente)
        return 2
    registrar("B | fim", {"consultas_feitas": cliente.acessos})
    return 0


def main() -> int:
    print(f"[teste] Parte B, {conferir_versao(COMMIT)}")
    return executar(ClienteContado(LIMITE_DE_CONSULTAS, nova_sessao()))


if __name__ == "__main__":
    sys.exit(main())
