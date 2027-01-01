import base64
from urllib.parse import quote


def _ddmm(iso_date: str) -> str:
    # "2026-07-31" -> "3107"
    return f"{iso_date[8:10]}{iso_date[5:7]}"


def aviasales_link(origin: str, destination: str, depart_date: str, return_date: str | None = None,
                   passengers: int = 1) -> str:
    """Deep-link de busca da Aviasales com as datas exatas (fonte real dos preços do robô)."""
    # Nota: testado no navegador em 21/07/2026 — aviasales.com não aceita moeda/
    # idioma via query string (é cookie/preferência de conta) e o domínio nem
    # oferece BRL como opção de moeda ou Brasil como país. Sem parâmetro de URL
    # que resolva isso; o link fica em USD mesmo.
    leg = f"{origin}{_ddmm(depart_date)}{destination}"
    if return_date:
        leg += _ddmm(return_date)
    return f"https://www.aviasales.com/search/{leg}{passengers}"


def google_flights_link(origin: str, destination: str, depart_date: str,
                        return_date: str | None = None) -> str:
    """Busca do Google Flights pré-preenchida; com return_date vira ida e volta.

    Sem return_date, força "one way" no texto da query — sem isso o Google
    Flights assume ida-e-volta por padrão (confirmado em teste real 24/07/2026:
    o mesmo link sem essa palavra abriu com volta automática 4 dias depois e
    preço "ida e volta" bem maior que o one-way de verdade)."""
    query = f"Flights from {origin} to {destination} on {depart_date}"
    if return_date:
        query += f" through {return_date}"
    else:
        query += " one way"
    return f"https://www.google.com/travel/flights?q={quote(query)}&hl=pt-BR&gl=BR"


def google_flights_direct_link(origin: str, destination: str, depart_date: str) -> str:
    """Busca do Google Flights já filtrada (01/01/2027): só ida, 1 adulto,
    econômica, só voo direto; para Brasília, partida das 15h à meia-noite. O
    formato não é documentado pelo Google: os bytes vieram do Elton, e os testes
    os fixam aqui e em docs/js/flights-link.js. O robô só monta o link."""
    from weekends import BSB, OUTBOUND_FROM_HOUR  # aqui por causa do import circular (rules)

    def airport(field: int, code: str) -> bytes:
        return bytes([field, 7, 0x08, 1, 0x12, 3]) + code.encode("ascii")

    hours = bytes([0x40, OUTBOUND_FROM_HOUR, 0x48, 23, 0x50, 0, 0x58, 23]) if destination == BSB else b""
    leg = (b"\x12\x0a" + depart_date.encode("ascii") + b"\x28\x00" + hours
           + airport(0x6A, origin) + airport(0x72, destination))
    search = (bytes.fromhex("081c10021a") + bytes([len(leg)]) + leg
              + bytes.fromhex("40014801700182010b08ffffffffffffffffff01980102"))
    tfs = base64.urlsafe_b64encode(search).decode("ascii").rstrip("=")
    return f"https://www.google.com/travel/flights/search?tfs={tfs}&hl=pt-BR&gl=BR&curr=BRL"
